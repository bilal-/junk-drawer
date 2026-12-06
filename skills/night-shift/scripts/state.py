#!/usr/bin/env python3
"""Self-cleaning, race-safe state and worktree hygiene for night-shift.

State lives in <git-common-dir>/night-shift/:
- ledger.json       Long-term record: decisions (with reconsideration conditions),
                    awaiting_integration, coverage_map (area::lens -> sha + rules_hash + status),
                    architecture_map (observed module owners & dependency directions),
                    owned_branches, owned_worktrees.
- runs/<id>.md      Compact per-run text summaries (pruned to last --keep-runs).
- lock.json         Exclusive lock (O_CREAT|O_EXCL) preventing concurrent ledger clobber.

Safety guarantees:
- init is strictly DRY-RUN (never deletes anything before the agent reads state).
- finish prunes ONLY night-shift-owned branches that are strict ancestors of the target
  branch, not checked out, and have no commits ahead of upstream (uses `git branch -d`).
- Worktrees are removed ONLY if owned, unlocked, and clean (never `--force`).
- State directory enforces text-only records with a size-budget warning (default 5 MB).

Zero external dependencies; Python 3.9+ stdlib only.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

STATE_SIZE_WARN_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_TEXT_EXTS = {".json", ".md", ".txt", ".log"}


def utc_now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run_git(repo: Path, args: Sequence[str], timeout: int = 20) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def resolve_git_common_dir(repo: Path) -> Optional[Path]:
    # Try git >= 2.31 --path-format=absolute first, fall back for older git.
    rc, out, _ = run_git(repo, ["rev-parse", "--path-format=absolute", "--git-common-dir"])
    if rc == 0 and out.strip():
        return Path(out.strip())
    rc, out, _ = run_git(repo, ["rev-parse", "--git-common-dir"])
    if rc == 0 and out.strip():
        p = Path(out.strip())
        return p if p.is_absolute() else (repo / p).resolve()
    return None


def default_branch_name(repo: Path) -> str:
    rc, out, _ = run_git(repo, ["symbolic-ref", "--short", "refs/remotes/origin/HEAD"])
    if rc == 0 and out.strip():
        ref = out.strip()
        if ref.startswith("origin/"):
            return ref[len("origin/"):]
        return ref
    for candidate in ("main", "master"):
        rc, _, _ = run_git(repo, ["show-ref", "--verify", "--quiet", f"refs/heads/{candidate}"])
        if rc == 0:
            return candidate
    rc, out, _ = run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"])
    return out.strip() if rc == 0 and out.strip() else "main"


def empty_ledger() -> Dict[str, Any]:
    return {
        "schema_version": 2,
        "updated_at": utc_now(),
        "v1_imported": False,
        "decisions": [],            # [{id, status, summary, reason, reconsider_when, recorded_at}]
        "awaiting_integration": [], # [{id, branch, sha, summary, recorded_at}]
        "coverage_map": {},         # {"area::lens": {status, inspected_sha, rules_hash, updated_at}}
        "architecture_map": {},     # {"module": {owner, depends_on: [...], invariants: [...]}}
        "owned_branches": [],       # ["night-shift/..."]
        "owned_worktrees": [],      # ["/abs/path/to/worktree"]
    }


def load_ledger(state_dir: Path) -> Dict[str, Any]:
    path = state_dir / "ledger.json"
    if not path.is_file():
        return empty_ledger()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        base = empty_ledger()
        base.update(data)
        return base
    except (OSError, ValueError):
        return empty_ledger()


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class LockError(RuntimeError):
    pass


def acquire_lock(state_dir: Path, break_lock: bool = False) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "lock.json"
    if break_lock and lock_path.exists():
        try:
            lock_path.unlink()
        except OSError:
            pass
    payload = json.dumps({
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "started_at": utc_now(),
    })
    try:
        fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        return lock_path
    except FileExistsError:
        existing = ""
        try:
            existing = lock_path.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            pass
        raise LockError(f"State lock already held ({lock_path}): {existing}")


def release_lock(lock_path: Path) -> None:
    try:
        lock_path.unlink()
    except OSError:
        pass


def list_worktrees(repo: Path) -> List[Dict[str, Any]]:
    rc, out, _ = run_git(repo, ["worktree", "list", "--porcelain"])
    if rc != 0:
        return []
    items: List[Dict[str, Any]] = []
    cur: Dict[str, Any] = {}
    for raw in out.splitlines():
        line = raw.strip()
        if not line:
            if cur:
                items.append(cur)
                cur = {}
            continue
        if line.startswith("worktree "):
            cur["path"] = str(Path(line[len("worktree "):]).resolve())
        elif line.startswith("branch "):
            ref = line[len("branch "):]
            cur["branch"] = ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref
        elif line == "locked" or line.startswith("locked "):
            cur["locked"] = True
        elif line == "bare":
            cur["bare"] = True
    if cur:
        items.append(cur)
    return items


def list_night_shift_branches(repo: Path) -> List[str]:
    rc, out, _ = run_git(repo, ["for-each-ref", "--format=%(refname:short)", "refs/heads/night-shift/"])
    if rc != 0:
        return []
    return [b.strip() for b in out.splitlines() if b.strip()]


def is_ancestor(repo: Path, branch: str, target: str) -> bool:
    rc, _, _ = run_git(repo, ["merge-base", "--is-ancestor", branch, target])
    return rc == 0


def has_unpushed_commits(repo: Path, branch: str) -> bool:
    rc, out, _ = run_git(repo, ["rev-parse", "--abbrev-ref", f"{branch}@{{upstream}}"])
    if rc != 0 or not out.strip():
        return False
    upstream = out.strip()
    rc2, count_out, _ = run_git(repo, ["rev-list", "--count", f"{upstream}..{branch}"])
    return rc2 == 0 and count_out.strip().isdigit() and int(count_out.strip()) > 0


def audit_state_dir(state_dir: Path) -> Dict[str, Any]:
    if not state_dir.exists():
        return {"exists": False, "total_bytes": 0, "size_warning": False, "non_text_files": [], "v1_run_dirs": []}
    total = 0
    non_text: List[str] = []
    v1_dirs: List[str] = []
    runs_dir = state_dir / "runs"
    if runs_dir.is_dir():
        for entry in sorted(runs_dir.iterdir()):
            if entry.is_dir():
                v1_dirs.append(entry.name)
    for root, _dirs, files in os.walk(state_dir):
        for fn in files:
            fp = Path(root) / fn
            try:
                sz = fp.stat().st_size
                total += sz
                if fp.suffix.lower() not in ALLOWED_TEXT_EXTS:
                    non_text.append(str(fp.relative_to(state_dir)))
            except OSError:
                pass
    return {
        "exists": True,
        "total_bytes": total,
        "size_warning": total > STATE_SIZE_WARN_BYTES,
        "non_text_files": non_text[:20],
        "v1_run_dirs": v1_dirs,
    }


def classify_branches(
    repo: Path, ledger: Dict[str, Any], target_branch: str
) -> Tuple[List[str], List[str], List[str]]:
    """Return (safe_to_prune, unmerged_active, manual_candidates)."""
    ns_branches = list_night_shift_branches(repo)
    owned = set(ledger.get("owned_branches", []))
    checked_out = {w.get("branch") for w in list_worktrees(repo) if w.get("branch")}

    safe_prune: List[str] = []
    unmerged: List[str] = []
    manual: List[str] = []

    for b in ns_branches:
        merged = is_ancestor(repo, b, target_branch)
        if merged:
            if b in owned and b not in checked_out and not has_unpushed_commits(repo, b):
                safe_prune.append(b)
            else:
                manual.append(b)
        else:
            unmerged.append(b)
    return safe_prune, unmerged, manual


def classify_worktrees(repo: Path, ledger: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """Return (safe_to_remove, manual_candidates)."""
    owned = {str(Path(p).resolve()) for p in ledger.get("owned_worktrees", [])}
    repo_resolved = str(repo.resolve())
    safe: List[str] = []
    manual: List[str] = []

    for wt in list_worktrees(repo):
        p = wt.get("path", "")
        if not p or p == repo_resolved or p not in owned:
            continue
        if wt.get("locked"):
            manual.append(p)
            continue
        wt_path = Path(p)
        if not wt_path.exists():
            safe.append(p)
            continue
        rc, status_out, _ = run_git(wt_path, ["status", "--porcelain"])
        if rc == 0 and not status_out.strip():
            safe.append(p)
        else:
            manual.append(p)
    return safe, manual


def cmd_init(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    common = resolve_git_common_dir(repo)
    if common is None:
        print(json.dumps({
            "git_available": False,
            "note": "Not inside a git repository; use inline handoff in the final report.",
        }, indent=2))
        return 0

    state_dir = common / "night-shift"
    ledger = load_ledger(state_dir)
    target = args.target or default_branch_name(repo)
    safe_b, unmerged_b, manual_b = classify_branches(repo, ledger, target)
    safe_wt, manual_wt = classify_worktrees(repo, ledger)
    disk = audit_state_dir(state_dir)

    out = {
        "git_available": True,
        "dry_run": True,
        "state_dir": str(state_dir),
        "target_branch": target,
        "unmerged_night_shift_branches": unmerged_b,
        "backlog_exceeded": len(unmerged_b) >= args.max_unmerged,
        "max_unmerged": args.max_unmerged,
        "cleanup_candidates": {
            "safe_branches": safe_b,
            "manual_branches": manual_b,
            "safe_worktrees": safe_wt,
            "manual_worktrees": manual_wt,
        },
        "disk": disk,
        "v1_migration_needed": bool(disk["v1_run_dirs"]) and not ledger.get("v1_imported", False),
        "ledger_summary": {
            "decisions_count": len(ledger["decisions"]),
            "awaiting_integration_count": len(ledger["awaiting_integration"]),
            "coverage_entries": len(ledger["coverage_map"]),
            "architecture_modules": len(ledger["architecture_map"]),
        },
    }
    print(json.dumps(out, indent=2))
    return 0


def cmd_migrate_v1(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    common = resolve_git_common_dir(repo)
    if common is None:
        print("state.py: not inside a git repository", file=sys.stderr)
        return 1
    state_dir = common / "night-shift"
    runs_dir = state_dir / "runs"
    lock = acquire_lock(state_dir, break_lock=args.break_lock)
    try:
        ledger = load_ledger(state_dir)
        imported_decisions = 0
        imported_awaiting = 0
        existing_ids = {d.get("id") for d in ledger["decisions"]}

        if runs_dir.is_dir():
            status_re = re.compile(r"\b(rejected|contested|deferred)\s*:\s*(.+)", re.IGNORECASE)
            awaiting_re = re.compile(r"\b(awaiting integration|unmerged)\b[:\s-]*(.*)", re.IGNORECASE)
            for run_entry in sorted(runs_dir.iterdir()):
                if not run_entry.is_dir():
                    continue
                for md in sorted(run_entry.rglob("*.md")):
                    try:
                        if md.stat().st_size > 256 * 1024:
                            continue
                        text = md.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    for idx, line in enumerate(text.splitlines(), 1):
                        m = status_re.search(line)
                        if m:
                            dec_id = f"v1:{run_entry.name}:{md.name}:L{idx}"
                            if dec_id not in existing_ids:
                                ledger["decisions"].append({
                                    "id": dec_id,
                                    "status": m.group(1).lower(),
                                    "summary": line.strip()[:200],
                                    "reason": m.group(2).strip()[:200],
                                    "reconsider_when": "premises or rules change",
                                    "recorded_at": utc_now(),
                                })
                                existing_ids.add(dec_id)
                                imported_decisions += 1
                        am = awaiting_re.search(line)
                        if am:
                            ledger["awaiting_integration"].append({
                                "id": f"v1:{run_entry.name}:{md.name}:L{idx}",
                                "branch": "",
                                "sha": "",
                                "summary": line.strip()[:200],
                                "recorded_at": utc_now(),
                            })
                            imported_awaiting += 1

        # Mark any pre-existing coverage entries revisit because v2 rules changed.
        for key, entry in ledger["coverage_map"].items():
            if isinstance(entry, dict):
                entry["status"] = "revisit"
        ledger["v1_imported"] = True
        ledger["updated_at"] = utc_now()
        atomic_write_json(state_dir / "ledger.json", ledger)
        print(json.dumps({
            "v1_imported": True,
            "imported_decisions": imported_decisions,
            "imported_awaiting": imported_awaiting,
        }, indent=2))
        return 0
    finally:
        release_lock(lock)


def cmd_update(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    common = resolve_git_common_dir(repo)
    if common is None:
        print("state.py: not inside a git repository", file=sys.stderr)
        return 1
    state_dir = common / "night-shift"
    raw = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
    try:
        patch = json.loads(raw)
    except ValueError as exc:
        print(f"state.py: invalid JSON input: {exc}", file=sys.stderr)
        return 1

    lock = acquire_lock(state_dir, break_lock=args.break_lock)
    try:
        ledger = load_ledger(state_dir)
        if "decisions" in patch and isinstance(patch["decisions"], list):
            by_id = {d.get("id"): d for d in ledger["decisions"] if d.get("id")}
            for item in patch["decisions"]:
                if isinstance(item, dict) and item.get("id"):
                    by_id[item["id"]] = item
            ledger["decisions"] = list(by_id.values())
        if "awaiting_integration" in patch and isinstance(patch["awaiting_integration"], list):
            ledger["awaiting_integration"] = patch["awaiting_integration"]
        if "coverage_map" in patch and isinstance(patch["coverage_map"], dict):
            ledger["coverage_map"].update(patch["coverage_map"])
        if "architecture_map" in patch and isinstance(patch["architecture_map"], dict):
            ledger["architecture_map"].update(patch["architecture_map"])
        for list_key in ("owned_branches", "owned_worktrees"):
            if list_key in patch and isinstance(patch[list_key], list):
                merged = list(dict.fromkeys([*ledger.get(list_key, []), *patch[list_key]]))
                ledger[list_key] = merged
        ledger["updated_at"] = utc_now()
        atomic_write_json(state_dir / "ledger.json", ledger)
        print(json.dumps({"updated": True, "state_dir": str(state_dir)}, indent=2))
        return 0
    finally:
        release_lock(lock)


def cmd_finish(args: argparse.Namespace) -> int:
    repo = Path(args.repo).resolve()
    common = resolve_git_common_dir(repo)
    if common is None:
        print("state.py: not inside a git repository", file=sys.stderr)
        return 1
    state_dir = common / "night-shift"
    runs_dir = state_dir / "runs"
    lock = acquire_lock(state_dir, break_lock=args.break_lock)
    try:
        ledger = load_ledger(state_dir)
        runs_dir.mkdir(parents=True, exist_ok=True)
        if args.summary_file:
            src = Path(args.summary_file)
            text = src.read_text(encoding="utf-8", errors="replace")
            run_id = args.run_id or datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            (runs_dir / f"{run_id}.md").write_text(text, encoding="utf-8")

        pruned_runs: List[str] = []
        pruned_branches: List[str] = []
        pruned_worktrees: List[str] = []
        manual_branches: List[str] = []
        manual_worktrees: List[str] = []

        # Prune old text run summaries beyond keep_runs (never touching ledger.json)
        run_files = sorted(
            [p for p in runs_dir.iterdir() if p.is_file() and p.suffix == ".md"],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in run_files[args.keep_runs :]:
            try:
                old.unlink()
                pruned_runs.append(old.name)
            except OSError:
                pass

        # Prune legacy v1 run directories ONLY if v1_imported is already true
        if args.prune and ledger.get("v1_imported", False):
            for entry in sorted(runs_dir.iterdir()):
                if entry.is_dir():
                    shutil.rmtree(entry, ignore_errors=True)
                    pruned_runs.append(entry.name + "/")

        if args.prune:
            target = args.target or default_branch_name(repo)
            safe_wt, manual_worktrees = classify_worktrees(repo, ledger)
            for wt_path in safe_wt:
                if Path(wt_path).exists():
                    rc, _, _ = run_git(repo, ["worktree", "remove", wt_path])
                    if rc == 0:
                        pruned_worktrees.append(wt_path)
                        ledger["owned_worktrees"] = [w for w in ledger["owned_worktrees"] if str(Path(w).resolve()) != wt_path]
                    else:
                        manual_worktrees.append(wt_path)
                else:
                    pruned_worktrees.append(wt_path)
                    ledger["owned_worktrees"] = [w for w in ledger["owned_worktrees"] if str(Path(w).resolve()) != wt_path]
            run_git(repo, ["worktree", "prune"])

            safe_b, _unmerged, manual_branches = classify_branches(repo, ledger, target)
            for b in safe_b:
                rc, _, _ = run_git(repo, ["branch", "-d", b])
                if rc == 0:
                    pruned_branches.append(b)
                    ledger["owned_branches"] = [x for x in ledger["owned_branches"] if x != b]
                else:
                    manual_branches.append(b)

        ledger["updated_at"] = utc_now()
        atomic_write_json(state_dir / "ledger.json", ledger)
        disk = audit_state_dir(state_dir)
        print(json.dumps({
            "finished": True,
            "state_dir": str(state_dir),
            "pruned_runs": pruned_runs,
            "pruned_branches": pruned_branches,
            "pruned_worktrees": pruned_worktrees,
            "manual_cleanup_candidates": {
                "branches": manual_branches,
                "worktrees": manual_worktrees,
            },
            "disk": disk,
        }, indent=2))
        return 0
    finally:
        release_lock(lock)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Race-safe, self-cleaning state manager for night-shift.")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="Inspect state and list dry-run cleanup candidates (never deletes).")
    p_init.add_argument("--repo", default=".")
    p_init.add_argument("--target", default="")
    p_init.add_argument("--max-unmerged", type=int, default=3)

    p_mig = sub.add_parser("migrate-v1", help="Import legacy v1 runs/ decisions into ledger.json.")
    p_mig.add_argument("--repo", default=".")
    p_mig.add_argument("--break-lock", action="store_true")

    p_upd = sub.add_parser("update", help="Atomically merge JSON updates into ledger.json.")
    p_upd.add_argument("--repo", default=".")
    p_upd.add_argument("--input", default="", help="JSON file path (reads stdin if omitted)")
    p_upd.add_argument("--break-lock", action="store_true")

    p_fin = sub.add_parser("finish", help="Save run summary, prune old summaries and safe owned artifacts.")
    p_fin.add_argument("--repo", default=".")
    p_fin.add_argument("--target", default="")
    p_fin.add_argument("--run-id", default="")
    p_fin.add_argument("--summary-file", default="")
    p_fin.add_argument("--keep-runs", type=int, default=3)
    p_fin.add_argument("--prune", action="store_true", help="Prune safe owned merged branches/worktrees & imported v1 dirs")
    p_fin.add_argument("--break-lock", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.cmd == "init":
            return cmd_init(args)
        if args.cmd == "migrate-v1":
            return cmd_migrate_v1(args)
        if args.cmd == "update":
            return cmd_update(args)
        if args.cmd == "finish":
            return cmd_finish(args)
    except LockError as exc:
        print(f"state.py: {exc}", file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
