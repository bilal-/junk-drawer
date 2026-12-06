#!/usr/bin/env python3
"""Unit tests for skills/unslop/scripts/slop_check.py."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LINTER = ROOT / "skills" / "unslop" / "scripts" / "slop_check.py"


def run_linter(text: str, *extra_args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, str(LINTER), "-", *extra_args],
        input=text,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )
    return proc.returncode, json.loads(proc.stdout)


class TestSlopCheck(unittest.TestCase):
    def test_catches_ai_slop_tells(self) -> None:
        slop = (
            "Certainly! Here is the revised overview:\n\n"
            "In today's fast-paced landscape, clean code is not just a nice idea — it's a pivotal asset. "
            "Our team utilizes a comprehensive methodology to facilitate velocity, underscoring our commitment.\n\n"
            "- **Speed:** Fast execution across all services.\n"
            "- **Clarity:** Readable modules for every team.\n"
            "- **Reliability:** Strong tests on every branch.\n\n"
            "I hope this helps!\n"
        )
        rc, report = run_linter(slop)
        self.assertEqual(rc, 2)
        self.assertFalse(report["hard_clean"])
        hard = " ".join(report["hard_flags"])
        adv = " ".join(report["advisory_flags"])
        self.assertIn("em_or_en_dashes", hard)
        self.assertIn("chat_or_tool_residue", hard)
        self.assertIn("negative_parallelism", adv)
        self.assertIn("participial_ing_tails", adv)
        self.assertIn("bold_lead_bullet_streaks", adv)
        self.assertIn("filler_openers", adv)
        self.assertIn("latinate_or_slop_words", adv)

    def test_clean_plain_prose_and_code_blocks_pass(self) -> None:
        clean = (
            "Codebases get messy fast when teams ship quickly. "
            "Our read-only scanner checks your repo and suggests small, safe refactors. "
            "Run `tool --flag` or check `a - b` in the snippet below.\n\n"
            "```bash\n"
            "# em-dash — inside code block must be ignored\n"
            "my-cli --dry-run\n"
            "```\n\n"
            "It never edits your files. "
            "When a check fails, it prints the exact line and stops so you can fix the root cause without guessing. "
            "Most runs take less than two seconds.\n"
        )
        rc, report = run_linter(clean, "--genre", "technical")
        self.assertEqual(rc, 0, json.dumps(report, indent=2))
        self.assertTrue(report["hard_clean"])
        self.assertTrue(report["clean"], json.dumps(report, indent=2))

    def test_flags_choppy_staccato_humanizer_slop(self) -> None:
        choppy = (
            "Code rots fast. Teams move quickly. Debt piles up. "
            "Fixes wait too long. Bugs ship often. Users get mad. "
            "Clean it early. Keep it plain.\n"
        )
        rc, report = run_linter(choppy)
        self.assertEqual(rc, 0)  # hard_clean is true; advisory catches staccato
        adv = " ".join(report["advisory_flags"])
        self.assertIn("choppy_staccato_cadence", adv)

    def test_before_after_comparison_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            b = Path(td) / "before.md"
            a = Path(td) / "after.md"
            b.write_text("This utilizes a pivotal method — highlighting our robust approach.\n")
            a.write_text("This uses a clear method that works well.\n")
            proc = subprocess.run(
                [sys.executable, str(LINTER), "--before", str(b), "--after", str(a)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            out = json.loads(proc.stdout)
            self.assertTrue(out["after_hard_clean"])
            self.assertGreater(len(out["before_flags"]), len(out["after_flags"]))


if __name__ == "__main__":
    unittest.main()
