#!/usr/bin/env python3
"""Zero-dependency AI-slop and plain-language linter for unslop.

Strips fenced code blocks and inline code before analyzing prose so code,
CLI flags (--flag), and math (a - b) do not trigger false positives.

Checks:
- Hard tells: em-dashes, en-dashes, spaced hyphens in prose, chat/tool residue
- Syntactic AI tells: negative parallelisms, trailing -ing significance clauses,
  bold-lead bullet streaks (>=3), abstract tricolons, throat-clearing openers
- Plain-language metrics: Latinate/slop lexicon, nominalization density,
  Flesch-Kincaid grade level (FKGL), long sentences (>35 words)
- Rhythm / burstiness (advisory, >=6 prose sentences): mean length (flags <9
  choppy staccato or >22 bloated), standard deviation (<5.5), CV (<0.35)

Python 3.9+ standard library only.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
URL_RE = re.compile(r"https?://\S+")

# Hard punctuation & residue tells
EM_EN_DASH_RE = re.compile(r"[—–]")
SPACED_HYPHEN_RE = re.compile(r"(?<=\S)\s+--?\s+(?=\S)")
CHAT_RESIDUE_RE = re.compile(
    r"(?:turn\d+search\d+|oaicite|\[cite:\s*\d+\]|utm_source=chatgpt\.com"
    r"|^(?:certainly!|sure!|of course!|here is (?:the |a |an )?(?:revised|updated|rewritten|overview)"
    r"|i hope this helps|let me know if you(?:'d| would)? like"
    r"|as an ai(?: language model)?|as of my (?:last|knowledge) (?:update|cutoff)))",
    re.IGNORECASE | re.MULTILINE,
)

# Syntactic AI tells
NEG_PARALLEL_RE = re.compile(
    r"(?:\b(?:it'?s|this is|that'?s|they'?re|is|are|was|were)\s+not\s+(?:just|only|merely|simply)\b"
    r"[^.!?\n]{1,120}(?:[;,—–-]\s*(?:it'?s|this is|that'?s|but(?:\s+also)?)|but\s+rather)\b"
    r"|\bnot\s+[a-z0-9\s,'\"-]{2,40}\s*[—–]\s*(?:it'?s|but|just|rather)\b)",
    re.IGNORECASE,
)

ING_TAIL_RE = re.compile(
    r",\s+(?:highlighting|underscoring|ensuring|fostering|reflecting|showcasing"
    r"|demonstrating|signaling|signalling|emphasizing|emphasising|enabling"
    r"|empowering|paving|marking|cementing|reinforcing|solidifying|illustrating)\b",
    re.IGNORECASE,
)

BOLD_BULLET_RE = re.compile(r"^\s*[-*+]\s+\*\*[^*\n]{2,60}(?::\*\*|\*\*\s*[:—–-])")

TRICOLON_RE = re.compile(
    r"\b([a-z]{4,}(?:ive|al|ic|ous|ful|less|able|ible|ing|ed|tion|ment|ity)),\s+"
    r"([a-z]{4,}(?:ive|al|ic|ous|ful|less|able|ible|ing|ed|tion|ment|ity)),\s+and\s+"
    r"([a-z]{4,}(?:ive|al|ic|ous|ful|less|able|ible|ing|ed|tion|ment|ity))\b",
    re.IGNORECASE,
)

FILLER_OPENER_RE = re.compile(
    r"(?:^|\.\s+)(?:in today'?s (?:fast-paced|ever-evolving|modern|digital)"
    r"|it is (?:important|worth|essential|crucial) to note that"
    r"|in conclusion,|to summarize,|furthermore,|moreover,|additionally,"
    r"|delving into|let'?s (?:dive|delve) into|at its core,)\b",
    re.IGNORECASE | re.MULTILINE,
)

# High-signal AI-slop & Latinate/corporate bloat vocabulary
SLOP_WORDS: Dict[str, str] = {
    "delve": "look into / explore",
    "delves": "looks into",
    "delving": "looking into",
    "tapestry": "(cut or name what you mean)",
    "pivotal": "key / main",
    "underscore": "show / stress",
    "underscores": "shows",
    "underscoring": "showing",
    "showcase": "show",
    "showcases": "shows",
    "showcasing": "showing",
    "foster": "build / encourage",
    "fosters": "builds",
    "fostering": "building",
    "testament": "proof / sign",
    "realm": "area / field",
    "landscape": "field / market / scene",
    "intricate": "complex / detailed",
    "utilize": "use",
    "utilizes": "uses",
    "utilizing": "using",
    "utilization": "use",
    "facilitate": "help / run",
    "facilitates": "helps",
    "facilitating": "helping",
    "leverage": "use",
    "leverages": "uses",
    "leveraging": "using",
    "commence": "start",
    "subsequent": "next / later",
    "subsequently": "later / then",
    "numerous": "many",
    "approximately": "about",
    "methodology": "method",
    "endeavor": "try / effort",
    "ascertain": "find out",
    "elucidate": "explain",
    "paramount": "top / main",
    "seamless": "smooth",
    "seamlessly": "smoothly",
    "robust": "strong / reliable",
    "comprehensive": "full / complete",
    "holistic": "whole / full",
    "synergy": "(cut or name the benefit)",
    "transformative": "(show the real change)",
    "groundbreaking": "(show what is new)",
    "cutting-edge": "new / modern",
}

NOMINALIZATION_RE = re.compile(
    r"\b[A-Za-z]{5,}(?:tion|tions|sion|sions|ment|ments|ance|ances|ence|ences|ity|ities|ization|izations)\b"
)
NOMINALIZATION_ALLOW = {
    "section", "sections", "version", "versions", "function", "functions",
    "option", "options", "question", "questions", "action", "actions",
    "document", "documents", "element", "elements", "comment", "comments",
    "moment", "evidence", "sentence", "sentences", "reference", "references",
    "difference", "experience", "security", "community", "quality", "ability",
}


def strip_code(text: str) -> str:
    text = FENCED_CODE_RE.sub("\n", text)
    text = INLINE_CODE_RE.sub("code", text)
    text = URL_RE.sub("url", text)
    return text


def count_syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return 1
    if len(w) <= 3:
        return 1
    groups = re.findall(r"[aeiouy]+", w)
    count = len(groups)
    if w.endswith("e") and not w.endswith("le") and count > 1:
        count -= 1
    return max(1, count)


def split_sentences(prose: str) -> List[str]:
    # Ignore markdown headings and pure bullet markers when measuring prose cadence
    lines: List[str] = []
    for raw in prose.splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or s.startswith("|") or re.fullmatch(r"[-*_]{3,}", s):
            continue
        s = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", s)
        s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
        s = re.sub(r"\*([^*]+)\*", r"\1", s)
        lines.append(s)
    joined = " ".join(lines)
    raw_sents = re.split(r"(?<=[.!?])\s+", joined)
    return [s.strip() for s in raw_sents if len(re.findall(r"[A-Za-z0-9']+", s)) >= 2]


def find_bold_bullet_streaks(text: str) -> List[Dict[str, int]]:
    streaks: List[Dict[str, int]] = []
    start = 0
    count = 0
    for idx, line in enumerate(text.splitlines(), 1):
        if BOLD_BULLET_RE.match(line):
            if count == 0:
                start = idx
            count += 1
        elif line.strip():
            if count >= 3:
                streaks.append({"start_line": start, "count": count})
            count = 0
    if count >= 3:
        streaks.append({"start_line": start, "count": count})
    return streaks


def lint_text(text: str, genre: str = "general") -> Dict[str, Any]:
    clean = strip_code(text)
    words = re.findall(r"[A-Za-z0-9']+(?:-[A-Za-z0-9']+)*", clean)
    word_count = len(words)

    em_en_hits: List[Dict[str, Any]] = []
    spaced_hyphen_hits: List[Dict[str, Any]] = []
    chat_hits: List[Dict[str, Any]] = []
    neg_parallel_hits: List[Dict[str, Any]] = []
    ing_tail_hits: List[Dict[str, Any]] = []
    tricolon_hits: List[Dict[str, Any]] = []
    filler_hits: List[Dict[str, Any]] = []

    for idx, raw_line in enumerate(clean.splitlines(), 1):
        # Skip horizontal rules or table borders
        if re.fullmatch(r"\s*[-*_=|:\s]+\s*", raw_line):
            continue
        if EM_EN_DASH_RE.search(raw_line):
            em_en_hits.append({"line": idx, "text": raw_line.strip()[:120]})
        if SPACED_HYPHEN_RE.search(raw_line):
            spaced_hyphen_hits.append({"line": idx, "text": raw_line.strip()[:120]})
        if CHAT_RESIDUE_RE.search(raw_line):
            chat_hits.append({"line": idx, "text": raw_line.strip()[:120]})
        if NEG_PARALLEL_RE.search(raw_line):
            neg_parallel_hits.append({"line": idx, "text": raw_line.strip()[:120]})
        if ING_TAIL_RE.search(raw_line):
            ing_tail_hits.append({"line": idx, "text": raw_line.strip()[:120]})
        if TRICOLON_RE.search(raw_line):
            tricolon_hits.append({"line": idx, "text": raw_line.strip()[:120]})
        if FILLER_OPENER_RE.search(raw_line):
            filler_hits.append({"line": idx, "text": raw_line.strip()[:120]})

    bold_streaks = find_bold_bullet_streaks(clean)

    # Lexicon & nominalizations
    slop_found: Dict[str, Dict[str, Any]] = {}
    for w in words:
        lw = w.lower()
        if lw in SLOP_WORDS:
            if lw not in slop_found:
                slop_found[lw] = {"count": 0, "try": SLOP_WORDS[lw]}
            slop_found[lw]["count"] += 1

    nom_words = [
        w.lower() for w in NOMINALIZATION_RE.findall(clean)
        if w.lower() not in NOMINALIZATION_ALLOW
    ]
    nom_pct = round((len(nom_words) / word_count) * 100, 1) if word_count else 0.0

    # Sentences, FKGL, and burstiness
    sents = split_sentences(clean)
    sent_lengths = [len(re.findall(r"[A-Za-z0-9']+", s)) for s in sents]
    long_sents = [
        {"words": ln, "text": s[:120]}
        for s, ln in zip(sents, sent_lengths)
        if ln > 35
    ]

    if sent_lengths:
        mean_len = round(sum(sent_lengths) / len(sent_lengths), 1)
        sd_len = round(statistics.pstdev(sent_lengths), 2) if len(sent_lengths) > 1 else 0.0
        cv_len = round(sd_len / mean_len, 2) if mean_len > 0 else 0.0
        total_syllables = sum(count_syllables(w) for w in words)
        fkgl = round(0.39 * (word_count / len(sent_lengths)) + 11.8 * (total_syllables / max(1, word_count)) - 15.59, 1)
    else:
        mean_len, sd_len, cv_len, fkgl = 0.0, 0.0, 0.0, 0.0

    fkgl_target = 11.0 if genre == "technical" else 9.0

    hard_flags: List[str] = []
    advisory_flags: List[str] = []

    if em_en_hits:
        hard_flags.append(f"em_or_en_dashes ({len(em_en_hits)})")
    if spaced_hyphen_hits:
        hard_flags.append(f"spaced_hyphens ({len(spaced_hyphen_hits)})")
    if chat_hits:
        hard_flags.append(f"chat_or_tool_residue ({len(chat_hits)})")

    if neg_parallel_hits:
        advisory_flags.append(f"negative_parallelism ({len(neg_parallel_hits)})")
    if ing_tail_hits:
        advisory_flags.append(f"participial_ing_tails ({len(ing_tail_hits)})")
    if bold_streaks:
        advisory_flags.append(f"bold_lead_bullet_streaks ({len(bold_streaks)})")
    if len(tricolon_hits) >= 2:
        advisory_flags.append(f"tricolon_padding ({len(tricolon_hits)})")
    if filler_hits:
        advisory_flags.append(f"filler_openers ({len(filler_hits)})")
    if slop_found:
        advisory_flags.append(f"latinate_or_slop_words ({sum(v['count'] for v in slop_found.values())})")
    if word_count >= 60 and nom_pct > 5.0:
        advisory_flags.append(f"high_nominalization_density ({nom_pct}%)")
    if word_count >= 60 and fkgl > fkgl_target:
        advisory_flags.append(f"high_reading_grade (FKGL {fkgl} > {fkgl_target})")
    if long_sents:
        advisory_flags.append(f"long_sentences_over_35w ({len(long_sents)})")
    if len(sent_lengths) >= 6:
        if mean_len < 9.0:
            advisory_flags.append(f"choppy_staccato_cadence (mean {mean_len}w < 9)")
        elif mean_len > 22.0:
            advisory_flags.append(f"bloated_sentence_length (mean {mean_len}w > 22)")
        if sd_len < 5.5 and cv_len < 0.35:
            advisory_flags.append(f"low_burstiness (SD {sd_len}, CV {cv_len})")

    return {
        "clean": len(hard_flags) == 0 and len(advisory_flags) == 0,
        "hard_clean": len(hard_flags) == 0,
        "hard_flags": hard_flags,
        "advisory_flags": advisory_flags,
        "metrics": {
            "words": word_count,
            "sentences": len(sent_lengths),
            "mean_sentence_words": mean_len,
            "sentence_length_sd": sd_len,
            "sentence_length_cv": cv_len,
            "flesch_kincaid_grade": fkgl,
            "fkgl_target": fkgl_target,
            "nominalization_pct": nom_pct,
        },
        "details": {
            "em_or_en_dashes": em_en_hits[:15],
            "spaced_hyphens": spaced_hyphen_hits[:15],
            "chat_residue": chat_hits[:10],
            "negative_parallelisms": neg_parallel_hits[:10],
            "ing_tails": ing_tail_hits[:10],
            "bold_bullet_streaks": bold_streaks[:10],
            "tricolons": tricolon_hits[:10],
            "filler_openers": filler_hits[:10],
            "slop_words": slop_found,
            "long_sentences": long_sents[:10],
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Deterministic AI-slop and plain-language linter.")
    parser.add_argument("path", nargs="?", default="-", help="File to lint, or '-' for stdin")
    parser.add_argument("--genre", choices=["general", "technical"], default="general",
                        help="Readability target: general (FKGL <= 9) or technical (FKGL <= 11)")
    parser.add_argument("--before", help="Compare a before-file against --after")
    parser.add_argument("--after", help="Compare an after-file against --before")
    args = parser.parse_args(argv)

    if args.before or args.after:
        if not (args.before and args.after):
            print("slop_check.py: pass both --before and --after", file=sys.stderr)
            return 1
        b = lint_text(Path(args.before).read_text(encoding="utf-8", errors="replace"), genre=args.genre)
        a = lint_text(Path(args.after).read_text(encoding="utf-8", errors="replace"), genre=args.genre)
        out = {
            "before_metrics": b["metrics"],
            "after_metrics": a["metrics"],
            "before_flags": b["hard_flags"] + b["advisory_flags"],
            "after_flags": a["hard_flags"] + a["advisory_flags"],
            "after_hard_clean": a["hard_clean"],
            "after_clean": a["clean"],
        }
        print(json.dumps(out, indent=2))
        return 0 if a["hard_clean"] else 2

    if args.path == "-":
        text = sys.stdin.read()
    else:
        p = Path(args.path)
        if not p.is_file():
            print(f"slop_check.py: file not found: {p}", file=sys.stderr)
            return 1
        text = p.read_text(encoding="utf-8", errors="replace")

    report = lint_text(text, genre=args.genre)
    print(json.dumps(report, indent=2))
    return 0 if report["hard_clean"] else 2


if __name__ == "__main__":
    sys.exit(main())
