# Architectural Refactoring Craft

Assess structure at three scales—**system/package**, **module/boundary**, and **local**—without letting local tidying substitute for a confirmed cross-unit problem.

## 1. Universal Design Heuristics

### Deep Modules (Ousterhout)
- **Shallow modules & pass-through methods:** interfaces whose complexity rivals their implementation, or layers that merely forward arguments to an adjacent layer. Collapse or deepen them so callers see a simpler contract.
- **Information leakage:** the same wire format, business rule, unit conversion, or invariant encoded in multiple modules, causing change amplification. Consolidate behind one domain owner.
- **Temporal decomposition:** splitting code by execution order (`Read` → `Process` → `Write`) instead of by design decisions/information hiding, forcing shared data-shape knowledge across sequential modules.
- **Pull complexity downwards:** absorb edge cases, normalization, and error translation inside the owning module instead of pushing coordination onto every caller.

### Connascence (Language-Agnostic Coupling)
Evaluate cross-boundary coupling by **Strength × Degree × Locality**:
- **Convert strong cross-boundary coupling to weaker forms:**
  - *Position (CoP)* (positional tuples/long arg lists) → *Name (CoN)* (options/named struct).
  - *Meaning (CoM)* (magic strings/ints like `status == 2`) → *Type (CoT)* (enum/value type).
  - *Algorithm (CoA)* (duplicated hash/validation/pricing formula across modules or platforms) → single shared owner or contract fixture.
  - *Execution / Value / Identity (CoE/CoV/CoI)* (must call `init()` before `run()`, or two fields must stay synced) → enforce via constructor/state machine/encapsulation.
- Keep unavoidable strong connascence **local** inside one module.

### AI-Velocity Tech Debt Anti-Patterns
High-velocity and AI-assisted codebases systematically accumulate:
- **Competing / parallel abstractions:** multiple HTTP clients, retry loops, date/currency formatters, or error wrappers introduced across sessions. Consolidate to the canonical owner.
- **Perpetual V1 silos & copy-paste drift:** 5+ line business logic blocks copied and patched independently.
- **Half-finished migrations:** v1 and v2 schemas, endpoints, or adapters coexisting indefinitely with dead legacy branches.
- **Dead feature flags & zombie shims:** rollout conditionals left after full launch, speculative `try/catch` blocks that swallow errors, unused props/options.
- **Barrel-file / re-export tangles:** deep `index.*` hubs creating circular dependencies and pulling unrelated graphs into every consumer.
- **Mock-wiring test slop:** tests that only verify mock call order instead of observable caller contracts, or UI tests whose selectors no longer exercise the claimed interaction.

## 2. Anti-Churn Guardrails

- **Smells are search leads, not verdicts.** `xray.py` hotspots, complexity percentiles, file length, and similarity scores never justify an edit by themselves. Name the concrete maintenance burden: which callers repeat a sequence, which copies must change together, which boundary leaks internals.
- **Rule of Three / Wrong Abstraction:** tolerate 2 small similar blocks when they change for different reasons; never merge unrelated concepts into a flag-heavy shared helper.
- **Preserve external contracts:** public APIs, wire/file formats, CLI flags, error semantics, ordering, defaults, and UI state lifetimes are contracts. Internal interfaces may change when all in-scope consumers migrate safely.
- **Check hidden callers before deleting or renaming:** reflection, DI/service registration, templates, config files, dynamic imports, generated consumers, and platform counterparts.

## 3. Safe Multi-Step Architectural Moves

For consequential refactors, record a **Change Contract** (Payoff, Invariants, Proof, Steps) and choose the simplest design that removes the problem:

1. **Find Seams & Lock Behavior (Feathers):** identify object/interface/link seams and add **characterization tests** on unchanged production code to pin actual behavior (including edge cases) before moving code. Commit characterization tests separately.
2. **Untangle Cycles:** break bidirectional module imports by extracting the shared contract/types to a lower-level owner or inverting the dependency via a narrow port/callback.
3. **Break Up God Modules (Strangler Fig / Extract Cohesive Owner):** peel off one cohesive responsibility at a time along domain boundaries (not arbitrary file-size splits), migrating callers in bounded green commits.
4. **Wide Interface Migrations (Branch-by-Abstraction):**
   - Step 1: Introduce the new interface/owner alongside the old one (or delegate old → new).
   - Step 2: Migrate callers in small, independently green commits (use LSP/AST codemods like `ast-grep` when available, then inspect all consumers).
   - Step 3: Verify zero remaining callers and remove the compatibility shim.
5. **Before/After Reality Check:** before keeping a refactor, verify it reduced caller burden or ownership ambiguity—not merely moved a tangle behind a new name or added configuration/indirection.
