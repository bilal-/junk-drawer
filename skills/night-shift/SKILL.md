---
name: "night-shift"
description: "Continuously improve or audit any repository's architecture, design system, and code quality without changing behaviour. Combines zero-dependency git/code X-ray scripts with area-by-lens discovery, deep-module refactoring, AI-debt cleanup, hot-path checks, mechanical diff-integrity gates, independent review, and self-cleaning state between runs. Use for nightly codebase upkeep, architectural refactoring, design-system cleanup, or reviewing a supplied branch, PR, commit range, path, or feature."
---

# Night shift

Continuously counter architectural decay, design-system drift, and high-velocity
tech debt on any repository without altering observable behaviour. Work
autonomously within the requested scope: for improvements, leave a tested,
committed local branch with demonstrated maintenance benefits; for audits,
leave source-backed findings. Every run leaves compact, self-cleaning state for
the next run. A successful upkeep run can make no code changes.

Discovery and regression review are separate jobs. A clean diff review never
means the untouched scope was inspected.

## Inputs

Ask only for information that blocks the work; infer and record the rest.
Routine refactoring decisions are yours within scope.

- **Scope:** whole repository by default, or a supplied branch, PR, commit
  range, path, feature, or package. Resolve change targets to fixed base and
  head SHAs (for "since X", base = X; for one commit, base = parent; for a
  branch/PR, merge base with default branch). On change targets, inspect the
  diff plus affected callers, contracts, platform counterparts, and existing
  equivalents of newly added rules—never widen into unrelated repo cleanup.
- **Action:** `audit` (report findings, no source edits or commits) or
  `improve` (night-shift, fix, improve, refactor—implement verified in-scope
  findings).
- **Focus:** `bugs`, `refactor`, or `both` (default: `both`). Structural
  discovery is required for `refactor` and `both`. Inspect hot-path costs
  unless performance is explicitly excluded.
- **Bar:** confirmed high and medium findings by default (`all` includes low).
  High = reachable correctness, data, or security risk. Medium = demonstrated
  maintenance burden, repeated hot-path cost scaling with normal use, or an
  applicable CI quality-enforcement gap. Taste is never a finding.
- **Budget & Cap:** default 8 rounds (a round = discovery, synthesis, optional
  bounded edits, and review). Implementation is capped at **1–3 coherent
  architectural themes (~400 reviewable lines/theme, exempting pure renames and
  codemods)** per run so branches stay reviewable. Caps limit implementation
  only, never discovery.
- **Push:** no by default. Commit locally; push only when explicitly authorized.

## Phase 0: Prepare & X-Ray

Everything before checkout ownership is **read-only**. Never run project gates
or repo-local tools on a checkout another run may mutate.

1. **Read project rules & contracts.** Read `AGENTS.md`, `CLAUDE.md`, README,
   `DESIGN.md`, build/CI configs, and relevant docs. Project rules beat generic
   advice. Audit what CI actually enforces vs. what is merely configured using
   [fitness and quality](references/fitness-and-quality.md). Never install
   tooling just to run this skill.
2. **Establish checkout ownership & backlog gate.**
   - Never edit the default branch directly; never switch another run's branch.
   - Run `python3 <skill_dir>/scripts/state.py init --repo .` (**dry-run**;
     lists cleanup candidates, v1 migration status, and unmerged
     `night-shift/*` branches without deleting anything).
   - If `v1_migration_needed` is true, run `state.py migrate-v1 --repo .` to
     preserve prior decisions and awaiting-integration fixes before any future
     pruning.
   - **Backlog gate:** for `improve` runs, continue an existing compatible
     rolling `night-shift/<target>` branch when present; if **≥ 3 unmerged
     `night-shift/*` branches** exist locally, switch to `audit` mode and stop
     under `Backlog-gated` until a human merges.
   - If another run may mutate the working tree, create an isolated worktree
     from the target snapshot and record it in `owned_worktrees`. If safe
     isolation cannot be established, continue read-only and report the blocker.
