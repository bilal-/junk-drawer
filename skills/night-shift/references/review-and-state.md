# Independent Review, Stop Rules & Ledger Schema

Load this reference before dispatching independent review or updating `.git/night-shift/ledger.json`.

## 1. Independent Reviewer Protocol

Discovery scouts and coordinators **cannot** independently review work they produced or synthesized.
- **Preferred reviewer:** a fresh, read-only agent on a **different model family** (via another installed CLI, API, or `crossfire` as one option); a fresh same-model read-only agent is also independent of the author.
- **Invoke safely:** use documented read-only, non-interactive flags with a timeout and closed stdin. Give repository access, not just an isolated diff.
- **Two-phase review inside one bounded contract:**
  1. **Blind initial pass:** provide scope, target/base/head SHAs, focus/bar, project constraints, relevant stack rules, and validation gaps. **Withhold** earlier verdicts and the author's preferred solution.
  2. **Reconciliation pass:** after initial observations, supply the diff/commits (if improvement mode), proposed payoff, and relevant rejected/contested ledger entries.
- **Mandatory mechanical re-check:** for improvement runs, the reviewer MUST independently rerun `python3 <skill_dir>/scripts/diff_check.py --repo . --base <base> --head <head>` and verify any raised flags, test counts vs. baseline, and affected callers.
- **Two assessments:**
  - *Preservation (improvements only):* regressions, missed callers/consumers, contract/lifecycle/visual changes, weakened tests, unsupported equivalence claims.
  - *Design & Coverage (all runs):* did the change actually reduce caller burden/coupling (not relocate it), are findings source-backed, and are any in-scope areas or cross-unit boundaries uninspected?
- **Output format:** severity, `file:line`, concrete evidence, suggested fix, and actual inspected coverage + gaps. Use `NO FINDINGS` only for inspected source. A failed or timed-out review is never clean.

### Self-Review Fallback (When No Independent Reviewer Is Available)
Perform a separate self-review of source, diff, callers, `diff_check.py`, and gate output. Retain a change only if required checks pass and no safety objection remains; mark it `fixed <sha> (self-reviewed; independent review pending)` (or for audits: `self-challenged; independent validation pending`). Queue review of the retained commit/finding in the ledger; **never** claim an unqualified `Clean` or `Audit complete` from self-review.

## 2. Stop Rules

| Stop Rule | When It Applies |
| --- | --- |
| **Clean** | Every in-scope `area × lens` is `inspected` at valid commit+rules-hash (report carried vs. fresh separately), no qualifying findings remain, final changes passed `diff_check.py`, required gates, and independent review with zero review debt. |
| **Audit complete** | Requested scope and boundaries inspected to the bar and independently validated (audit-only). Findings may remain. |
| **Review-limited** | Actionable discovery/fixes finished, but independent validation is unavailable. Carry review tasks into handoff. |
| **Budget** | Round, time, or spend cap reached. Finish or revert the current step within reserved budget; report pending coverage honestly. |
| **Backlog-gated** | Unmerged `night-shift/*` branches reached the backlog cap (default 3); run switched to audit-only until a human merges. |
| **No safe remaining work** | Remaining findings are deferred/contested and no other in-scope unit can be usefully inspected. |
| **No progress** | 3 rounds produce only rework, oscillation, or failed attempts without a retained improvement or new coverage. |
| **Broken ground** | Required baseline gate or environment failure cannot be recovered. |

## 3. Compact Ledger Schema (`.git/night-shift/ledger.json`)

Managed atomically by `scripts/state.py` (text-only state, size warning > 5 MB; old run summaries pruned to last 3, while `ledger.json` persists long-term memory):
- **`decisions[]`**: `{id, status (rejected|contested|deferred|fixed), summary, reason, reconsider_when, recorded_at}` — never pruned by run retention so rejected proposals are never re-argued unless premises/rules change.
- **`awaiting_integration[]`**: `{id, branch, sha, summary, recorded_at}` — prevents re-implementing fixes already sitting on an unmerged branch.
- **`coverage_map{}`**: keyed by `"<area>::<lens>"` → `{status (pending|inspected|revisit|blocked), inspected_sha, rules_hash, updated_at}`. Carried coverage is valid only when `rules_hash` matches and no files in `<area>` changed since `inspected_sha`; otherwise mark `revisit`.
- **`architecture_map{}`**: keyed by `<module/area>` → `{owner, depends_on: [...], invariants: [...]}` — compared across runs to detect architectural drift.
- **`owned_branches[]` / `owned_worktrees[]`**: exact branches/worktrees created by `night-shift` so `state.py finish --prune` only touches what it owns.
