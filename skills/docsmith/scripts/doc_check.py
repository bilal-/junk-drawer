#!/usr/bin/env python3
"""Zero-dependency document auditor, WCAG 2.2 contrast calculator, and renderer for docsmith.

Subcommands:
  audit <file>     Read-only structural/a11y/formula audit for .xlsx/.xlsm/.xltx,
                   .pptx/.potx, .docx/.dotx, .md, and .pdf. Emits JSON findings
                   with status in {fix-candidate, flag, info, unknown}.
  contrast fg bg   Exact WCAG 2.2 sRGB relative-luminance contrast ratio.
                   Accepts #RGB, RGB, #RRGGBB, #RRGGBBAA, rgba(r,g,b,a) for fg;
                   opaque color for bg. Truncates to 2 decimals (never rounds up:
                   4.499 -> 4.49 fails 4.5:1).
  render <file>    Converts .pptx/.docx/.xlsx to PDF via isolated headless
                   LibreOffice and rasterizes pages to PNG via pdftoppm.
                   Exit code 3 if required renderer tool is missing.

Python 3.9+ standard library only.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

MAX_ZIP_MEMBER_BYTES = 25 * 1024 * 1024  # 25 MB zip-bomb cap per XML part

VOLATILE_FUNCS = {"NOW", "TODAY", "RAND", "RANDBETWEEN", "OFFSET", "INDIRECT", "CELL", "INFO"}
VOLATILE_RE = re.compile(r"\b(?:_xlfn\.)?(" + "|".join(sorted(VOLATILE_FUNCS)) + r")\s*\(", re.IGNORECASE)

FENCED_CODE_RE = re.compile(r"```.*?```|~~~.*?~~~", re.DOTALL)
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
MD_LINK_RE = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)")
HTML_ANCHOR_RE = re.compile(r"""\b(?:id|name)\s*=\s*["']([^"']+)["']""", re.IGNORECASE)


def finding(kind: str, check: str, detail: str, location: str = "") -> Dict[str, str]:
    item = {"kind": kind, "check": check, "detail": detail}
    if location:
        item["location"] = location
    return item


def safe_read_zip_bytes(zf: zipfile.ZipFile, member: str) -> Optional[bytes]:
    try:
        info = zf.getinfo(member)
    except KeyError:
        return None
    if info.file_size > MAX_ZIP_MEMBER_BYTES:
        raise ValueError(f"zip member exceeds {MAX_ZIP_MEMBER_BYTES} byte safety cap: {member}")
    return zf.read(member)


def safe_read_xml(zf: zipfile.ZipFile, member: str) -> Optional[ET.Element]:
    raw = safe_read_zip_bytes(zf, member)
    if raw is None:
        return None
    return ET.fromstring(raw)


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def parse_rels(zf: zipfile.ZipFile, rels_path: str) -> Dict[str, str]:
    root = safe_read_xml(zf, rels_path)
    if root is None:
        return {}
    mapping: Dict[str, str] = {}
    for el in root:
        if local_name(el.tag) == "Relationship":
            rid = el.attrib.get("Id")
            target = el.attrib.get("Target")
            if rid and target:
                mapping[rid] = target
    return mapping


def resolve_ooxml_target(base_dir: str, target: str) -> str:
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def has_decorative_flag(el: ET.Element) -> bool:
    for node in el.iter():
        if local_name(node.tag) == "decorative":
            val = node.attrib.get("val", "").lower()
            if val in ("1", "true"):
                return True
    return False


# ---------------------------------------------------------------------------
# .xlsx / .xlsm / .xltx audit
# ---------------------------------------------------------------------------

def audit_xlsx(path: Path) -> Dict[str, Any]:
    findings: List[Dict[str, str]] = []
    sheets_meta: List[Dict[str, Any]] = []

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        wb = safe_read_xml(zf, "xl/workbook.xml")
        if wb is None:
            return {"format": "xlsx", "findings": [finding("flag", "corrupt_workbook", "Missing xl/workbook.xml")]}

        rels = parse_rels(zf, "xl/_rels/workbook.xml.rels")
        ext_links = [n for n in names if n.startswith("xl/externalLinks/") and n.endswith(".xml")]
        if ext_links:
            findings.append(finding("flag", "external_links", f"{len(ext_links)} external workbook link part(s) found"))

        # Check hidden ;;; number format in styles.xml
        styles_xml = safe_read_xml(zf, "xl/styles.xml")
        if styles_xml is not None:
            for nf in styles_xml.iter():
                if local_name(nf.tag) == "numFmt" and ";;;" in nf.attrib.get("formatCode", ""):
                    findings.append(finding("flag", "hidden_number_format", "Custom ';;;' number format hides cell display", "xl/styles.xml"))
                    break

        sheet_els = [el for el in wb.iter() if local_name(el.tag) == "sheet"]
        for sh in sheet_els:
            name = sh.attrib.get("name", "")
            state = sh.attrib.get("state", "visible")
            rid = ""
            for k, v in sh.attrib.items():
                if "relationships" in k and local_name(k) == "id":
                    rid = v
                    break
            target = rels.get(rid, "")
            xml_path = resolve_ooxml_target("xl", target) if target else ""
            if state in ("hidden", "veryHidden"):
                findings.append(finding("flag", "hidden_sheet", f"Sheet '{name}' has state={state}", name))
            if re.fullmatch(r"Sheet\d+", name):
                findings.append(finding("fix-candidate", "default_sheet_name", f"Default sheet name '{name}'", name))

            sheet_info: Dict[str, Any] = {
                "name": name, "state": state, "formula_cells": 0,
                "uncached_formulas": 0, "error_cells": 0, "merged_ranges": 0,
            }
            if not xml_path or xml_path not in names:
                findings.append(finding("unknown", "missing_sheet_part", f"Could not resolve worksheet XML for '{name}'", name))
                sheets_meta.append(sheet_info)
                continue

            sroot = safe_read_xml(zf, xml_path)
            if sroot is None:
                sheets_meta.append(sheet_info)
                continue

            has_freeze = False
            hidden_rows = 0
            hidden_cols = 0
            volatile_hits: List[str] = []
            error_refs: List[str] = []

            for el in sroot.iter():
                tag = local_name(el.tag)
                if tag == "pane" and el.attrib.get("state") in ("frozen", "frozenSplit"):
                    has_freeze = True
                elif tag == "row" and el.attrib.get("hidden") in ("1", "true"):
                    hidden_rows += 1
                elif tag == "col" and el.attrib.get("hidden") in ("1", "true"):
                    hidden_cols += 1
                elif tag == "mergeCell":
                    sheet_info["merged_ranges"] += 1
                elif tag == "c":
                    ref = el.attrib.get("r", "")
                    ctype = el.attrib.get("t", "")
                    f_el = None
                    v_el = None
                    for child in el:
                        ct = local_name(child.tag)
                        if ct == "f":
                            f_el = child
                        elif ct == "v":
                            v_el = child
                    if f_el is not None:
                        sheet_info["formula_cells"] += 1
                        ftext = f_el.text or ""
                        if ftext and VOLATILE_RE.search(ftext) and len(volatile_hits) < 5:
                            volatile_hits.append(f"{ref}: {ftext[:60]}")
                        if v_el is None or (v_el.text is None or v_el.text == ""):
                            sheet_info["uncached_formulas"] += 1
                    if ctype == "e":
                        sheet_info["error_cells"] += 1
                        err_val = v_el.text if (v_el is not None and v_el.text) else "error"
                        if len(error_refs) < 10:
                            error_refs.append(f"{ref}={err_val}")

            if error_refs:
                findings.append(finding("flag", "formula_errors", f"Cached formula errors: {', '.join(error_refs)}", name))
            if sheet_info["uncached_formulas"] > 0:
                findings.append(finding(
                    "unknown", "uncached_formulas",
                    f"{sheet_info['uncached_formulas']} formula cell(s) have no cached <v> value; recalculate in Excel/LibreOffice to verify",
                    name,
                ))
            if volatile_hits:
                findings.append(finding("info", "volatile_functions", f"Volatile/opaque formulas: {'; '.join(volatile_hits)}", name))
            if sheet_info["merged_ranges"] > 0:
                findings.append(finding("info", "merged_cells", f"{sheet_info['merged_ranges']} merged cell range(s); verify none sit inside data rows", name))
            if hidden_rows or hidden_cols:
                findings.append(finding("flag", "hidden_rows_or_cols", f"{hidden_rows} hidden row(s), {hidden_cols} hidden col(s)", name))
            if not has_freeze and sheet_info["formula_cells"] > 0:
                findings.append(finding("fix-candidate", "no_freeze_panes", "No frozen header pane", name))

            sheets_meta.append(sheet_info)

    return {"format": "xlsx", "sheets": sheets_meta, "findings": findings}


# ---------------------------------------------------------------------------
# .pptx / .potx audit
# ---------------------------------------------------------------------------

def audit_pptx(path: Path) -> Dict[str, Any]:
    findings: List[Dict[str, str]] = []
    slides_meta: List[Dict[str, Any]] = []
    all_fonts: Set[str] = set()
    seen_titles: Dict[str, int] = {}

    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        pres = safe_read_xml(zf, "ppt/presentation.xml")
        if pres is None:
            return {"format": "pptx", "findings": [finding("flag", "corrupt_deck", "Missing ppt/presentation.xml")]}

        rels = parse_rels(zf, "ppt/_rels/presentation.xml.rels")
        slide_entries: List[str] = []
        for el in pres.iter():
            if local_name(el.tag) == "sldId":
                for k, v in el.attrib.items():
                    if "relationships" in k and local_name(k) == "id":
                        target = rels.get(v, "")
                        if target:
                            slide_entries.append(resolve_ooxml_target("ppt", target))
                        break

        for idx, spath in enumerate(slide_entries, 1):
            loc = f"slide {idx}"
            sroot = safe_read_xml(zf, spath) if spath in names else None
            if sroot is None:
                findings.append(finding("unknown", "missing_slide", f"Could not read {spath}", loc))
                continue

            if sroot.attrib.get("show") == "0":
                findings.append(finding("info", "hidden_slide", "Slide is hidden (show='0')", loc))

            title_text = ""
            words = 0
            explicit_sizes: List[float] = []
            inherited_size_runs = 0
            missing_alt = 0

            for el in sroot.iter():
                tag = local_name(el.tag)
                if tag == "sp":
                    is_title = False
                    for child in el.iter():
                        if local_name(child.tag) == "ph" and child.attrib.get("type") in ("title", "ctrTitle"):
                            is_title = True
                            break
                    if is_title:
                        texts = [t.text for t in el.iter() if local_name(t.tag) == "t" and t.text]
                        title_text = " ".join(texts).strip()
                elif tag in ("pic", "graphicFrame"):
                    cnv = None
                    for child in el.iter():
                        if local_name(child.tag) == "cNvPr":
                            cnv = child
                            break
                    if cnv is not None:
                        descr = (cnv.attrib.get("descr") or "").strip()
                        if not descr and not has_decorative_flag(cnv):
                            missing_alt += 1
                elif tag == "r":
                    rpr = None
                    t_text = ""
                    for child in el:
                        ct = local_name(child.tag)
                        if ct == "rPr":
                            rpr = child
                        elif ct == "t" and child.text:
                            t_text += child.text
                    if t_text.strip():
                        words += len(t_text.split())
                        if rpr is not None and "sz" in rpr.attrib and rpr.attrib["sz"].isdigit():
                            explicit_sizes.append(int(rpr.attrib["sz"]) / 100.0)
                        else:
                            inherited_size_runs += 1
                        if rpr is not None:
                            for fnode in rpr:
                                if local_name(fnode.tag) in ("latin", "ea", "cs"):
                                    tf = fnode.attrib.get("typeface", "")
                                    if tf and not tf.startswith("+"):
                                        all_fonts.add(tf)

            if not title_text:
                findings.append(finding("fix-candidate", "missing_slide_title", "Slide has no title placeholder text", loc))
            else:
                low = title_text.lower()
                if low in seen_titles:
                    findings.append(finding("flag", "duplicate_slide_title", f"Duplicate title '{title_text}' (first on slide {seen_titles[low]})", loc))
                else:
                    seen_titles[low] = idx

            if missing_alt:
                findings.append(finding("fix-candidate", "missing_alt_text", f"{missing_alt} picture/chart/table frame(s) missing alt text", loc))
            tiny = [s for s in explicit_sizes if s < 14.0]
            small = [s for s in explicit_sizes if 14.0 <= s < 18.0]
            if tiny:
                findings.append(finding("flag", "tiny_font_size", f"Explicit text under 14 pt (min {min(tiny):.1f} pt)", loc))
            elif small:
                findings.append(finding("info", "small_font_size", f"Explicit text 14–18 pt (min {min(small):.1f} pt); verify if projected", loc))
            if inherited_size_runs and not explicit_sizes:
                findings.append(finding("unknown", "inherited_font_sizes", f"{inherited_size_runs} text run(s) inherit size from layout/master", loc))
            if words > 75:
                findings.append(finding("info", "dense_slide", f"{words} words on slide (flag if presented deck; ok for slidedoc)", loc))

            slides_meta.append({"slide": idx, "title": title_text, "words": words, "missing_alt": missing_alt})

        # Audit charts in ppt/charts/
        for cname in sorted(n for n in names if n.startswith("ppt/charts/") and n.endswith(".xml")):
            croot = safe_read_xml(zf, cname)
            if croot is None:
                continue
            tags = [local_name(e.tag) for e in croot.iter()]
            if any(t in ("bar3DChart", "pie3DChart", "line3DChart", "area3DChart", "surface3DChart") for t in tags):
                findings.append(finding("fix-candidate", "3d_chart", "3D chart distorts values", cname))
            if tags.count("valAx") > 1:
                findings.append(finding("flag", "dual_value_axis", "Multiple value axes in one chart", cname))
            if "barChart" in tags:
                for el in croot.iter():
                    if local_name(el.tag) == "scaling":
                        for child in el:
                            if local_name(child.tag) == "min":
                                try:
                                    if float(child.attrib.get("val", "0")) > 0:
                                        findings.append(finding("flag", "truncated_bar_axis", f"Bar chart axis starts at {child.attrib.get('val')}", cname))
                                except ValueError:
                                    pass

        if len(all_fonts) > 3:
            findings.append(finding("fix-candidate", "font_sprawl", f"{len(all_fonts)} explicit font families used: {', '.join(sorted(all_fonts)[:6])}"))

    return {"format": "pptx", "slide_count": len(slides_meta), "fonts": sorted(all_fonts), "slides": slides_meta, "findings": findings}


# ---------------------------------------------------------------------------
# .docx / .dotx audit
# ---------------------------------------------------------------------------

def resolve_docx_heading_levels(styles_xml: Optional[ET.Element]) -> Dict[str, int]:
    """Resolve styleId -> 1-based heading level by following basedOn chains in styles.xml."""
    if styles_xml is None:
        return {}
    direct_lvl: Dict[str, int] = {}
    based_on: Dict[str, str] = {}
    for st in styles_xml.iter():
        if local_name(st.tag) != "style":
            continue
        sid = st.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}styleId") or st.attrib.get("styleId")
        if not sid:
            continue
        for child in st:
            ct = local_name(child.tag)
            if ct == "basedOn":
                val = next((v for k, v in child.attrib.items() if local_name(k) == "val"), "")
                if val:
                    based_on[sid] = val
            elif ct == "pPr":
                for sub in child:
                    if local_name(sub.tag) == "outlineLvl":
                        val = next((v for k, v in sub.attrib.items() if local_name(k) == "val"), "")
                        if val.isdigit() and 0 <= int(val) <= 8:
                            direct_lvl[sid] = int(val) + 1
    resolved: Dict[str, int] = {}
    for sid in set(list(direct_lvl) + list(based_on)):
        cur = sid
        seen: Set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            if cur in direct_lvl:
                resolved[sid] = direct_lvl[cur]
                break
            cur = based_on.get(cur, "")
    return resolved


def audit_docx(path: Path) -> Dict[str, Any]:
    findings: List[Dict[str, str]] = []
    with zipfile.ZipFile(path, "r") as zf:
        names = set(zf.namelist())
        doc = safe_read_xml(zf, "word/document.xml")
        if doc is None:
            return {"format": "docx", "findings": [finding("flag", "corrupt_docx", "Missing word/document.xml")]}

        styles_xml = safe_read_xml(zf, "word/styles.xml")
        heading_styles = resolve_docx_heading_levels(styles_xml)

        # Document title & language
        core = safe_read_xml(zf, "docProps/core.xml")
        has_title = False
        if core is not None:
            for el in core.iter():
                if local_name(el.tag) == "title" and el.text and el.text.strip():
                    has_title = True
                    break
        if not has_title:
            findings.append(finding("fix-candidate", "missing_doc_title", "Document core property dc:title is empty", "docProps/core.xml"))

        # Headings, blank spacing runs, tables, tracked changes
        heading_levels: List[int] = []
        consecutive_blanks = 0
        blank_runs = 0
        tracked_changes = 0
        tables_missing_header = 0
        tables_with_merges = 0

        for el in doc.iter():
            tag = local_name(el.tag)
            if tag in ("ins", "del", "moveFrom", "moveTo", "rPrChange"):
                tracked_changes += 1
            elif tag == "tbl":
                rows = [c for c in el if local_name(c.tag) == "tr"]
                if len(rows) >= 2:
                    has_hdr = any(local_name(n.tag) == "tblHeader" for n in rows[0].iter())
                    if not has_hdr:
                        tables_missing_header += 1
                if any(local_name(n.tag) in ("gridSpan", "vMerge") for n in el.iter()):
                    tables_with_merges += 1

        body = next((c for c in doc if local_name(c.tag) == "body"), doc)
        for p in body:
            if local_name(p.tag) != "p":
                consecutive_blanks = 0
                continue
            text = "".join(t.text for t in p.iter() if local_name(t.tag) == "t" and t.text).strip()
            has_drawing = any(local_name(n.tag) in ("drawing", "pict") for n in p.iter())
            if not text and not has_drawing:
                consecutive_blanks += 1
                if consecutive_blanks == 2:
                    blank_runs += 1
            else:
                consecutive_blanks = 0

            lvl: Optional[int] = None
            for child in p:
                if local_name(child.tag) == "pPr":
                    for sub in child:
                        st = local_name(sub.tag)
                        if st == "outlineLvl":
                            val = next((v for k, v in sub.attrib.items() if local_name(k) == "val"), "")
                            if val.isdigit() and 0 <= int(val) <= 8:
                                lvl = int(val) + 1
                        elif st == "pStyle" and lvl is None:
                            val = next((v for k, v in sub.attrib.items() if local_name(k) == "val"), "")
                            if val in heading_styles:
                                lvl = heading_styles[val]
                            else:
                                m = re.fullmatch(r"Heading(\d)", val, re.I)
                                if m:
                                    lvl = int(m.group(1))
            if lvl is not None and text:
                heading_levels.append(lvl)

        for prev, cur in zip(heading_levels, heading_levels[1:]):
            if cur > prev + 1:
                findings.append(finding("fix-candidate", "skipped_heading_level", f"Heading jumps from H{prev} to H{cur}"))

        if blank_runs:
            findings.append(finding("fix-candidate", "blank_spacing_paragraphs", f"{blank_runs} run(s) of consecutive blank paragraphs used for spacing"))
        if tables_missing_header:
            findings.append(finding("fix-candidate", "table_missing_header_row", f"{tables_missing_header} table(s) missing <w:tblHeader/> on first row"))
        if tables_with_merges:
            findings.append(finding("info", "table_merged_cells", f"{tables_with_merges} table(s) contain merged cells (gridSpan/vMerge)"))
        if tracked_changes:
            findings.append(finding("flag", "tracked_changes", f"{tracked_changes} tracked change node(s) present (never override without approval)"))

        # Alt text across body, headers, footers, footnotes
        missing_alt = 0
        for part in [n for n in names if re.fullmatch(r"word/(?:document|header\d+|footer\d+|footnotes)\.xml", n)]:
            proot = safe_read_xml(zf, part)
            if proot is None:
                continue
            for el in proot.iter():
                if local_name(el.tag) == "docPr":
                    descr = (el.attrib.get("descr") or "").strip()
                    if not descr and not has_decorative_flag(el):
                        missing_alt += 1
        if missing_alt:
            findings.append(finding("fix-candidate", "missing_alt_text", f"{missing_alt} embedded image(s)/drawing(s) missing alt text"))

        # Unresolved comments joined on comment's last paragraph w14:paraId
        comments_xml = safe_read_xml(zf, "word/comments.xml")
        if comments_xml is not None:
            done_map: Dict[str, str] = {}
            ext_xml = safe_read_xml(zf, "word/commentsExtended.xml")
            if ext_xml is not None:
                for ex in ext_xml.iter():
                    if local_name(ex.tag) == "commentEx":
                        pid = next((v for k, v in ex.attrib.items() if local_name(k) == "paraId"), "")
                        done = next((v for k, v in ex.attrib.items() if local_name(k) == "done"), "0")
                        if pid:
                            done_map[pid] = done
            unresolved = 0
            for cm in comments_xml.iter():
                if local_name(cm.tag) != "comment":
                    continue
                paras = [c for c in cm if local_name(c.tag) == "p"]
                last_pid = ""
                if paras:
                    last_pid = next((v for k, v in paras[-1].attrib.items() if local_name(k) == "paraId"), "")
                if done_map.get(last_pid, "0") != "1":
                    unresolved += 1
            if unresolved:
                findings.append(finding("flag", "unresolved_comments", f"{unresolved} unresolved comment(s) in word/comments.xml"))

    return {"format": "docx", "headings": heading_levels, "findings": findings}


# ---------------------------------------------------------------------------
# Markdown (.md) audit
# ---------------------------------------------------------------------------

def github_slug(heading: str) -> str:
    s = heading.strip().lower()
    s = re.sub(r"[^\w\s-]", "", s)
    s = re.sub(r"\s+", "-", s)
    return s


def audit_markdown(path: Path) -> Dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="replace")
    findings: List[Dict[str, str]] = []
    lines = raw.splitlines()

    # Strip YAML front matter
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() in ("---", "..."):
                start_idx = i + 1
                break

    in_fence = False
    fence_char = ""
    fence_lang = ""
    mermaid_has_acc = False
    mermaid_start = 0

    headings: List[Tuple[int, str, int]] = []
    slugs: Set[str] = set()
    slug_counts: Dict[str, int] = {}
    html_anchors: Set[str] = set()
    links_to_check: List[Tuple[int, str]] = []
    unlabeled_fences = 0
    missing_alt = 0

    for idx in range(start_idx, len(lines)):
        ln_no = idx + 1
        line = lines[idx]
        m_fence = re.match(r"^\s*(`{3,}|~{3,})\s*(\S*)", line)
        if m_fence:
            if not in_fence:
                in_fence = True
                fence_char = m_fence.group(1)[0]
                fence_lang = m_fence.group(2).lower()
                if not fence_lang:
                    unlabeled_fences += 1
                if fence_lang == "mermaid":
                    mermaid_has_acc = False
                    mermaid_start = ln_no
            elif m_fence.group(1)[0] == fence_char:
                if fence_lang == "mermaid" and not mermaid_has_acc:
                    findings.append(finding("info", "mermaid_missing_a11y", "Mermaid diagram has no accTitle/accDescr", f"L{mermaid_start}"))
                in_fence = False
                fence_lang = ""
            continue

        if in_fence:
            if fence_lang == "mermaid" and re.match(r"^\s*acc(?:Title|Descr)\s*:", line):
                mermaid_has_acc = True
            continue

        for aid in HTML_ANCHOR_RE.findall(line):
            html_anchors.add(aid)

        m_h = re.match(r"^(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if m_h:
            lvl = len(m_h.group(1))
            text = m_h.group(2).strip()
            headings.append((lvl, text, ln_no))
            base = github_slug(text)
            n = slug_counts.get(base, 0)
            slug_counts[base] = n + 1
            slugs.add(base if n == 0 else f"{base}-{n}")

        for alt, _target in MD_IMAGE_RE.findall(line):
            if not alt.strip():
                missing_alt += 1

        for _label, target in MD_LINK_RE.findall(line):
            t = target.strip().split()[0].strip("<>")
            if t and not re.match(r"^(?:https?|mailto|tel|data):", t, re.I):
                links_to_check.append((ln_no, t))

    h1_count = sum(1 for lvl, _, _ in headings if lvl == 1)
    if h1_count == 0:
        findings.append(finding("fix-candidate", "missing_h1", "No H1 heading found"))
    elif h1_count > 1:
        findings.append(finding("flag", "multiple_h1", f"{h1_count} H1 headings found"))

    for (l1, _, _), (l2, _, ln2) in zip(headings, headings[1:]):
        if l2 > l1 + 1:
            findings.append(finding("fix-candidate", "skipped_heading_level", f"Heading jumps from H{l1} to H{l2}", f"L{ln2}"))

    if unlabeled_fences:
        findings.append(finding("fix-candidate", "unlabeled_code_fences", f"{unlabeled_fences} code fence(s) missing a language tag"))
    if missing_alt:
        findings.append(finding("fix-candidate", "missing_alt_text", f"{missing_alt} image(s) missing alt text"))

    all_anchors = slugs | html_anchors
    for ln_no, target in links_to_check:
        if target.startswith("#"):
            frag = urllib.parse.unquote(target[1:])
            if frag and frag not in all_anchors:
                findings.append(finding("flag", "broken_anchor", f"Anchor '#{frag}' does not match any heading or id", f"L{ln_no}"))
        else:
            file_part = urllib.parse.unquote(target.split("#", 1)[0])
            if file_part:
                resolved = (path.parent / file_part).resolve()
                if not resolved.exists():
                    findings.append(finding("flag", "broken_relative_link", f"Target does not exist: {file_part}", f"L{ln_no}"))

    return {"format": "markdown", "headings": len(headings), "findings": findings}


# ---------------------------------------------------------------------------
# PDF (.pdf) audit (review-only; prefers pdfinfo, else reports unknown honestly)
# ---------------------------------------------------------------------------

def audit_pdf(path: Path) -> Dict[str, Any]:
    findings: List[Dict[str, str]] = []
    pdfinfo = shutil.which("pdfinfo")
    if not pdfinfo:
        findings.append(finding(
            "unknown", "pdf_tool_missing",
            "pdfinfo (poppler) not installed; cannot reliably inspect compressed PDF object streams or tag tree",
        ))
        return {"format": "pdf", "tool": None, "findings": findings}

    proc = subprocess.run([pdfinfo, str(path)], capture_output=True, text=True, errors="replace", timeout=15, check=False)
    if proc.returncode != 0:
        findings.append(finding("flag", "pdfinfo_failed", proc.stderr.strip()[:160] or "pdfinfo failed"))
        return {"format": "pdf", "tool": pdfinfo, "findings": findings}

    info: Dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info[k.strip().lower()] = v.strip()

    if info.get("tagged", "").lower() != "yes":
        findings.append(finding("flag", "untagged_pdf", f"PDF Tagged={info.get('tagged', 'unknown')} (fails PDF/UA accessibility)"))
    if not info.get("title"):
        findings.append(finding("flag", "missing_pdf_title", "PDF metadata Title is empty"))
    return {"format": "pdf", "tool": pdfinfo, "pages": info.get("pages"), "tagged": info.get("tagged"), "findings": findings}


# ---------------------------------------------------------------------------
# Exact WCAG 2.2 sRGB contrast calculator (truncates, NEVER rounds up)
# ---------------------------------------------------------------------------

def parse_color(spec: str, allow_alpha: bool = True) -> Tuple[int, int, int, float]:
    s = spec.strip()
    m_rgba = re.fullmatch(r"rgba?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})(?:\s*,\s*([0-9.]+))?\s*\)", s, re.I)
    if m_rgba:
        r, g, b = int(m_rgba.group(1)), int(m_rgba.group(2)), int(m_rgba.group(3))
        a = float(m_rgba.group(4)) if m_rgba.group(4) is not None else 1.0
        if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255 and 0.0 <= a <= 1.0):
            raise ValueError(f"out-of-range color component: {spec}")
        if not allow_alpha and a < 1.0:
            raise ValueError(f"background color must be opaque: {spec}")
        return r, g, b, a

    hx = s.lstrip("#")
    if len(hx) == 3 and re.fullmatch(r"[0-9a-fA-F]{3}", hx):
        r, g, b = (int(c * 2, 16) for c in hx)
        return r, g, b, 1.0
    if len(hx) == 6 and re.fullmatch(r"[0-9a-fA-F]{6}", hx):
        return int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), 1.0
    if len(hx) == 8 and re.fullmatch(r"[0-9a-fA-F]{8}", hx):
        a = int(hx[6:8], 16) / 255.0
        if not allow_alpha and a < 1.0:
            raise ValueError(f"background color must be opaque: {spec}")
        return int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16), a
    raise ValueError(f"unsupported color format: {spec}")


def rel_luminance(r: float, g: float, b: float) -> float:
    def lin(c: float) -> float:
        s = c / 255.0
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def compute_contrast(fg_spec: str, bg_spec: str) -> Dict[str, Any]:
    fr, fg, fb, fa = parse_color(fg_spec, allow_alpha=True)
    br, bg, bb, _ba = parse_color(bg_spec, allow_alpha=False)
    # Composite semi-transparent foreground over opaque background
    cr = fr * fa + br * (1.0 - fa)
    cg = fg * fa + bg * (1.0 - fa)
    cb = fb * fa + bb * (1.0 - fa)
    l1 = rel_luminance(cr, cg, cb)
    l2 = rel_luminance(br, bg, bb)
    raw_ratio = (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)
    # Truncate to 2 decimals — NEVER round up (4.499 -> 4.49 fails 4.5:1)
    truncated = math.floor(raw_ratio * 100.0) / 100.0
    return {
        "foreground": fg_spec,
        "background": bg_spec,
        "ratio": truncated,
        "raw_ratio": raw_ratio,
        "pass_normal_text_aa": raw_ratio >= 4.5,
        "pass_large_text_aa": raw_ratio >= 3.0,
        "pass_graphics_aa": raw_ratio >= 3.0,
    }


# ---------------------------------------------------------------------------
# Visual renderer (LibreOffice + pdftoppm)
# ---------------------------------------------------------------------------

def find_soffice() -> Optional[str]:
    for name in ("soffice", "libreoffice"):
        found = shutil.which(name)
        if found:
            return found
    mac_path = Path("/Applications/LibreOffice.app/Contents/MacOS/soffice")
    if mac_path.is_file() and os.access(mac_path, os.X_OK):
        return str(mac_path)
    return None


def cmd_render(args: argparse.Namespace) -> int:
    src = Path(args.file).resolve()
    if not src.is_file():
        print(f"doc_check.py: file not found: {src}", file=sys.stderr)
        return 1
    ext = src.suffix.lower()
    if ext in (".md", ".markdown", ".txt"):
        print(json.dumps({"rendered": False, "reason": "LibreOffice cannot meaningfully render Markdown; preview in a Markdown viewer"}))
        return 3

    outdir = Path(args.outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    pdf_path: Optional[Path] = None

    if ext == ".pdf":
        pdf_path = src
    else:
        soffice = find_soffice()
        if not soffice:
            print(json.dumps({"rendered": False, "tool_missing": "soffice", "reason": "LibreOffice (soffice) not found"}))
            return 3
        with tempfile.TemporaryDirectory(prefix="docsmith-lo.") as prof_dir:
            prof_uri = "file://" + urllib.parse.quote(str(Path(prof_dir).resolve()))
            cmd = [soffice, "--headless", f"-env:UserInstallation={prof_uri}", "--convert-to", "pdf", "--outdir", str(outdir), str(src)]
            proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            try:
                _out, err = proc.communicate(timeout=args.timeout)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                    proc.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    proc.wait()
                print(json.dumps({"rendered": False, "timed_out": True, "seconds": args.timeout}))
                return 1
            if proc.returncode != 0:
                print(json.dumps({"rendered": False, "error": err.strip()[:200]}))
                return 1
            candidate = outdir / f"{src.stem}.pdf"
            if candidate.is_file():
                pdf_path = candidate

    if pdf_path is None:
        print(json.dumps({"rendered": False, "error": "PDF output not produced"}))
        return 1

    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm:
        print(json.dumps({"rendered": False, "pdf": str(pdf_path), "tool_missing": "pdftoppm", "reason": "pdftoppm not found; PDF generated"}))
        return 3

    ppm_cmd = [pdftoppm, "-png", "-r", str(args.dpi)]
    if args.first:
        ppm_cmd += ["-f", str(args.first)]
    if args.last:
        ppm_cmd += ["-l", str(args.last)]
    ppm_cmd += [str(pdf_path), str(outdir / "page")]
    proc = subprocess.run(ppm_cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False)
    if proc.returncode != 0:
        print(json.dumps({"rendered": False, "pdf": str(pdf_path), "error": proc.stderr.strip()[:200]}))
        return 1

    images = sorted(str(p) for p in outdir.glob("page*.png"))
    print(json.dumps({"rendered": True, "pdf": str(pdf_path), "images": images, "count": len(images)}, indent=2))
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    path = Path(args.file).resolve()
    if not path.is_file():
        print(f"doc_check.py: file not found: {path}", file=sys.stderr)
        return 1
    ext = path.suffix.lower()
    try:
        if ext in (".xlsx", ".xlsm", ".xltx"):
            res = audit_xlsx(path)
        elif ext in (".pptx", ".potx"):
            res = audit_pptx(path)
        elif ext in (".docx", ".dotx"):
            res = audit_docx(path)
        elif ext in (".md", ".markdown"):
            res = audit_markdown(path)
        elif ext == ".pdf":
            res = audit_pdf(path)
        else:
            print(f"doc_check.py: unsupported format: {ext}", file=sys.stderr)
            return 1
    except (zipfile.BadZipFile, ET.ParseError, ValueError) as exc:
        print(json.dumps({"file": str(path), "findings": [finding("flag", "parse_error", str(exc))]}, indent=2))
        return 0

    res["file"] = str(path)
    print(json.dumps(res, indent=2))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_aud = sub.add_parser("audit", help="Read-only audit of .xlsx, .pptx, .docx, .md, or .pdf")
    p_aud.add_argument("file")

    p_con = sub.add_parser("contrast", help="Exact WCAG 2.2 contrast ratio (truncates, never rounds up)")
    p_con.add_argument("fg", help="Foreground color (#RGB, #RRGGBB, #RRGGBBAA, rgba(...))")
    p_con.add_argument("bg", help="Opaque background color (#RGB, #RRGGBB, rgb(...))")

    p_ren = sub.add_parser("render", help="Render document/slides to PNGs via LibreOffice + pdftoppm")
    p_ren.add_argument("file")
    p_ren.add_argument("--outdir", required=True)
    p_ren.add_argument("--dpi", type=int, default=150)
    p_ren.add_argument("--first", type=int, default=0)
    p_ren.add_argument("--last", type=int, default=0)
    p_ren.add_argument("--timeout", type=int, default=120)

    args = parser.parse_args(argv)
    if args.cmd == "audit":
        return cmd_audit(args)
    if args.cmd == "contrast":
        try:
            res = compute_contrast(args.fg, args.bg)
        except ValueError as exc:
            print(f"doc_check.py: {exc}", file=sys.stderr)
            return 1
        print(json.dumps(res, indent=2))
        return 0
    if args.cmd == "render":
        return cmd_render(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