3. **Run the deterministic X-Ray (search leads only).**
   Run `python3 <skill_dir>/scripts/xray.py --repo .` (pass `--paths` for
   targeted scopes). It reports module areas, within-language indentation
   percentiles, git churn hotspots (excluding `Night-Shift-Refactor: true`
   commits and bulk reformats), temporal coupling pairs, UI literal leads, and
   installed polyglot tools (`PATH` and `node_modules/.bin` only—never `npx`).
   **Ground rule:** X-ray outputs and literal counts are *search leads to order
   inspection*, never scope limits or metrics to game.
4. **Detect stacks & run baseline gate.**
   Use [stack detection](references/stack-detection.md) and load **only** the
   linked stack sections relevant to the scope. In the owned checkout, run the
   required project gate (format, lint, typecheck, full required test suite)
   and record the baseline test count and commands. A failing baseline blocks
   edits whose safety depends on it; audits can continue read-only.

## Phase 1: Area × Lens Discovery

Map the full requested scope into meaningful **areas** (packages, subsystems,
features) reconciled against `xray.py`'s file inventory. Track coverage per
`area × applicable lens` (`architecture`, `ai-debt-and-docs`, `design-system`
when UI exists, `defects-and-hot-paths`) in `ledger.json` as `pending`,
`inspected`, `revisit`, or `blocked`, anchored to `(inspected_sha, rules_hash)`.
Carried coverage is valid only if `rules_hash` matches and no files in the area
changed since `inspected_sha`.

Order work by `xray.py` hotspots and temporal-coupling pairs, but inspect the
entire requested scope—hotspots set **order**, never **membership**.

- **Topology:** dispatch read-only scouts in parallel (or sequentially if
  sub-agents are unavailable) split by `area × lens`. Keep topology **flat by
  default**; allow at most **1 coordinator level** only when a large area will
  not fit in one scout's context. The root always owns coverage accounting,
  cross-area synthesis, edits, and closure.
- **Scout Contract (required on every scout):**
  1. Fixed target `area`, `lens`, and git snapshot SHA.
  2. Strictly read-only authority; read relevant craft reference
     ([architecture](references/architecture.md),
     [design system](references/design-system.md), or
     [fitness and quality](references/fitness-and-quality.md)) plus applicable
     stack rules.
  3. Inspect real source, callers, and tests—never treat directory listings or
     `xray.py` leads as coverage.
  4. Return a compact report (< 1,500 tokens): inspected paths, gaps/blockers,
     and evidence-backed findings (`severity`, `file:line`, concrete burden,
     affected consumers, proposed owner/fix).
  5. Use `NO FINDINGS` only for actually inspected source; a timed-out or
     incomplete scout gets at most **one** recovery attempt, else leaves
     coverage `pending`/`blocked`.
  6. A discovery scout or coordinator never independently reviews its own work.

## Phase 2: Root Synthesis & Change Contract

Reconcile all scout reports into one root ledger and verify connecting
cross-area flows against source. Compare observed module ownership and
dependency directions against `architecture_map` from prior runs to catch
drift. On change targets, label each finding `introduced`, `worsened`, or
`pre-existing` and prioritize the first two. Group symptoms under one root
cause and count the underlying improvement once. Never re-implement fixes
listed in `awaiting_integration` or re-argue `rejected`/`contested` decisions
unless premises or rules changed.

For `audit` runs, verify candidate findings against source, skip Phase 3, and
proceed to Phase 4 (coverage and finding validation).

For `improve` runs, select **1–3 coherent themes** within the implementation
cap (~400 reviewable lines/theme) and write a short **Change Contract** per
theme before editing:
- **Payoff:** concrete burden removed; before/after owners and dependency
  direction; affected consumers; intentional differences kept.
- **Invariants:** public APIs, wire/file formats, error/async semantics,
  ordering, state lifetimes, and visual rendering that must not change.
- **Proof:** existing tests plus any characterization/integration tests needed.
- **Steps:** small, independently green commits with clear rollback points.

Always verify the simplest fix first (deletion, local consolidation, or seam
before a new abstraction). If preservation cannot be proven with available
checks, defer the finding and continue safe work elsewhere.

