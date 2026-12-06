# Fitness Functions, Quality Gates, Hot Paths & Doc-Gardening

Load this reference during Prepare and when auditing CI enforcement, performance hot paths, or documentation drift.

## 1. CI Enforcement Audit vs. Installed Tools

A tool listed in `package.json`, `pyproject.toml`, or `.swiftlint.yml` does not protect the repository unless it actually runs in CI.
1. Inspect CI workflows (`.github/workflows/`, `.gitlab-ci.yml`, `Makefile`, `scripts/`, pre-commit configs) and compare them with local build/lint/format/typecheck scripts.
2. **Record confirmed gaps as Medium findings** only when the check is applicable to the stack and no equivalent gate already covers it (e.g., missing formatter/import-order check, typecheck skipped in CI, tests only run on one platform).
3. **Do not install new tools or rewrite CI silently.** Measure the gap (e.g., count of files failing a locally installed formatter/linter in dry-run mode) and propose the exact command/rule in the report.
4. **Post-edit formatting:** always run the project's existing formatter and import sorter on every file you edit, then check the diff for unrelated rewrites.

## 2. Architectural Fitness Functions ("Golden Principles")

When recurring architectural drift appears (e.g., UI importing DB/persistence directly, circular imports, duplicated boundary parsers, raw design-token bypasses), **propose** a lightweight, mechanical fitness function native to the project's stack:
- **JS/TS:** `dependency-cruiser` or ESLint `no-restricted-imports` layer rules.
- **Go:** `go vet`, `golangci-lint` (`depguard`), or a small `go test` checking `go/parser` imports.
- **Python:** `import-linter` or `ruff` (`TID`/`BAN`) rules.
- **Rust:** workspace crate boundaries + `cargo clippy` / `cargo-deny`.
- **JVM / Kotlin:** `ArchUnit` or `Konsist` unit tests.
- **.NET:** `NetArchTest`.

## 3. Hot-Path Performance Discovery

Inspect repeated work in UI and request-serving units unless the user excluded performance. This complements—never replaces—structural discovery.
- **Where to look:** per-frame / per-render / per-view-body work (SwiftUI `body`, Compose `@Composable`, React render/memo, Flutter `build`), per-row list/table item builders, per-appearance hooks, and per-request middleware/handlers.
- **High-signal repeated costs:** parsing/decoding fonts, JSON, regexes, or images on every render/request; synchronous disk/crypto/hashing (`SHA-256`) on the main thread; N+1 queries; unbounded in-memory caches; oversized bundled assets.
- **Proof before keeping a perf edit:** record the candidate in the ledger first; establish a comparable baseline and after-measurement on the same workload and build. When timing is noisy or unavailable, deterministic work counts (e.g., decode/parse/query calls per render) prove reduced work—never claim wall-clock latency gains from counts alone. Do not add caching, memoization, or concurrency on intuition.

## 4. Doc-Gardening Boundaries

Stale documentation poisons both human and agent context, but policy files are guardrails:
- **Broken by this run:** if your rename, move, or interface cleanup breaks a path, symbol, or example in docs/comments, **update it in the same commit**.
- **Pre-existing stale facts:** broken file paths, dead CLI flags, or nonexistent symbols in README/docs/comments may be fixed in a **separate docs-only commit**.
- **Hard boundary — NEVER edit policy or rules in `AGENTS.md`, `CLAUDE.md`, or equivalent instruction files.** An autonomous run must not rewrite its own rules; report policy/instruction gaps to the user instead.
