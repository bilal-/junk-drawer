#!/usr/bin/env python3
"""Unit tests for skills/docsmith/scripts/doc_check.py."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "skills" / "docsmith" / "scripts" / "doc_check.py"


def run_check(*args: str, env=None) -> tuple[int, str, str]:
    proc = subprocess.run(
        [sys.executable, str(CHECK), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=env,
        check=False,
    )
    return proc.returncode, proc.stdout, proc.stderr


class TestDocCheck(unittest.TestCase):
    def test_contrast_truncation_rgba_and_alpha_bg_rejection(self) -> None:
        # #767676 on #ffffff is ~4.54 -> passes AA normal
        rc, out, _ = run_check("contrast", "#767676", "#ffffff")
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertTrue(d["pass_normal_text_aa"])
        self.assertGreaterEqual(d["ratio"], 4.5)

        # #777777 on #ffffff is ~4.478 -> fails 4.5:1 (must not round up)
        rc, out, _ = run_check("contrast", "777", "#fff")
        self.assertEqual(rc, 0)
        d = json.loads(out)
        self.assertFalse(d["pass_normal_text_aa"])
        self.assertTrue(d["pass_large_text_aa"])
        self.assertLess(d["ratio"], 4.5)

        # Semi-transparent foreground composited over opaque bg
        rc, out, _ = run_check("contrast", "rgba(0,0,0,0.5)", "#ffffff")
        self.assertEqual(rc, 0)
        self.assertLess(json.loads(out)["ratio"], 4.5)

        # Alpha on background rejected
        rc, _out, err = run_check("contrast", "#000000", "#ffffff80")
        self.assertEqual(rc, 1)
        self.assertIn("opaque", err)

    def test_audit_xlsx_errors_uncached_volatile_and_hidden(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "model.xlsx"
            with zipfile.ZipFile(p, "w") as zf:
                zf.writestr("xl/workbook.xml", (
                    '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<sheets>'
                    '<sheet name="Sheet1" sheetId="1" r:id="rId1"/>'
                    '<sheet name="Secret" sheetId="2" state="veryHidden" r:id="rId2"/>'
                    '</sheets></workbook>'
                ))
                zf.writestr("xl/_rels/workbook.xml.rels", (
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Target="worksheets/sheet1.xml"/>'
                    '<Relationship Id="rId2" Target="worksheets/sheet2.xml"/>'
                    '</Relationships>'
                ))
                zf.writestr("xl/worksheets/sheet1.xml", (
                    '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                    '<sheetData>'
                    '<row r="1">'
                    '<c r="A1" t="e"><f>1/0</f><v>#DIV/0!</v></c>'
                    '<c r="B1"><f>_xlfn.OFFSET(A1,0,0)</f></c>'
                    '</row></sheetData></worksheet>'
                ))
                zf.writestr("xl/worksheets/sheet2.xml", '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>')

            rc, out, err = run_check("audit", str(p))
            self.assertEqual(rc, 0, err)
            res = json.loads(out)
            checks = {f["check"]: f["kind"] for f in res["findings"]}
            self.assertEqual(checks.get("formula_errors"), "flag")
            self.assertEqual(checks.get("uncached_formulas"), "unknown")
            self.assertEqual(checks.get("volatile_functions"), "info")
            self.assertEqual(checks.get("hidden_sheet"), "flag")
            self.assertEqual(checks.get("default_sheet_name"), "fix-candidate")

    def test_audit_pptx_decorative_alt_tiny_font_and_3d_chart(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deck.pptx"
            with zipfile.ZipFile(p, "w") as zf:
                zf.writestr("ppt/presentation.xml", (
                    '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
                    '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>'
                ))
                zf.writestr("ppt/_rels/presentation.xml.rels", (
                    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                    '<Relationship Id="rId1" Target="slides/slide1.xml"/>'
                    '</Relationships>'
                ))
                zf.writestr("ppt/slides/slide1.xml", (
                    '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
                    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                    'xmlns:adec="http://schemas.microsoft.com/office/drawing/2017/decorative">'
                    '<p:cSld><p:spTree>'
                    '<p:sp><p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
                    '<p:txBody><a:p><a:r><a:rPr sz="1000"/><a:t>Revenue grew 20%</a:t></a:r></a:p></p:txBody></p:sp>'
                    # Decorative image should NOT trigger missing_alt_text
                    '<p:pic><p:nvPicPr><p:cNvPr id="2" name="bg"><a:extLst><a:ext uri="{C183D7F6-B498-43B3-948B-1728B52AA6E4}">'
                    '<adec:decorative val="1"/></a:ext></a:extLst></p:cNvPr></p:nvPicPr></p:pic>'
                    # Non-decorative image without descr SHOULD trigger missing_alt_text
                    '<p:pic><p:nvPicPr><p:cNvPr id="3" name="chart"/></p:nvPicPr></p:pic>'
                    '</p:spTree></p:cSld></p:sld>'
                ))
                zf.writestr("ppt/charts/chart1.xml", (
                    '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
                    '<c:chart><c:plotArea><c:bar3DChart/></c:plotArea></c:chart></c:chartSpace>'
                ))

            rc, out, err = run_check("audit", str(p))
            self.assertEqual(rc, 0, err)
            res = json.loads(out)
            checks = {f["check"]: f for f in res["findings"]}
            self.assertIn("tiny_font_size", checks)
            self.assertIn("3d_chart", checks)
            self.assertIn("missing_alt_text", checks)
            self.assertIn("1 picture", checks["missing_alt_text"]["detail"])  # decorative skipped!

    def test_audit_docx_outline_lvl_comments_and_table_header(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "report.docx"
            with zipfile.ZipFile(p, "w") as zf:
                zf.writestr("word/styles.xml", (
                    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:style w:type="paragraph" w:styleId="H1"><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>'
                    '<w:style w:type="paragraph" w:styleId="H3"><w:pPr><w:outlineLvl w:val="2"/></w:pPr></w:style>'
                    '</w:styles>'
                ))
                zf.writestr("word/document.xml", (
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    '<w:body>'
                    '<w:p><w:pPr><w:pStyle w:val="H1"/></w:pPr><w:r><w:t>Top</w:t></w:r></w:p>'
                    '<w:p><w:pPr><w:pStyle w:val="H3"/></w:pPr><w:r><w:t>Skipped</w:t></w:r></w:p>'
                    '<w:tbl><w:tr><w:tc><w:p/></w:tc></w:tr><w:tr><w:tc><w:p/></w:tc></w:tr></w:tbl>'
                    '<w:ins w:id="1"><w:r><w:t>added</w:t></w:r></w:ins>'
                    '</w:body></w:document>'
                ))
                zf.writestr("word/comments.xml", (
                    '<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
                    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml">'
                    '<w:comment w:id="0"><w:p w14:paraId="AAAA"><w:r><w:t>open</w:t></w:r></w:p></w:comment>'
                    '<w:comment w:id="1"><w:p w14:paraId="BBBB"><w:r><w:t>done</w:t></w:r></w:p></w:comment>'
                    '</w:comments>'
                ))
                zf.writestr("word/commentsExtended.xml", (
                    '<w15:commentsEx xmlns:w15="http://schemas.microsoft.com/office/word/2012/wordml">'
                    '<w15:commentEx w15:paraId="AAAA" w15:done="0"/>'
                    '<w15:commentEx w15:paraId="BBBB" w15:done="1"/>'
                    '</w15:commentsEx>'
                ))

            rc, out, err = run_check("audit", str(p))
            self.assertEqual(rc, 0, err)
            res = json.loads(out)
            checks = {f["check"]: f["detail"] for f in res["findings"]}
            self.assertIn("skipped_heading_level", checks)
            self.assertIn("table_missing_header_row", checks)
            self.assertIn("tracked_changes", checks)
            self.assertIn("1 unresolved", checks.get("unresolved_comments", ""))

    def test_audit_markdown_links_anchors_and_mermaid(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "README.md"
            md.write_text(
                "---\ntitle: demo\n---\n# Demo\n\n### Skipped\n\n"
                "See [ok](#skipped), [bad](#missing-anchor), [dead](nope.md).\n\n"
                "![](pic.png)\n\n"
                "```mermaid\nflowchart LR\n  A --> B\n```\n"
            )
            rc, out, err = run_check("audit", str(md))
            self.assertEqual(rc, 0, err)
            checks = {f["check"] for f in json.loads(out)["findings"]}
            self.assertIn("skipped_heading_level", checks)
            self.assertIn("broken_anchor", checks)
            self.assertIn("broken_relative_link", checks)
            self.assertIn("missing_alt_text", checks)
            self.assertIn("mermaid_missing_a11y", checks)

    def test_render_markdown_returns_exit_3(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            md = Path(td) / "README.md"
            md.write_text("# Hi\n")
            rc, out, _ = run_check("render", str(md), "--outdir", td)
            self.assertEqual(rc, 3)
            self.assertFalse(json.loads(out)["rendered"])


if __name__ == "__main__":
    unittest.main()
