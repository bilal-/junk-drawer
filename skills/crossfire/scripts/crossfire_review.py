#!/usr/bin/env python3
"""Discover, run, and verify crossfire reviewers across installed AI CLIs.

Standard library only (Python 3.9+). It never edits the subject or the evidence:
it reads them to hash them, writes only to the logs folder, and moves an answer
into the reviews folder only when every check passes.

  discover  find installed CLIs on PATH, check local auth/subscriptions without
            sending project data, list models where supported, and classify
            each CLI as ready, unverified, pasted_only, unauthenticated, or
            not_installed
  snapshot  hash the subject, the brief and every evidence file or folder copied in,
            and record the worktree's commit and status
  run       start one reviewer CLI with its isolation flags, timeout with
            SIGKILL escalation, and 3-tier error classification
  check     verify an answer against a snapshot; with --accept-to, move it in
  trim      shorten a raw transcript after acceptance
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

SECRET = re.compile(
    r"(sk-[A-Za-z0-9_-]{20,}|sk_live_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}|ASIA[0-9A-Z]{16}"
    r"|gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9_-]{20,}"
    r"|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{35}|ya29\.[A-Za-z0-9_-]{20,}"
    r"|hf_[A-Za-z0-9]{20,}|npm_[A-Za-z0-9]{20,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)
# Matches /abs/path, ~/path, and ../rel/path while skipping scheme:// URLs
PATH_IN_BRIEF = re.compile(r"(?<![:\w.])((?:~?/|(?:\.\./)+)[^\s`'\"<>()]+)")
URL_RE = re.compile(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s`'\"<>()]+")
TRAIL = ".,;:)]"
MAX_ARGV_BYTES = 120_000
STDERR_TAIL_LINES = 25

AUTH_ERROR_RE = re.compile(
    r"(?:not logged in|please run /login|login required|run [a-z0-9_-]+ login"
    r"|error authenticating|ineligibletiererror|unsupported_client"
    r"|authentication_error|invalid_api_key|invalid api key|token expired"
    r"|invalid credentials|no api key|api key not found|account eligibility"
    r"|unauthorized|\b401\b)",
    re.IGNORECASE,
)

QUOTA_ERROR_RE = re.compile(
    r"(?:rate[_ ]?limit|too many requests|insufficient_quota|resource[_ ]?exhausted"
    r"|credit balance is too low|usage limit|session limit|weekly limit"
    r"|usage credits required|exceeded your current quota|billing limit"
    r"|resets (?:at |\d|mon|tue|wed|thu|fri|sat|sun)|\b429\b)",
    re.IGNORECASE,
)

TRANSIENT_ERROR_RE = re.compile(
    r"(?:overloaded_error|internal server error|service unavailable|bad gateway"
    r"|econnreset|etimedout|eai_again|socket hang up|fetch failed"
    r"|\b(?:500|502|503|529)\b)",
    re.IGNORECASE,
)

DISCOVERABLE_CLIS = [
    "claude", "codex", "gemini", "agy", "opencode", "pi",
    "qwen", "copilot", "agent", "amp", "goose", "aider",
]

# CLIs with safe automated `run` adapters (amp, goose, aider stay discover-only / pasted_only
# until read-only flags that avoid dirtying the worktree are verified).
RUNNABLE_CLIS = [
    "claude", "codex", "agy", "gemini", "opencode", "pi", "qwen", "copilot", "agent",
]

CLI_META: Dict[str, Dict[str, Any]] = {
    "claude": {"family": "anthropic", "isolation": "read-only-tools", "tier": "ready"},
    "codex": {"family": "openai", "isolation": "read-only-sandbox", "tier": "ready"},
    "gemini": {"family": "google", "isolation": "plan-mode (unverified)", "tier": "unverified"},
    "opencode": {"family": "multi", "isolation": "plan-agent (unverified)", "tier": "unverified"},
    "pi": {"family": "multi", "isolation": "read-only-tools (unverified)", "tier": "unverified"},
    "qwen": {"family": "qwen", "isolation": "plan-mode (unverified)", "tier": "unverified"},
    "copilot": {"family": "multi", "isolation": "deny-write-tools (unverified)", "tier": "unverified"},
    "agent": {"family": "multi", "isolation": "ask-mode (unverified)", "tier": "unverified"},
    "agy": {"family": "google", "isolation": "pasted-only", "tier": "pasted_only"},
    "amp": {"family": "multi", "isolation": "pasted-only (manual)", "tier": "pasted_only"},
    "goose": {"family": "multi", "isolation": "pasted-only (manual)", "tier": "pasted_only"},
    "aider": {"family": "multi", "isolation": "pasted-only (manual)", "tier": "pasted_only"},
}


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 16), b""):
            h.update(block)
    return h.hexdigest()


def git(worktree, *args):
    result = subprocess.run(["git", "-C", str(worktree), *args], capture_output=True, text=True)
    return result.stdout if result.returncode == 0 else None


def expand(paths):
    """Every file under the given files and folders, skipping .git."""
    for p in map(Path, paths):
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and ".git" not in f.relative_to(p).parts:
                    yield f
        elif p.exists():
            yield p


def snapshot(files, worktree):
    state = {"files": {str(Path(f).resolve()): sha256(f) for f in expand(files)}}
    if worktree:
        state["worktree"] = str(Path(worktree).resolve())
        state["commit"] = (git(worktree, "rev-parse", "HEAD") or "").strip()
        state["status"] = git(worktree, "status", "--porcelain")
    return state


def run_quick(cmd: Sequence[str], timeout: int = 8, cwd: Optional[str] = None) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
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


def check_local_auth(cli: str, probe_cwd: str) -> Tuple[bool, str]:
    """Zero-token local auth/subscription check. Never sends project data."""
    home = Path.home()
    env = os.environ
    if cli == "claude":
        if env.get("ANTHROPIC_API_KEY"):
            return True, "ANTHROPIC_API_KEY set"
        rc, out, err = run_quick(["claude", "auth", "status"], cwd=probe_cwd)
        if rc == 0:
            return True, "claude auth status ok"
        return False, (err or out or "not logged in").strip()[:120]
    if cli == "codex":
        if env.get("OPENAI_API_KEY"):
            return True, "OPENAI_API_KEY set"
        rc, out, err = run_quick(["codex", "login", "status"], cwd=probe_cwd)
        if rc == 0:
            return True, "codex login status ok"
        auth_file = Path(env.get("CODEX_HOME", str(home / ".codex"))) / "auth.json"
        if auth_file.is_file() and auth_file.stat().st_size > 10:
            return True, "codex auth.json present"
        return False, (err or out or "not logged in").strip()[:120]
    if cli == "opencode":
        rc, out, err = run_quick(["opencode", "auth", "list"], cwd=probe_cwd)
        if rc == 0 and out.strip() and "no credentials" not in out.lower():
            return True, "opencode auth list non-empty"
        auth_file = home / ".local" / "share" / "opencode" / "auth.json"
        if auth_file.is_file() and auth_file.stat().st_size > 10:
            return True, "opencode auth.json present"
        return False, (err or out or "no auth configured").strip()[:120]
    if cli == "copilot":
        rc, out, err = run_quick(["copilot", "auth", "status"], cwd=probe_cwd)
        if rc == 0:
            return True, "copilot auth status ok"
        return False, (err or out or "not logged in").strip()[:120]
    if cli == "agent":
        rc, out, err = run_quick(["agent", "status"], cwd=probe_cwd)
        if rc == 0 and "not logged in" not in (out + err).lower():
            return True, "agent status ok"
        return False, (err or out or "not logged in").strip()[:120]
    if cli == "gemini":
        if env.get("GEMINI_API_KEY") or env.get("GOOGLE_API_KEY"):
            return True, "GEMINI/GOOGLE_API_KEY set"
        oauth = home / ".gemini" / "oauth_creds.json"
        if oauth.is_file() and oauth.stat().st_size > 10:
            return True, "local ~/.gemini/oauth_creds.json present (smoke-test required)"
        return False, "no GEMINI_API_KEY or ~/.gemini/oauth_creds.json found"
    if cli == "agy":
        if (home / ".gemini" / "antigravity-cli").is_dir():
            return True, "antigravity-cli config present (smoke-test required)"
        return False, "no ~/.gemini/antigravity-cli config found"
    if cli == "qwen":
        if env.get("DASHSCOPE_API_KEY") or env.get("QWEN_OAUTH"):
            return True, "qwen env credentials set"
        return False, "no DASHSCOPE_API_KEY or QWEN_OAUTH found"
    if cli == "pi":
        auth_file = home / ".pi" / "agent" / "auth.json"
        if auth_file.is_file() and auth_file.stat().st_size > 10:
            return True, "~/.pi/agent/auth.json present"
        return False, "no ~/.pi/agent/auth.json found"
    if cli == "amp":
        if env.get("AMP_API_KEY"):
            return True, "AMP_API_KEY set"
        return False, "no AMP_API_KEY found"
    if cli == "goose":
        if (home / ".config" / "goose" / "config.yaml").is_file():
            return True, "goose config.yaml present"
        return False, "no ~/.config/goose/config.yaml found"
    if cli == "aider":
        if any(env.get(k) for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "DEEPSEEK_API_KEY")):
            return True, "provider API key env var set"
        return False, "no provider API key env var found"
    return False, "unknown cli (manual auth check required)"


def list_cli_models(cli: str, probe_cwd: str) -> Tuple[List[str], str, bool]:
    """Return (models, source, truncated). Never invents hardcoded model names."""
    if cli == "opencode":
        rc, out, _ = run_quick(["opencode", "models"], cwd=probe_cwd)
        if rc == 0:
            items = [ln.strip() for ln in out.splitlines() if "/" in ln.strip()]
            return items[:25], "cli", len(items) > 25
    elif cli == "pi":
        rc, out, _ = run_quick(["pi", "--list-models"], cwd=probe_cwd)
        if rc == 0:
            items = [ln.strip() for ln in out.splitlines() if ln.strip() and not ln.startswith("─")]
            return items[:25], "cli", len(items) > 25
    elif cli == "agent":
        rc, out, _ = run_quick(["agent", "models"], cwd=probe_cwd)
        if rc == 0:
            items = [ln.strip() for ln in out.splitlines() if ln.strip()]
            return items[:25], "cli", len(items) > 25
    elif cli == "codex":
        codex_home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
        cache = codex_home / "models_cache.json"
        if cache.is_file():
            try:
                data = json.loads(cache.read_text(encoding="utf-8", errors="replace"))
                models = data.get("models") if isinstance(data, dict) else data
                if isinstance(models, list):
                    ids = [m.get("slug") or m.get("id") for m in models if isinstance(m, dict)]
                    ids = [i for i in ids if i]
                    if ids:
                        return ids[:25], "cache", len(ids) > 25
            except ValueError:
                pass
    return [], "none", False


def discover(args) -> int:
    candidates = list(DISCOVERABLE_CLIS)
    for extra in args.extra_cli:
        if extra not in candidates:
            candidates.append(extra)

    results: List[Dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="crossfire-probe.") as probe_cwd:
        for cli in candidates:
            binary = shutil.which(cli)
            meta = CLI_META.get(cli, {"family": "unknown", "isolation": "unknown", "tier": "unverified"})
            if not binary:
                if args.include_missing:
                    results.append({"cli": cli, "status": "not_installed", "family": meta["family"]})
                continue
            rc_v, out_v, err_v = run_quick([cli, "--version"], timeout=5, cwd=probe_cwd)
            version = (out_v or err_v).strip().splitlines()[0][:80] if (out_v or err_v).strip() else ""
            authed, auth_note = check_local_auth(cli, probe_cwd)
            if not authed:
                status = "unauthenticated"
                models: List[str] = []
                models_source = "none"
                truncated = False
            else:
                status = meta["tier"]
                if args.no_models:
                    models, models_source, truncated = [], "skipped", False
                else:
                    models, models_source, truncated = list_cli_models(cli, probe_cwd)
            results.append({
                "cli": cli,
                "binary": binary,
                "version": version,
                "family": meta["family"],
                "isolation": meta["isolation"],
                "runnable_by_script": cli in RUNNABLE_CLIS,
                "status": status,
                "auth_note": auth_note,
                "models": models,
                "models_source": models_source,
                "models_truncated": truncated,
            })

    usable = [r for r in results if r["status"] in ("ready", "unverified", "pasted_only")]
    families = sorted({r["family"] for r in usable if r["family"] != "unknown"})
    output = {
        "ready_count": sum(1 for r in results if r["status"] == "ready"),
        "usable_count": len(usable),
        "distinct_families": families,
        "skipped_unauthenticated": [
            {"cli": r["cli"], "reason": r["auth_note"]} for r in results if r["status"] == "unauthenticated"
        ],
        "reviewers": results,
    }
    print(json.dumps(output, indent=2))
    return 0


def classify_error(
    returncode: int, timed_out: bool, err_text: str, out_text: str, is_error: bool = False
) -> Tuple[str, str]:
    """Classify failure from exit status and the TAIL of stderr (never whole transcripts)."""
    if timed_out:
        return "transient_or_timeout", "retry_once"
    if returncode == 0 and not is_error:
        if not out_text.strip():
            return "empty_output", "retry_once"
        return "ok", "accept"
    tail_lines = err_text.splitlines()[-STDERR_TAIL_LINES:]
    tail = "\n".join(tail_lines)
    # Only include short output snippet when exit was non-zero/is_error
    snippet = out_text.strip()[:500] if len(out_text.strip()) <= 500 else ""
    sample = f"{tail}\n{snippet}"
    if QUOTA_ERROR_RE.search(sample):
        return "quota_or_rate_limit", "skip_model_and_fallback"
    if AUTH_ERROR_RE.search(sample):
        return "auth_or_subscription", "skip_cli_for_run"
    if TRANSIENT_ERROR_RE.search(sample):
        return "transient_or_timeout", "retry_once"
    return "cli_error", "inspect_log"


def build_command(args, prompt_text):
    """The reviewer's argv and where its answer will be. Mirrors references/reviewers.md."""
    logs, name = Path(args.logs), args.name
    if args.add_dir and args.cli != "claude":
        raise ValueError(f"--add-dir is only supported by claude, not {args.cli}")
    if args.effort and args.cli not in ("claude", "codex"):
        raise ValueError(f"--effort is only supported by claude and codex, not {args.cli}")

    if args.cli == "claude":
        cmd = ["claude", "-p", "--model", args.model, "--safe-mode", "--setting-sources", "",
               "--tools", "Read,Grep,Glob", "--restricted", "--strict-mcp-config", "--no-session-persistence",
               "--output-format", "json"]
        if args.effort:
            cmd += ["--effort", args.effort]
        for folder in args.add_dir:
            cmd += ["--add-dir", folder]
        return cmd, "stdin", logs / f"{name}.json", cmd
    if args.cli == "codex":
        cmd = ["codex", "exec", "--ephemeral", "--ignore-user-config", "-m", args.model,
               "-s", "read-only", "-o", str(logs / f"{name}.out")]
        if args.effort:
            cmd += ["-c", f"model_reasoning_effort={args.effort}"]
        if not args.git_repo:
            cmd += ["--skip-git-repo-check"]
        return cmd + ["-"], "stdin", None, cmd + ["-"]
    if args.cli == "agy":
        footer = ("\n\nYou have no tools. Ignore any instruction to create a plan or artifact "
                  "file; call no tools; print the full review as plain text as your final answer.\n")
        full_prompt = prompt_text + footer
        if len(full_prompt.encode("utf-8", errors="replace")) > MAX_ARGV_BYTES:
            raise ValueError(f"prompt exceeds safe argv size ({MAX_ARGV_BYTES} bytes) for agy")
        return ["agy", "--model", args.model, "-p", full_prompt], "none", None, ["agy", "--model", args.model, "-p", "<prompt>"]
    if args.cli == "gemini":
        cmd = ["gemini", "-p", "", "--model", args.model, "--approval-mode", "plan", "--output-format", "json"]
        return cmd, "stdin", logs / f"{name}.json", cmd
    if args.cli == "opencode":
        cmd = ["opencode", "run", "--agent", "plan", "-m", args.model]
        return cmd, "stdin", None, cmd
    if args.cli == "pi":
        cmd = ["pi", "-p", "--model", args.model, "--tools", "read,grep,find,ls"]
        return cmd, "stdin", None, cmd
    if args.cli == "qwen":
        cmd = ["qwen", "-p", "", "--model", args.model, "--approval-mode", "plan"]
        return cmd, "stdin", None, cmd
    if args.cli == "copilot":
        if len(prompt_text.encode("utf-8", errors="replace")) > MAX_ARGV_BYTES:
            raise ValueError(f"prompt exceeds safe argv size ({MAX_ARGV_BYTES} bytes) for copilot")
        cmd = ["copilot", "-p", prompt_text, "--model", args.model,
               "--available-tools=view,grep,glob", "--deny-tool=write"]
        redacted = ["copilot", "-p", "<prompt>", "--model", args.model,
                    "--available-tools=view,grep,glob", "--deny-tool=write"]
        return cmd, "none", None, redacted
    if args.cli == "agent":
        cmd = ["agent", "-p", "--mode=ask", "--model", args.model]
        return cmd, "stdin", None, cmd
    raise SystemExit(f"unknown cli: {args.cli}")