## Phase 3: Small Green Steps & Mechanical Gates

- **Characterization tests first (refactors):** where coverage is thin, pin
  current observable behaviour on unchanged production code and commit those
  tests separately.
- **Failing test first (bug fixes):** reproduce the reachable defect with a
  test that fails without the fix and passes with it; commit test + fix
  together.
- **Separate structural (S) and behavioural (B) commits.** Tag night-shift
  commits with trailer `Night-Shift-Refactor: true` so `xray.py` excludes them
  from future churn hotspots. Use LSP/AST codemods (`ast-grep`) for mechanical
  fan-out when available, then inspect all consumers.
- **Design-system exact-value rule:** only exact-value token replacements count
  as structural commits. Near-matches (`#333` → `#2f2f2f`) are design decisions
  to propose, not apply silently. Visual changes require screenshot/snapshot
  proof or must be deferred.
- **Doc-gardening boundary:** update docs/comments broken by *this run's*
  renames or moves in the same commit; fix pre-existing stale *facts* (broken
  paths, commands, symbols) in a separate docs-only commit; **never edit
  policy or rules in `AGENTS.md` or `CLAUDE.md`**.
- **Propose, do not install, new CI/lint fitness functions** unless explicitly
  requested.
- **Mandatory pre-commit gate:**
  1. Run project formatter/import sorter on edited files and inspect diff.
  2. Run `python3 <skill_dir>/scripts/diff_check.py --repo . --staged` (add
     `--structural` for S-commits). Undo any test-gaming, loosened assertions,
     lint suppressions, or unapproved boundary changes.
  3. Run the full required project gate (and confirm test count did not drop
     below baseline). Commit only on green.

## Phase 4: Independent Review & Round Loop

Follow [review and state](references/review-and-state.md):
- Dispatch a **fresh, read-only independent reviewer** (different model family
  preferred; another CLI or `crossfire` are options) with a **blind initial
  pass** before seeing your payoff or ledger.
- For `improve` runs, the reviewer **must rerun**
  `python3 <skill_dir>/scripts/diff_check.py --repo . --base <base> --head <head>`
  and evaluate both *Preservation* and *Design/Coverage*. For `audit` runs, it
  validates findings and source coverage.
- If no independent reviewer is available, run the qualified self-review
  fallback in [review and state](references/review-and-state.md) and never
  claim an unqualified `Clean` or `Audit complete`.
- Make verified review objections the next round's priority before new work.
  Loop back to Phase 1 if uncovered `pending`/`revisit` areas remain within
  budget; stop when a stop rule in [review and state](references/review-and-state.md)
  applies.

## Recovery & Boundaries

- **Gate fails on a change:** fix at most twice; otherwise discard/revert only
  that finding's edits (use a revert commit if already committed—never rewrite
  shared history), mark `deferred`, and continue safe work elsewhere.
- **Flaky test:** rerun once against baseline; record pre-existing flakes,
  never skip or loosen them.
- **Never leave unfinished edits or known regressions.** Leave a clean working
  tree passing the required gate before stopping.
- **Unattended safety:** never force-push, publish, deploy, run live migrations,
  or upgrade dependencies without explicit approval.

## Phase 5: Clean Handoff & Report

Persist updated decisions, `awaiting_integration`, `coverage_map`, and
`architecture_map` via `state.py update`, then run:
`python3 <skill_dir>/scripts/state.py finish --repo . --summary-file <tmp_md> --prune`
(enforces text-only state with a 5 MB warning, keeps last 3 run summaries, and
safely prunes only owned, clean, unlocked worktrees and strictly merged
ancestor branches). Outside git, include the handoff inline in the report.

Report in plain words: target & resolved base/head, action, stop rule, rounds,
coverage by `area × lens` (fresh vs. carried vs. pending/blocked), structural
improvements vs. behavioural fixes, `diff_check.py` + gate results (with test
counts and reviewer model), doc/fitness proposals, rejected/contested/deferred
decisions, manual cleanup candidates (e.g., squash-merged branches), and
branch/SHA/push status.
