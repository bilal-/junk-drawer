# Before & After Rewrite Examples

Use these to calibrate tone, simplicity, and restraint. Notice how the rewrites **cut** hollow structure rather than swapping in synonyms, keep normal hyphenated compounds (`read-only`, `two-week`), use zero em-dashes, and match the writer's register.

---

## 1. Technical Documentation (Heavy AI Draft → Crisp & Plain)

**Before (AI slop — dashes, `-ing` tail, negative parallelism, Latinate bloat):**
> In today's fast-paced development landscape, maintaining a clean codebase is not just a best practice — it's a pivotal requirement for long-term velocity. Our tool utilizes an automated analysis methodology to facilitate continuous refactoring, underscoring the importance of architectural clarity while fostering sustainable engineering habits. It is important to note that the scanner operates in read-only mode, ensuring zero unintended modifications.

**After (Plain, direct, zero dashes, concrete verbs):**
> Codebases get messy fast when teams ship quickly. Our tool scans your repo and suggests small refactors to keep the architecture clean. The scanner runs in read-only mode, so it never edits your files.

---

## 2. Executive Email / Memo (Corporate Fog → Clear Action)

**Before (Zombie nouns, bold-lead bullet spam, filler closer):**
> Certainly! Here is a revised update for leadership:
>
> We have completed an investigation into the checkout latency spike, highlighting several critical bottlenecks:
> - **Database Contention:** Multiple queries are competing for locks during peak traffic.
> - **Cache Utilization:** The current caching layer is not leveraged effectively for repeat sessions.
> - **Payload Size:** Large JSON responses are impacting mobile render times.
>
> In conclusion, addressing these comprehensive findings will seamlessly elevate user satisfaction. I hope this helps!

**After (Chat residue stripped, active verbs, no bold-lead template):**
> We found three causes behind the checkout slowdown: database lock contention during peak traffic, low cache hit rates for repeat sessions, and oversized JSON payloads slowing mobile renders. Fixing the cache key bug ships Tuesday; the query and payload fixes follow next week.

---

## 3. Essay / Blog Paragraph (Uniform Cadence & Tricolons → Natural Rhythm)

**Before (Flat 20-word sentences, tricolon padding, negative parallelism):**
> Good writing is not about sounding impressive, it's about making your reader's job effortless. Clear prose is concise, direct, and persuasive across every medium. Strong editors remove unnecessary words and simplify complex sentences with consistent discipline. Readers appreciate straightforward explanations that respect their valuable time and attention.

**After (Varied sentence length, zero filler, no choppy staccato):**
> Good writing makes the reader's job easy. Cut the extra words, pick the plain verb, and say what you mean. Readers notice right away when you respect their time, and they keep reading.

---

## 4. Human-Written Draft (British English → Light Touch, Voice Preserved)

**Before (Real human voice — keep dialect & honest hedge):**
> I think we've over-engineered the billing retry queue. It's a bit fiddly to debug when webhooks arrive out of order, and honestly I'd rather we bin the custom scheduler and use Postgres `SKIP LOCKED` before we launch in London next fortnight.

**After (Unchanged — zero AI slop, real voice, do not sanitize):**
> I think we've over-engineered the billing retry queue. It's a bit fiddly to debug when webhooks arrive out of order, and honestly I'd rather we bin the custom scheduler and use Postgres `SKIP LOCKED` before we launch in London next fortnight.
