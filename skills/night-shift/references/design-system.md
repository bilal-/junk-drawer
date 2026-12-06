# Design System & UI Consistency Audit

Load this reference whenever the requested scope includes UI (Web CSS/Tailwind/React/Vue/Svelte/Astro, iOS SwiftUI/UIKit, Android Compose/Views, or Flutter).

## 1. Visual Preservation Invariant (Critical)

Refactoring must preserve user-visible behavior and rendering:
- **Exact-value replacements are structural:** replacing a raw literal with a design token that resolves to the **exact same computed value** (e.g., `#333333` → `var(--color-ink)` where `--color-ink: #333333`, or `16px` → `spacing.md` where `spacing.md == 16px`) counts as a behavior-preserving structural commit.
- **Near-matches are design decisions, NOT structural refactors:** changing `#333` to `#2f2f2f`, altering padding from `14px` to `16px`, or unifying mismatched button heights changes what users see. **Propose these in the report** unless the user authorized visual/UI fixes or the mismatch is a confirmed defect (e.g., an unstyled browser-default control breaking the layout).
- **Visual proof:** when an authorized change affects rendered output, verify with available visual/snapshot checks (Playwright screenshots, Storybook/Chromatic, Paparazzi, swift-snapshot-testing, Flutter golden tests). If none exist, defer speculative visual tweaks.
- **Never invent a design system from scratch:** if the repo has no tokens, theme, or `DESIGN.md`, creating one is a migration—propose it in the report rather than introducing one unasked.

## 2. What to Audit Across Stacks

Treat `xray.py`'s `ui_literal_leads` as **search leads only**—never game literal counts by creating one-off global constants ("token inflation").

1. **Token & Theme Drift:**
   - Hardcoded colors (`#hex`, `rgb()`, `Color(0xFF...)`, `Color(red:)`), spacing (`padding: 13px`, `EdgeInsets.all(14)`, `Modifier.padding(14.dp)`), or typography (`font-size: 15px`, `Font.system(size:)`, `TextStyle(fontSize:)`) outside token/theme definition files where an exact-match token already exists.
   - Tailwind arbitrary values (`bg-[#...]`, `p-[13px]`, `text-[15px]`) bypassing the configured theme scale (note: standard Tailwind utility classes *are* tokens).
   - Ad-hoc inline `style="..."` / `style={{...}}` overrides duplicating or drifting from `DESIGN.md` or shared classes.
2. **Duplicated UI Primitives:**
   - Multiple local `Button`, `Card`, `Modal`/`Dialog`, `Input`/`TextField`, `Badge`, `EmptyState`, or `Dropdown` implementations outside the shared UI/design-system module.
   - Consolidate only when variants share the same interaction/accessibility contract; preserve intentional product-specific variants.
3. **Form-Control & Toolbar Consistency:**
   - CSS/theme selectors covering `input[type="search"]` and `select` while leaving `input[type="text"]`, `input[type="email"]`, or `textarea` at browser defaults.
   - Conflicting control heights, vertical baselines, focus rings, or disabled states in the same toolbar/form.
4. **Theme, Mode & Responsive Parity:**
   - Hardcoded light-mode colors breaking dark mode or high-contrast mode.
   - Fixed pixel widths or clipped toolbars breaking narrow viewports.
5. **Dead Styles & Unreferenced Tokens:**
   - CSS classes, custom properties (`--token-*`), or theme keys defined with zero references (verify dynamic class construction before deleting).

## 3. Mechanical Enforcement Proposals

If a repo has a real design system but lacks automated drift checks, **propose** (do not silently install) the smallest stack-native check:
- **Web / Tailwind / CSS:** `eslint-plugin-tailwindcss` (`no-arbitrary-value`), Stylelint (`color-no-hex`, `declaration-property-value-disallowed-list`), or `knip` for unused components.
- **iOS (SwiftUI/UIKit):** SwiftLint custom regex rules flagging raw `Color(red:` or magic `.padding(` outside the design-system target.
- **Android (Compose):** Konsist architectural tests or custom Android Lint rules blocking raw `Color(0xFF...)` / `.dp` outside the theme package.
- **Flutter:** `custom_lint` or analyzer rules flagging raw `EdgeInsets` / `Color(0xFF...)` outside theme definitions.