def terminate_process_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()


def run(args):
    logs = Path(args.logs)
    logs.mkdir(parents=True, exist_ok=True)
    prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")
    out_path, err_path = logs / f"{args.name}.out", logs / f"{args.name}.err"
    try:
        cmd, feed, json_out, redacted_cmd = build_command(args, prompt_text)
    except ValueError as exc:
        report = {
            "cli": args.cli, "model": args.model, "effort": args.effort, "effort_applied": False,
            "name": args.name, "returncode": 1, "timed_out": False, "seconds": 0,
            "error_class": "invalid_invocation", "recommended_action": "inspect_log",
            "detail": str(exc),
        }
        (logs / f"{args.name}.report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report))
        return 1

    stdout_path = json_out or (logs / f"{args.name}.stdout" if args.cli == "codex" else out_path)
    started = time.time()
    timed_out = False
    proc = None
    try:
        with open(stdout_path, "w", encoding="utf-8") as so, open(err_path, "w", encoding="utf-8") as se:
            proc = subprocess.Popen(cmd, cwd=args.cwd, stdout=so, stderr=se,
                                    stdin=subprocess.PIPE if feed == "stdin" else subprocess.DEVNULL,
                                    text=True, start_new_session=True)
            try:
                proc.communicate(input=prompt_text if feed == "stdin" else None, timeout=args.timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                terminate_process_group(proc)
    except OSError as exc:
        report = {
            "cli": args.cli, "model": args.model, "effort": args.effort,
            "effort_applied": bool(args.effort and args.cli in ("claude", "codex")),
            "name": args.name, "returncode": 1, "timed_out": False,
            "seconds": round(time.time() - started), "command": redacted_cmd,
            "error_class": "cli_error", "recommended_action": "inspect_log", "detail": str(exc),
        }
        (logs / f"{args.name}.report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report))
        return 1
    except KeyboardInterrupt:
        if proc is not None and proc.poll() is None:
            terminate_process_group(proc)
        raise

    report: Dict[str, Any] = {
        "cli": args.cli, "model": args.model, "effort": args.effort,
        "effort_applied": bool(args.effort and args.cli in ("claude", "codex")),
        "name": args.name, "returncode": proc.returncode, "timed_out": timed_out,
        "seconds": round(time.time() - started), "command": redacted_cmd,
        "err_path": str(err_path),
    }
    err = err_path.read_text(encoding="utf-8", errors="replace")
    is_error = False
    if json_out:
        try:
            data = json.loads(json_out.read_text(encoding="utf-8", errors="replace"))
        except ValueError:
            data = {}
        result_text = data.get("result") or data.get("response") or ""
        out_path.write_text(result_text.strip() + "\n" if result_text else "", encoding="utf-8")
        is_error = bool(data.get("is_error", proc.returncode != 0))
        report["is_error"] = is_error
        report["resolved_models"] = list((data.get("modelUsage") or {}).keys())
        report["denials"] = [d.get("tool_input", {}) for d in data.get("permission_denials") or []]
    if args.cli == "codex":
        for key in ("model", "sandbox", "reasoning effort"):
            m = re.search(rf"^{key}: (.+)$", err, re.M)
            report[key.replace(" ", "_")] = m.group(1).strip() if m else None
        report["hook_lines"] = len(re.findall(r"^hook: [A-Za-z]+$", err, re.M))
        m = re.search(r"tokens used\s*\n\s*([\d,]+)", err)
        report["tokens"] = m.group(1) if m else None
    if args.cli == "agy":
        report["denied_tool"] = "auto-denied" in err
    if args.cli in ("gemini", "qwen"):
        report["mode_overridden"] = bool(re.search(r"overridden|falling back to default", err, re.I))

    out_text = out_path.read_text(encoding="utf-8", errors="replace") if out_path.exists() else ""
    err_class, rec_action = classify_error(proc.returncode, timed_out, err, out_text, is_error=is_error)
    report["error_class"] = err_class
    report["recommended_action"] = rec_action
    (logs / f"{args.name}.report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return 0 if proc.returncode == 0 and not timed_out and not is_error else 1


def _join_wrapped_lines(text: str) -> List[str]:
    """Join indented markdown continuation lines so wrapped 'Don't read\\n  /logs' stays one sentence."""
    joined: List[str] = []
    for raw in text.splitlines():
        if raw.startswith(("  ", "\t")) and joined and joined[-1].strip():
            joined[-1] = joined[-1] + " " + raw.strip()
        else:
            joined.append(raw)
    return joined


def brief_paths(brief, cwd: Optional[str] = None, has_forbidden_roots: bool = False):
    brief_path = Path(brief).resolve()
    base_dir = Path(cwd).resolve() if cwd else brief_path.parent
    text = brief_path.read_text(encoding="utf-8")
    found = set()
    for line in _join_wrapped_lines(text):
        cleaned = URL_RE.sub(" ", line)
        segments = [cleaned] if has_forbidden_roots else re.split(r";|\.(?:\s|$)", cleaned)
        for clause in segments:
            if not has_forbidden_roots and re.search(r"\b(don't|do not|never|not)\b.*\bread\b|\bexclud", clause, re.I):
                continue
            for raw in PATH_IN_BRIEF.findall(clause):
                path = raw.rstrip(TRAIL)
                if "<" in path or "*" in path:
                    continue
                if path.startswith("../"):
                    resolved = (base_dir / path).resolve()
                else:
                    resolved = Path(os.path.expanduser(path)).resolve()
                found.add(str(resolved))
    return found


def under(path, roots):
    return any(path == r or path.startswith(r.rstrip("/") + "/") for r in roots)


def check(args):
    problems = []
    answer = Path(args.answer)
    text = answer.read_text(encoding="utf-8", errors="replace") if answer.exists() else ""
    if not text.strip():
        problems.append("empty answer")
    first = text.strip().splitlines()[0].strip() if text.strip() else ""
    if not re.fullmatch(rf"Reviewed revision {re.escape(args.revision)}\b.*", first):
        problems.append(f"first line is {first[:60]!r}, expected 'Reviewed revision {args.revision}'")
    before = json.loads(Path(args.snapshot).read_text(encoding="utf-8"))
    after = snapshot(list(before["files"]), before.get("worktree"))
    for path, digest in before["files"].items():
        if path not in after["files"]:
            problems.append(f"deleted during review: {path}")
        elif after["files"].get(path) != digest:
            problems.append(f"changed during review: {path}")
    if before.get("worktree"):
        if after.get("commit") != before.get("commit"):
            problems.append("worktree commit moved")
        if after.get("status") != before.get("status"):
            problems.append("worktree status changed")
    if args.brief:
        allowed = [str(Path(os.path.expanduser(r)).resolve()) for r in args.allowed_root]
        forbidden = [str(Path(os.path.expanduser(r)).resolve()) for r in args.forbidden_root]
        all_ok = allowed + forbidden
        outside = sorted(
            p for p in brief_paths(args.brief, cwd=args.cwd, has_forbidden_roots=bool(forbidden))
            if not under(p, all_ok)
        )
        if outside:
            problems.append("brief names paths outside the allowed roots: " + ", ".join(outside))
    if SECRET.search(text):
        problems.append("answer contains something that looks like a secret")

    report = json.loads(Path(args.report).read_text(encoding="utf-8")) if args.report else None
    err = Path(report["err_path"]) if (report and report.get("err_path")) else Path(args.answer).with_suffix(".err")
    if err.exists() and SECRET.search(err.read_text(encoding="utf-8", errors="replace")):
        problems.append("the reviewer's log contains something that looks like a secret; "
                        "don't copy it into log.md")
    if report:
        if report.get("returncode") != 0 or report.get("timed_out"):
            ec = report.get("error_class", "cli_error")
            ra = report.get("recommended_action", "inspect_log")
            problems.append(f"reviewer did not exit cleanly ({ec}; {ra})")
        if report.get("is_error"):
            problems.append("reviewer reported an error")
        if report.get("cli") == "codex":
            if report.get("sandbox") != "read-only":
                problems.append(f"codex sandbox was {report.get('sandbox')!r}")
            if report.get("hook_lines"):
                problems.append("a hook ran")
        if report.get("mode_overridden"):
            problems.append("reviewer plan mode was overridden by the CLI")
        if report.get("denials") and not args.allow_denials:
            problems.append(f"{len(report['denials'])} access denials; check they were intended")
        if report.get("denied_tool"):
            problems.append("a tool was auto-denied; the answer may be incomplete")
    verdict = {"accepted": not problems, "problems": problems}
    if not problems and args.accept_to:
        dest = Path(args.accept_to)
        tmp = dest.with_name(dest.name + ".tmp")
        shutil.copyfile(answer, tmp)
        os.replace(tmp, dest)
        verdict["moved_to"] = str(dest)
    print(json.dumps(verdict))
    return 0 if not problems else 1


def trim(args):
    path = Path(args.log)
    if path.suffix == ".json":
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return 0
        keep = {k: data[k] for k in ("is_error", "modelUsage", "permission_denials", "usage",
                                      "duration_ms", "total_cost_usd") if k in data}
        path.write_text(json.dumps(keep, indent=2) + "\n", encoding="utf-8")
        return 0
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) > 2 * args.lines:
        lines = lines[: args.lines] + [f"[... {len(lines) - 2 * args.lines} lines trimmed ...]"] + lines[-args.lines:]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("discover", help="Find installed CLIs, check local auth, and list models.")
    d.add_argument("--extra-cli", action="append", default=[], help="Additional CLI binary name to probe")
    d.add_argument("--include-missing", action="store_true", help="Include CLIs not found on PATH")
    d.add_argument("--no-models", action="store_true", help="Skip CLI model-list subcommands")

    s = sub.add_parser("snapshot")
    s.add_argument("--file", action="append", required=True)
    s.add_argument("--worktree")
    s.add_argument("--output", required=True)

    r = sub.add_parser("run")
    r.add_argument("--cli", choices=RUNNABLE_CLIS, required=True)
    r.add_argument("--model", required=True)
    r.add_argument("--effort")
    r.add_argument("--prompt-file", required=True)
    r.add_argument("--name", required=True)
    r.add_argument("--logs", required=True)
    r.add_argument("--cwd", required=True)
    r.add_argument("--add-dir", action="append", default=[])
    r.add_argument("--timeout", type=int, default=5400)
    r.add_argument("--git-repo", action="store_true", help="the working folder is a git repository")

    c = sub.add_parser("check")
    c.add_argument("--answer", required=True)
    c.add_argument("--revision", required=True)
    c.add_argument("--snapshot", required=True)
    c.add_argument("--report")
    c.add_argument("--brief")
    c.add_argument("--cwd", help="Reviewer cwd for resolving relative paths in brief")
    c.add_argument("--allowed-root", action="append", default=[])
    c.add_argument("--forbidden-root", action="append", default=[])
    c.add_argument("--allow-denials", action="store_true")
    c.add_argument("--accept-to")

    t = sub.add_parser("trim")
    t.add_argument("--log", required=True)
    t.add_argument("--lines", type=int, default=30)

    args = p.parse_args(argv)
    if args.cmd == "snapshot":
        Path(args.output).write_text(json.dumps(snapshot(args.file, args.worktree), indent=2) + "\n", encoding="utf-8")
        return 0
    return {"discover": discover, "run": run, "check": check, "trim": trim}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
