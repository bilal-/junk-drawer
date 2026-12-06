---
name: "unslop"
description: "Make writing sound human, clear, and easy to read: strip AI-writing tells (em-dashes, negative parallelisms, trailing -ing clauses, bold-lead bullet templates, chat residue), replace Latinate/corporate fog with simple everyday words, vary sentence rhythm naturally, verify with a built-in linter, and preserve the writer's voice. Use when humanizing, simplifying, tightening, or cleaning up any draft, email, doc, README, or post."
---

# Unslop

Make the draft read like a clear, thoughtful person wrote it. Use simple words,
cut machine-written patterns, keep every fact accurate, and protect the writer's
voice.

Read [before/after examples](references/examples.md) to calibrate tone and
[plain words](references/plain-words.md) when simplifying heavy vocabulary.

## Priority when rules conflict

1. **Facts first.** Never invent facts, quotes, examples, or numbers. Flag
   missing evidence or broken math instead of papering over it.
2. **Hard tells next.** Remove all em-dashes (`—`), en-dashes (`–`), spaced
   hyphens used as dashes (` -- `, ` - ` in prose), and chat/tool residue.
3. **Clarity and voice.** Use simple words, active verbs, and natural rhythm
   while preserving the writer's register and dialect (including British,
   Indian, or second-language English).
4. **Brevity.** Cut every word that does no real work.

## Calibrate intensity

- **Heavy AI draft:** Rewrite boldly. Cut formulaic openings, tidy closers,
  bold-lead bullet lists, and stiff syntax. Delete hollow sentences instead of
  swapping in fancier synonyms.
- **Human-written draft:** Use a light touch. Fix real friction and typos,
  keep honest hedges (`"I think"`, `"probably"`), and leave the writer's voice
  alone.

## 3-Step Edit Workflow

### Step 1: Strip residue and tighten structure
- **Remove chat and tool artefacts:** preambles (`"Certainly!"`, `"Here is..."`),
  outros (`"I hope this helps"`, `"Let me know..."`), knowledge-cutoff
  disclaimers, and raw markers (`turn0search0`, `oaicite`, `[cite: 1]`,
  `utm_source=chatgpt.com`).
- **Cut formulaic scaffolding:** throat-clearing openings (`"In today's
  fast-paced..."`, `"It is important to note that"`), announce-then-answer
  signposting, tidy summary conclusions (`"In conclusion,"`, `"Overall,"`), and
  gratuitous bold-lead bullet lists (`- **Speed:** ...`) when plain prose reads
  better.
- **Check integrity:** flag unsupported claims, vague attributions (`"experts
  say"`), contradictions, or arithmetic errors in a short note rather than
  inventing fixes.

### Step 2: Plain words and human rhythm
- **Zero dashes in prose:** Replace em-dashes (`—`), en-dashes (`–`), and
  spaced hyphens (` -- `, ` - `) with commas, periods, or parentheses. Do not
  replace every dash with a colon. Keep normal hyphenated compounds
  (`read-only`, `well-known`, `how-to`, `second-language`).
- **Use simple everyday words:** Swap Latinate and corporate fog for plain
  words ([plain words](references/plain-words.md)): `use` not `utilize` or
  `leverage`, `help` not `facilitate`, `start` not `commence`, `many` not
  `numerous`, `show` not `showcase` or `underscore`, `is` not `serves as`.
- **Unpack zombie nouns:** Put the real actor in the subject and turn
  `-tion`/`-ment`/`-ity` nouns back into active verbs (`"Adding the cache cut
  latency"` instead of `"The implementation of the cache resulted in a
  reduction of latency"`).
- **Cut structural AI tells by default:**
  - *Negative parallelisms:* rewrite `"It's not just X, it's Y"` or `"Not X,
    but Y"` to state what it actually is directly.
  - *Participial `-ing` significance tails:* cut trailing `", highlighting /
    underscoring / fostering / ensuring / showcasing..."` clauses that add
    importance without evidence.
  - *Rule-of-three padding:* break repetitive abstract triads (`"fast,
    scalable, and transformative"`) into concrete specifics.
  - *Synonym cycling:* use one clear name for one thing; repeat exact technical
    terms when clarity needs them.
- **Vary sentence rhythm naturally:** Mix short, direct sentences with longer
  ones when two ideas belong together. Split bloated 35+ word sentences. Keep
  passive voice only when the actor is unknown or the receiver is the topic.

### Step 3: Lint and polish once
Run the built-in zero-dependency linter on the edited draft (pass `--genre
technical` for technical docs, or `--before <orig> --after <edit>` to see the
delta):

```sh
python3 <skill_dir>/scripts/slop_check.py --genre general <file>
```

- Fix every **hard flag** (dashes, chat residue).
- Review **advisory flags** (negative parallelisms, `-ing` tails, bold-lead
  bullet streaks, Latinate/slop words, high nominalization %, long sentences,
  Flesch-Kincaid grade > 9 for general / > 11 for technical, or flat/choppy
  cadence). Rewrite **only the flagged spans** so untouched clean sentences stay
  intact, then re-lint once.

## Never do these ("anti-slop slop")
- Never smash prose into choppy 4-word fragments or one-line LinkedIn
  paragraphs just to inflate sentence variance.
- Never add fake typos, forced slang, contractions, or bro-y filler
  (`"Honestly, here's the thing..."`) to "sound casual." Plain is not folksy.
- Never swap one buzzword for another buzzword or dumb down real technical
  terms. Orwell's Rule 6 applies: break any rule sooner than write something
  awkward.

## Output
Return the cleaned draft directly with no preamble or sign-off. If you flagged
factual gaps, missing evidence, or ambiguous claims, list them in a short
`Flags` section at the bottom.
