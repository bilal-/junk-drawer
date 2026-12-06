#!/usr/bin/env python3
"""Mechanical anti-test-gaming, assertion-delta, and boundary-file gate for night-shift.

Run by the author before committing AND rerun by the independent reviewer on base..HEAD.
Exit codes:
  0  Clean (no integrity flags)
  2  Flags raised (requires explicit justification & independent reviewer verification)
  1  Invocation or git error

Zero external dependencies; Python 3.9+ stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

TEST_PATH_RE = re.compile(
    r"(?:^|/)(?:__tests__|tests?|specs?|Test|Tests)/"
    r"|(?:^|/)test_[^/]+\.[^/]+$"
    r"|(?:[._-](?:test|spec)|Tests?)\.[^/]+$",
    re.IGNORECASE,
)

SKIP_FOCUS_RE = re.compile(
    r"\b(?:it|test|describe|context)\.(?:only|skip)\s*\("
    r"|\b(?:fit|fdescribe|xit|xdescribe|xtest)\s*\("
    r"|@(?:Disabled|Ignore)\b"
    r"|#\[ignore\b"
    r"|\bt\.Skip(?:f|Now)?\s*\("
    r"|\bXCTSkip\b"
    r"|\bpytest\.mark\.(?:skip|skipif|xfail)\b"
    r"|@unittest\.skip\b"
)

SUPPRESSION_RE = re.compile(
    r"@ts-(?:ignore|expect-error|nocheck)\b"
    r"|eslint-disable\b"
    r"|#\s*(?:noqa|type:\s*ignore|pragma:\s*no\s*cover)\b"
    r"|//\s*nolint\b"
    r"|@Suppress(?:Warnings|Lint)?\b"
    r"|#\[allow\("
    r"|swiftlint:disable\b"
    r"|rubocop:disable\b"
    r"|(?:istanbul|c8|v8)\s+ignore\b"
)

CI_BYPASS_RE = re.compile(
    r"\|\|\s*true\b"
    r"|continue-on-error\s*:\s*true\b"
    r"|--passWithNoTests\b"
    r"|--no-verify\b"
    r"|-DskipTests\b"
    r"|^\s*if\s*:\s*false\b"
)

ASSERTION_RE = re.compile(
    r"\b(?:expect\s*\(|assert(?:Equal|NotEqual|True|False|Raises|In|Is|That|Equals|NotNull|Throws)?\b"
    r"|XCTAssert\w*\s*\(|require\.\w+\s*\(|assert\.\w+\s*\(|should\b|toEqual|toBe|toMatch|toThrow)"
)

BOUNDARY_PATTERNS = [
    ("dependency_manifest", re.compile(r"(?:^|/)(?:package\.json|package-lock\.json|yarn\.lock|pnpm-lock\.yaml|Cargo\.toml|Cargo\.lock|go\.mod|go\.sum|pyproject\.toml|requirements[^/]*\.txt|Gemfile(?:\.lock)?|Podfile(?:\.lock)?|pubspec\.(?:yaml|lock)|composer\.(?:json|lock))$")),
    ("ci_config", re.compile(r"(?:^|/)(?:\.github/workflows/|\.gitlab-ci\.yml$|Jenkinsfile$|\.circleci/|buildkite\.ya?ml$)")),
    ("schema_or_migration", re.compile(r"(?:^|/)(?:migrations/|schema\.(?:sql|prisma|graphql)$|.*\.proto$|openapi[^/]*\.(?:ya?ml|json)$|swagger[^/]*\.(?:ya?ml|json)$)", re.IGNORECASE)),
    ("lint_or_type_config", re.compile(r"(?:^|/)(?:tsconfig[^/]*\.json$|\.eslintrc[^/]*$|eslint\.config\.[^/]+$|ruff\.toml$|\.swiftlint\.yml$|\.rubocop\.yml$|jest\.config\.[^/]+$|vitest\.config\.[^/]+$)")),
]


def run_git(repo: Path, args: Sequence[str]) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(repo),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            timeout=30,
            check=False,
        )
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, "", str(exc)


def parse_diff(
    repo: Path,
    base: Optional[str],
    head: Optional[str],
    staged: bool,
    structural: bool,
    max_reviewable_loc: int,
) -> Dict[str, Any]:
    diff_args = ["diff", "-M", "--unified=0"]
    stat_args = ["diff", "-M", "--name-status"]
    if staged:
        diff_args.append("--cached")
        stat_args.append("--cached")
    else:
        rng = f"{base or 'HEAD~1'}..{head or 'HEAD'}"
        diff_args.append(rng)
        stat_args.append(rng)

    rc_s, name_status, err_s = run_git(repo, stat_args)
    if rc_s != 0:
        raise RuntimeError(err_s.strip() or "git diff --name-status failed")
    rc_d, patch_text, err_d = run_git(repo, diff_args)
    if rc_d != 0:
        raise RuntimeError(err_d.strip() or "git diff failed")

    pure_renames: set[str] = set()
    deleted_test_files: List[str] = []
    added_test_files: List[str] = []
    snapshot_edits: List[str] = []
    boundary_files: List[Dict[str, str]] = []

    for line in name_status.splitlines():
        if not line.strip():
            continue
        parts = line.split("\t")
        status = parts[0]
        path = parts[-1]
        if status == "R100":
            pure_renames.add(path)
        if status == "D" and TEST_PATH_RE.search(path):
            deleted_test_files.append(path)
        if status == "A" and TEST_PATH_RE.search(path):
            added_test_files.append(path)
        if path.endswith(".snap") or "__snapshots__" in path:
            snapshot_edits.append(path)
        for kind, rx in BOUNDARY_PATTERNS:
            if rx.search(path):
                boundary_files.append({"kind": kind, "path": path})
                break

    skip_focus_hits: List[Dict[str, Any]] = []
    suppression_hits: List[Dict[str, Any]] = []
    ci_bypass_hits: List[Dict[str, Any]] = []
    structural_test_edits: List[Dict[str, Any]] = []

    assertions_added = 0
    assertions_removed = 0
    reviewable_added = 0
    reviewable_deleted = 0

    old_file = ""
    cur_file = ""
    is_test_file = False
    for raw in patch_text.splitlines():
        if raw.startswith("--- a/"):
            old_file = raw[6:]
            continue
        if raw.startswith("--- /dev/null"):
            old_file = ""
            continue
        if raw.startswith("+++ b/"):
            cur_file = raw[6:]
            is_test_file = bool(TEST_PATH_RE.search(cur_file))
            continue
        if raw.startswith("+++ /dev/null"):
            cur_file = old_file
            is_test_file = bool(TEST_PATH_RE.search(cur_file))
            continue
        if raw.startswith(("--- ", "+++ ", "@@ ", "diff --git ", "index ", "rename ")):
            continue
        if raw.startswith("+"):
            body = raw[1:]
            if cur_file not in pure_renames:
                reviewable_added += 1
            if SKIP_FOCUS_RE.search(body):
                skip_focus_hits.append({"path": cur_file, "line": body.strip()[:120]})
            if SUPPRESSION_RE.search(body):
                suppression_hits.append({"path": cur_file, "line": body.strip()[:120]})
            if CI_BYPASS_RE.search(body):
                ci_bypass_hits.append({"path": cur_file, "line": body.strip()[:120]})
            if is_test_file and ASSERTION_RE.search(body):
                assertions_added += 1
                if structural:
                    structural_test_edits.append({"path": cur_file, "line": body.strip()[:120]})
        elif raw.startswith("-"):
            body = raw[1:]
            if cur_file not in pure_renames:
                reviewable_deleted += 1
            if is_test_file and ASSERTION_RE.search(body):
                assertions_removed += 1

    assertion_delta = assertions_added - assertions_removed
    flags: List[str] = []
    if skip_focus_hits:
        flags.append(f"skip_or_focus_added ({len(skip_focus_hits)})")
    if suppression_hits:
        flags.append(f"lint_or_type_suppression_added ({len(suppression_hits)})")
    if ci_bypass_hits:
        flags.append(f"ci_or_shell_bypass_added ({len(ci_bypass_hits)})")
    if deleted_test_files and len(deleted_test_files) > len(added_test_files):
        flags.append(f"test_files_deleted ({len(deleted_test_files)})")
    if assertion_delta < 0:
        flags.append(f"net_assertions_dropped ({assertion_delta})")
    if snapshot_edits:
        flags.append(f"snapshot_files_modified ({len(snapshot_edits)})")
    if boundary_files:
        flags.append(f"boundary_files_touched ({len(boundary_files)})")
    if structural and structural_test_edits:
        flags.append(f"assertion_lines_modified_in_structural_commit ({len(structural_test_edits)})")

    reviewable_loc = reviewable_added + reviewable_deleted
    return {
        "clean": len(flags) == 0,
        "flags": flags,
        "reviewable_loc": reviewable_loc,
        "exceeds_soft_loc_cap": reviewable_loc > max_reviewable_loc,
        "soft_loc_cap": max_reviewable_loc,
        "pure_renames_exempted": len(pure_renames),
        "assertions": {
            "added": assertions_added,
            "removed": assertions_removed,
            "net_delta": assertion_delta,
        },
        "deleted_test_files": deleted_test_files,
        "snapshot_edits": snapshot_edits,
        "boundary_files": boundary_files,
        "skip_focus_hits": skip_focus_hits[:20],
        "suppression_hits": suppression_hits[:20],
        "ci_bypass_hits": ci_bypass_hits[:20],
        "structural_test_edits": structural_test_edits[:20],
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Mechanical anti-test-gaming & boundary gate.")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--base", default=None, help="Base ref (default: HEAD~1)")
    parser.add_argument("--head", default=None, help="Head ref (default: HEAD)")
    parser.add_argument("--staged", action="store_true", help="Inspect staged diff (--cached)")
    parser.add_argument("--structural", action="store_true", help="Flag modified test assertions inside a structural commit")
    parser.add_argument("--max-reviewable-loc", type=int, default=400, help="Soft reviewable-LOC threshold (informational)")
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    try:
        report = parse_diff(
            repo=repo,
            base=args.base,
            head=args.head,
            staged=args.staged,
            structural=args.structural,
            max_reviewable_loc=args.max_reviewable_loc,
        )
    except RuntimeError as exc:
        print(f"diff_check.py: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2))
    return 0 if report["clean"] else 2


if __name__ == "__main__":
    sys.exit(main())
