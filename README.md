# junk-drawer

Every house has one drawer where the useful things end up: the tape, the
batteries, the key nobody can place but nobody throws out. This is that
drawer, for agent skills.

Each skill is a plain `SKILL.md` in the open [Agent Skills](https://agentskills.io)
format, so it works in Claude Code, Codex, Gemini CLI, and most other agent
harnesses. Install one, or the whole drawer.

## What's in the drawer

<!-- skills: written by tools/build.py from drawer.json -->
| Skill | What it does |
| --- | --- |
| [`crossfire`](skills/crossfire/SKILL.md) | Turns an idea, RFC, or draft into a design and plan that holds up: auto-discovers installed AI CLIs and local auth across 12 tools, skips unauthenticated or out-of-token models via a fallback ladder, runs traditional and adversarial reviews across diverse model families, and hands you a coverage table and owner decisions. |
| [`docsmith`](skills/docsmith/SKILL.md) | Reviews or builds decks, spreadsheets, documents, Markdown, and wiki pages: structure, layout, accessibility, editability, formulas, and charts, backed by a zero-dependency OOXML/Markdown/PDF auditor, WCAG 2.2 contrast calculator, and visual renderer. Follows your DESIGN.md, brand, or template. |
| [`night-shift`](skills/night-shift/SKILL.md) | Continuously improves or audits any repository's architecture, design system, and code quality without changing behaviour. Pairs zero-dependency git/code X-ray, self-cleaning state, and diff-integrity scripts with area-by-lens discovery, deep-module refactoring, AI-debt cleanup, and independent review. |
| [`strongbox`](skills/strongbox/SKILL.md) | Backs up and encrypts what Git cannot give back: signing keys, API credentials, private config, Apple signing cues, and local state. Discovers secrets across stacks without leaking values, builds a checksummed owner-only folder, and seals it with age, gpg, or openssl. |
| [`unslop`](skills/unslop/SKILL.md) | Makes a draft read like a clear, thoughtful person wrote it: strips AI tells (dashes, negative parallelisms, trailing -ing clauses, bold-lead bullet templates, chat residue), swaps corporate fog for plain words, checks readability and rhythm with a built-in linter, and keeps the writer's voice. |
<!-- /skills -->

## Install

Pick whichever suits you. Each way works for one skill or for all of them.

### With `npx skills` (recommended)

[`skills`](https://github.com/vercel-labs/skills) is an open installer that
knows where some sixty agent harnesses keep their skills, and installs into
every one it finds.

```sh
npx skills add bilal-/junk-drawer --skill unslop -g    # one skill, every harness, for your user
npx skills add bilal-/junk-drawer --all                 # everything, no questions
npx skills add bilal-/junk-drawer --list                # see what's here first
```

Add `-a <harness>` to install for one harness only, for example
`-a claude-code`, `-a codex`, `-a qwen-code`, `-a kimi-code-cli`, or
`-a antigravity-cli`. It needs Node.js, and it sends anonymous install counts;
see its README to turn that off.

### With `curl`, no Node needed

```sh
curl -fsSL https://raw.githubusercontent.com/bilal-/junk-drawer/main/install.sh | sh                  # everything
curl -fsSL https://raw.githubusercontent.com/bilal-/junk-drawer/main/install.sh | sh -s -- unslop     # one skill
```

It downloads the drawer and copies the skills into every harness it finds:
Claude Code, Codex, Gemini CLI, Antigravity CLI, Qwen Code, OpenCode, GitHub
Copilot, Cursor, and the shared `~/.agents/skills` folder. It never replaces a
skill of the same name that it did not install, unless you pass `--force`, and
then it moves the old one to `~/.junk-drawer-backups`. Pass `--dry-run` to see what it would
do, `--agent <name>` to pick a harness, and `--dir <path>` for any other.

Read [`install.sh`](install.sh) before you pipe it to `sh`; it is short on
purpose.

### By hand

A skill is one folder. Copy it into your harness's skills folder:

| Harness | Skills folder |
| --- | --- |
| Claude Code | `~/.claude/skills/` |
| Codex | `~/.codex/skills/` |
| Gemini CLI | `~/.gemini/skills/` |
| Antigravity CLI (`agy`) | `~/.gemini/antigravity-cli/skills/` |
| Qwen Code | `~/.qwen/skills/` |
| Kimi Code CLI, and others that share it | `~/.agents/skills/` |
| OpenCode | `~/.config/opencode/skills/` |
| GitHub Copilot | `~/.copilot/skills/` |
| Cursor | `~/.cursor/skills/` |

Copy the whole folder: some skills carry more than `SKILL.md` (docsmith has
a `references/` folder it reads). From a download of the repository:

```sh
curl -fsSL https://codeload.github.com/bilal-/junk-drawer/tar.gz/main | tar -xz
mkdir -p ~/.claude/skills && cp -R junk-drawer-main/skills/docsmith ~/.claude/skills/
```

For one project instead of your user, most harnesses read the same folder
inside the project (`.claude/skills/`, `.agents/skills/`); OpenCode reads
`.opencode/skills/`. Check your harness's docs.

### From a marketplace

| Harness | Add the drawer | Install a skill |
| --- | --- | --- |
| Claude Code | `/plugin marketplace add https://github.com/bilal-/junk-drawer.git` | `/plugin install unslop@junk-drawer` |
| Codex | `codex plugin marketplace add bilal-/junk-drawer` | `codex plugin add unslop@junk-drawer` |
| Gemini CLI | `gemini extensions install https://github.com/bilal-/junk-drawer` | (installs every skill) |

Each skill is its own plugin, and `the-whole-drawer` installs them all. Claude Code
needs the full URL: its `owner/repo` shorthand refuses an owner whose name ends
in a hyphen.

## Updating and removing

| How you installed | Update | Remove |
| --- | --- | --- |
| `npx skills` | `npx skills update` | `npx skills remove unslop -g` (drop `-g` for a project install) |
| `curl` | run the same command again | the same command, ending `sh -s -- --uninstall` |
| From a checkout (`./install.sh --link`) | `git pull` | `./install.sh --uninstall` |
| Claude Code | `/plugin marketplace update junk-drawer` | `/plugin uninstall unslop@junk-drawer` |
| Codex | `codex plugin marketplace upgrade junk-drawer` | `codex plugin remove unslop@junk-drawer` |
| Gemini CLI | `gemini extensions update junk-drawer` | `gemini extensions uninstall junk-drawer` |

## Adding a skill

1. Make `skills/<name>/SKILL.md`, with `name` and `description` frontmatter.
2. Add it to [`drawer.json`](drawer.json).
3. Run `tools/build.py` to write every harness's manifest, and commit them.

`tools/check.sh` checks all of this, and runs before every commit once you run
`tools/setup.sh`. See [`AGENTS.md`](AGENTS.md) for the rules.

## License

[MIT](LICENSE).
