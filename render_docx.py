# -*- coding: utf-8 -*-
"""Render a structured content dict into the styled Word document."""
import io
import os
import re
from copy import deepcopy
from PIL import Image, ImageOps, ImageStat
from docx import Document
from docx.shared import Pt, Cm, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_BREAK
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

# ---------- palette / fonts ----------
NAVY = "1B2A4A"
NAVY_DARK = "0F1B33"
GOLD = "9A6B1B"
GOLD_SOFT = "C9A45C"
GOLD_LIGHT = "D9C08E"
INK = "24262B"
MUTED = "6C7486"
CREAM = "FBF6E8"
RULE = "D8DFEA"
WHITE = "FFFFFF"

HEAD = "微软雅黑"
BODY = "宋体"
KAI = "楷体"
LATIN = "Georgia"
SANS = "Arial"
CONTENT_W = 16.2


# ---------- low level xml helpers ----------
def _insert_ordered(parent, child, successor_tags):
    for i, existing in enumerate(parent):
        if existing.tag in successor_tags:
            parent.insert(i, child)
            return child
    parent.append(child)
    return child


PPR_AFTER_PBDR = [qn(x) for x in (
    "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku", "w:wordWrap",
    "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN",
    "w:bidi", "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind",
    "w:contextualSpacing", "w:mirrorIndents", "w:suppressOverlap", "w:jc",
    "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
    "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr",
    "w:pPrChange")]


def set_par_border(p, edge, color, sz=6, space=4):
    pPr = p._p.get_or_add_pPr()
    pBdr = pPr.find(qn("w:pBdr"))
    if pBdr is None:
        pBdr = OxmlElement("w:pBdr")
        _insert_ordered(pPr, pBdr, PPR_AFTER_PBDR)
    old = pBdr.find(qn("w:" + edge))
    if old is not None:
        pBdr.remove(old)
    e = OxmlElement("w:" + edge)
    e.set(qn("w:val"), "single")
    e.set(qn("w:sz"), str(sz))
    e.set(qn("w:space"), str(space))
    e.set(qn("w:color"), color)
    order = ["top", "left", "bottom", "right", "between", "bar"]
    idx = order.index(edge)
    inserted = False
    for child in list(pBdr):
        t = child.tag.split("}")[-1]
        if t in order and order.index(t) > idx:
            child.addprevious(e)
            inserted = True
            break
    if not inserted:
        pBdr.append(e)


def set_char_spacing(run, pts):
    rPr = run._element.get_or_add_rPr()
    old = rPr.find(qn("w:spacing"))
    if old is not None:
        rPr.remove(old)
    sp = OxmlElement("w:spacing")
    sp.set(qn("w:val"), str(int(round(pts * 20))))
    succ = [qn(x) for x in ("w:w", "w:kern", "w:position", "w:sz", "w:szCs",
                            "w:highlight", "w:u", "w:effect", "w:bdr", "w:shd",
                            "w:fitText", "w:vertAlign", "w:rtl", "w:cs",
                            "w:em", "w:lang", "w:eastAsianLayout",
                            "w:specVanish", "w:oMath")]
    _insert_ordered(rPr, sp, succ)


def style_run(run, size=10.5, color=INK, bold=False, italic=False,
              cjk=BODY, latin=LATIN, rtl=None, spacing=None):
    f = run.font
    f.size = Pt(size)
    f.bold = bool(bold)
    f.italic = bool(italic)
    f.color.rgb = RGBColor.from_string(color)
    f.name = latin
    rPr = run._element.get_or_add_rPr()
    rf = rPr.find(qn("w:rFonts"))
    if rf is None:
        rf = OxmlElement("w:rFonts")
        rPr.insert(0, rf)
    rf.set(qn("w:ascii"), latin)
    rf.set(qn("w:hAnsi"), latin)
    rf.set(qn("w:eastAsia"), cjk)
    rf.set(qn("w:cs"), SANS if rtl else "Times New Roman")
    szcs = rPr.find(qn("w:szCs"))
    if szcs is None:
        szcs = OxmlElement("w:szCs")
        szcs.set(qn("w:val"), str(int(round(size * 2))))
        succ = [qn(x) for x in ("w:highlight", "w:u", "w:effect", "w:bdr",
                                "w:shd", "w:fitText", "w:vertAlign", "w:rtl",
                                "w:cs", "w:em", "w:lang",
                                "w:eastAsianLayout", "w:specVanish", "w:oMath")]
        _insert_ordered(rPr, szcs, succ)
    else:
        szcs.set(qn("w:val"), str(int(round(size * 2))))
    if rtl:
        f.rtl = True
    if spacing:
        set_char_spacing(run, spacing)


def fill_par(p, runs, size=10.5, color=INK, cjk=BODY, latin=LATIN,
             bold=False, align=WD_ALIGN_PARAGRAPH.LEFT, before=0, after=5,
             line=1.5, first=None, left=None, right=None, keep=False):
    pf = p.paragraph_format
    pf.alignment = align
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    pf.line_spacing = line
    if first is not None:
        pf.first_line_indent = first
    if left is not None:
        pf.left_indent = left
    if right is not None:
        pf.right_indent = right
    if keep:
        pf.keep_with_next = True
    if isinstance(runs, str):
        runs = [(runs, {})]
    for item in runs:
        if isinstance(item, str):
            text, opts = item, {}
        else:
            text, opts = item
        r = p.add_run(text)
        style_run(r, size=opts.get("size", size), color=opts.get("color", color),
                  bold=opts.get("bold", bold), italic=opts.get("italic", False),
                  cjk=opts.get("cjk", cjk), latin=opts.get("latin", latin),
                  rtl=opts.get("rtl"), spacing=opts.get("spacing"))
    return p


class DocBuilder:
    def __init__(self, background=None):
        self.background = background
        self.doc = Document()
        self._setup()

    # ---------- page / styles ----------
    def _setup(self):
        doc = self.doc
        sec = doc.sections[0]
        sec.page_width = Cm(21.0)
        sec.page_height = Cm(29.7)
        sec.top_margin = Cm(2.1)
        sec.bottom_margin = Cm(2.0)
        sec.left_margin = Cm(2.4)
        sec.right_margin = Cm(2.4)
        sec.header_distance = Cm(1.2)
        sec.footer_distance = Cm(1.0)

        normal = doc.styles["Normal"]
        normal.font.name = LATIN
        normal.font.size = Pt(10.5)
        normal.font.color.rgb = RGBColor.from_string(INK)
        rpr = normal.element.get_or_add_rPr()
        rf = rpr.get_or_add_rFonts()
        rf.set(qn("w:ascii"), LATIN)
        rf.set(qn("w:hAnsi"), LATIN)
        rf.set(qn("w:eastAsia"), BODY)
        rf.set(qn("w:cs"), "Times New Roman")
        for a in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            rf.attrib.pop(qn("w:" + a), None)
        npf = normal.paragraph_format
        npf.line_spacing = 1.5
        npf.space_after = Pt(4)
        npf.space_before = Pt(0)

        def style_heading(style_name, size, color, before, after, line):
            st = doc.styles[style_name]
            st.font.name = SANS
            st.font.size = Pt(size)
            st.font.bold = True
            st.font.color.rgb = RGBColor.from_string(color)
            sr = st.element.get_or_add_rPr()
            srf = sr.get_or_add_rFonts()
            for a in ("ascii", "hAnsi"):
                srf.set(qn("w:" + a), SANS)
                srf.attrib.pop(qn("w:" + a + "Theme"), None)
            for a in ("eastAsiaTheme", "cstheme"):
                srf.attrib.pop(qn("w:" + a), None)
            srf.set(qn("w:eastAsia"), HEAD)
            srf.set(qn("w:cs"), SANS)
            spf = st.paragraph_format
            spf.space_before = Pt(before)
            spf.space_after = Pt(after)
            spf.line_spacing = line
            spf.keep_with_next = True
            col = sr.find(qn("w:color"))
            if col is not None:
                for a in ("w:themeColor", "w:themeShade", "w:themeTint"):
                    col.attrib.pop(qn(a), None)

        style_heading("Heading 1", 15, NAVY, 14, 5, 1.2)
        style_heading("Heading 2", 11.5, GOLD, 7, 2, 1.25)

        dd = doc.styles.element.find(qn("w:docDefaults"))
        rd = dd.find(qn("w:rPrDefault")).find(qn("w:rPr"))
        lang = rd.find(qn("w:lang"))
        if lang is not None:
            lang.set(qn("w:eastAsia"), "zh-CN")
            lang.set(qn("w:val"), "en-US")

    # ---------- table helpers ----------
    def make_table(self, rows, cols, widths):
        t = self.doc.add_table(rows=rows, cols=cols)
        t.alignment = WD_TABLE_ALIGNMENT.CENTER
        t.autofit = False
        for i, w in enumerate(widths):
            t.columns[i].width = Cm(w)
        for row in t.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = Cm(w)
        tblPr = t._tbl.tblPr
        tw = str(int(round(sum(widths) / 2.54 * 1440)))
        tblW = tblPr.find(qn("w:tblW"))
        if tblW is None:
            tblW = OxmlElement("w:tblW")
            succ = [qn(x) for x in ("w:jc", "w:tblCellSpacing", "w:tblInd", "w:tblBorders",
                                    "w:shd", "w:tblLayout", "w:tblCellMar", "w:tblLook",
                                    "w:tblCaption", "w:tblDescription")]
            _insert_ordered(tblPr, tblW, succ)
        tblW.set(qn("w:type"), "dxa")
        tblW.set(qn("w:w"), tw)
        layout = tblPr.find(qn("w:tblLayout"))
        if layout is None:
            layout = OxmlElement("w:tblLayout")
            succ = [qn(x) for x in ("w:tblCellMar", "w:tblLook", "w:tblCaption", "w:tblDescription")]
            _insert_ordered(tblPr, layout, succ)
        layout.set(qn("w:type"), "fixed")
        for ri, row in enumerate(t.rows):
            trPr = row._tr.get_or_add_trPr()
            trPr.append(OxmlElement("w:cantSplit"))
            if ri == 0:
                trPr.append(OxmlElement("w:tblHeader"))
        return t

    def set_table_borders(self, t, spec):
        tblPr = t._tbl.tblPr
        old = tblPr.find(qn("w:tblBorders"))
        if old is not None:
            tblPr.remove(old)
        b = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            val = spec.get(edge)
            e = OxmlElement("w:" + edge)
            if val:
                c, s = val
                e.set(qn("w:val"), "single"); e.set(qn("w:sz"), str(s))
                e.set(qn("w:space"), "0"); e.set(qn("w:color"), c)
            else:
                e.set(qn("w:val"), "nil")
            b.append(e)
        succ = [qn(x) for x in ("w:shd", "w:tblLayout", "w:tblCellMar",
                                "w:tblLook", "w:tblCaption", "w:tblDescription")]
        _insert_ordered(tblPr, b, succ)

    def shade_cell(self, cell, fill):
        tcPr = cell._tc.get_or_add_tcPr()
        old = tcPr.find(qn("w:shd"))
        if old is not None:
            tcPr.remove(old)
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear"); shd.set(qn("w:color"), "auto"); shd.set(qn("w:fill"), fill)
        succ = [qn(x) for x in ("w:noWrap", "w:tcMar", "w:textDirection",
                                "w:tcFitText", "w:vAlign", "w:hideMark",
                                "w:headers", "w:cellIns", "w:cellDel",
                                "w:cellMerge", "w:tcPrChange")]
        _insert_ordered(tcPr, shd, succ)

    def cell_borders(self, cell, spec):
        tcPr = cell._tc.get_or_add_tcPr()
        old = tcPr.find(qn("w:tcBorders"))
        if old is not None:
            tcPr.remove(old)
        b = OxmlElement("w:tcBorders")
        for edge in ("top", "left", "bottom", "right"):
            val = spec.get(edge)
            e = OxmlElement("w:" + edge)
            if val:
                c, s = val
                e.set(qn("w:val"), "single"); e.set(qn("w:sz"), str(s))
                e.set(qn("w:space"), "0"); e.set(qn("w:color"), c)
            else:
                e.set(qn("w:val"), "nil")
            b.append(e)
        succ = [qn(x) for x in ("w:shd", "w:noWrap", "w:tcMar", "w:textDirection",
                                "w:tcFitText", "w:vAlign", "w:hideMark")]
        _insert_ordered(tcPr, b, succ)

    def cell_margins(self, cell, top=70, bottom=70, left=115, right=115):
        tcPr = cell._tc.get_or_add_tcPr()
        old = tcPr.find(qn("w:tcMar"))
        if old is not None:
            tcPr.remove(old)
        m = OxmlElement("w:tcMar")
        for edge, v in (("top", top), ("left", left), ("bottom", bottom), ("right", right)):
            e = OxmlElement("w:" + edge)
            e.set(qn("w:w"), str(v)); e.set(qn("w:type"), "dxa")
            m.append(e)
        succ = [qn(x) for x in ("w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark")]
        _insert_ordered(tcPr, m, succ)

    # ---------- content helpers ----------
    def spacer(self, pts=3):
        p = self.doc.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(0); pf.space_after = Pt(0); pf.line_spacing = Pt(pts)
        r = p.add_run(""); r.font.size = Pt(1)
        return p

    def body(self, runs, first=Cm(0.74), after=5, before=0, size=10.5, line=1.5,
             align=WD_ALIGN_PARAGRAPH.LEFT, color=INK, keep=False):
        p = self.doc.add_paragraph()
        return fill_par(p, runs, size=size, color=color, align=align, before=before,
                        after=after, line=line, first=first, keep=keep)

    def h1(self, text):
        p = self.doc.add_paragraph(style="Heading 1")
        p.add_run(text)
        set_par_border(p, "bottom", GOLD_LIGHT, sz=6, space=4)
        return p

    def h2(self, text):
        p = self.doc.add_paragraph(style="Heading 2")
        p.add_run(text)
        return p

    def bullet(self, text, after=4, size=10.5):
        p = self.doc.add_paragraph()
        head = [("•", {"color": GOLD_SOFT, "bold": True, "latin": SANS, "size": size + 0.5}),
                ("  ", {})]
        return fill_par(p, head + [(text, {})], size=size, line=1.46, before=0, after=after,
                        left=Cm(0.6), first=Cm(-0.6))

    def single_box(self, fill=CREAM, borders=None, margins=(150, 140, 300, 300)):
        t = self.make_table(1, 1, [CONTENT_W])
        self.set_table_borders(t, {})
        c = t.cell(0, 0)
        self.shade_cell(c, fill)
        self.cell_margins(c, top=margins[0], bottom=margins[1], left=margins[2], right=margins[3])
        if borders:
            self.cell_borders(c, borders)
        return c

    def verse_box(self, text, cite=None):
        c = self.single_box(fill=CREAM, borders={"left": (GOLD_SOFT, 24)},
                            margins=(160, 150, 300, 300))
        p = c.paragraphs[0]
        size = 15 if len(text) <= 70 else (13 if len(text) <= 140 else 11.5)
        fill_par(p, [(text, {})], size=size, cjk=KAI, color="3B2F1C",
                 align=WD_ALIGN_PARAGRAPH.CENTER, before=2, after=0, line=1.45)
        if cite:
            p2 = c.add_paragraph()
            fill_par(p2, [("—— " + cite, {})], size=9, color="8A6F3F", cjk=HEAD, latin=SANS,
                     align=WD_ALIGN_PARAGRAPH.RIGHT, before=6, after=0, line=1.2)
        self.spacer(3)

    def data_table(self, headers, rows):
        if not headers:
            headers = ["" for _ in (rows[0] if rows else [])]
        ncol = len(headers)
        if ncol == 0:
            return
        # column width weights based on longest cell (capped)
        weights = []
        for ci in range(ncol):
            vals = [headers[ci]] + [(r[ci] if ci < len(r) else "") for r in rows]
            mx = max(len(str(v)) for v in vals)
            weights.append(max(4, min(16, mx)))
        total = float(sum(weights)) or 1.0
        widths = [max(2.1, CONTENT_W * w / total) for w in weights]
        scale = CONTENT_W / sum(widths)
        widths = [w * scale for w in widths]
        fs = 9.3 if ncol <= 3 else (8.8 if ncol == 4 else 8.2)
        t = self.make_table(len(rows) + 1, ncol, widths)
        self.set_table_borders(t, {"top": (GOLD_SOFT, 8), "bottom": (GOLD_SOFT, 8),
                                   "insideH": (RULE, 4)})
        for ci, h in enumerate(headers):
            c = t.cell(0, ci)
            self.shade_cell(c, NAVY)
            self.cell_margins(c, top=78, bottom=78, left=110, right=110)
            p = c.paragraphs[0]
            fill_par(p, [(str(h), {})], size=fs + 0.2, color=WHITE, bold=True, cjk=HEAD,
                     latin=SANS, line=1.3, before=0, after=0)
        for ri, row in enumerate(rows, start=1):
            shade = "F6F8FB" if ri % 2 == 0 else None
            for ci in range(ncol):
                val = row[ci] if ci < len(row) else ""
                c = t.cell(ri, ci)
                if shade:
                    self.shade_cell(c, shade)
                self.cell_margins(c, top=66, bottom=66, left=110, right=110)
                p = c.paragraphs[0]
                if ci == 0:
                    fill_par(p, [(str(val), {})], size=fs, bold=True, color=NAVY, cjk=HEAD,
                             latin=SANS, line=1.3, before=0, after=0)
                else:
                    fill_par(p, [(str(val), {})], size=fs, color=INK, line=1.3, before=0, after=0)
        self.spacer(3)

    # ---------- build ----------
    def add_cover(self, st):
        doc = self.doc
        title = st.get("title") or "核心内容提要"
        subtitle = st.get("subtitle") or "核心内容提要"
        keywords = st.get("keywords") or []
        one_line = st.get("one_line") or ""
        quick = st.get("quick_points") or []

        kick = doc.add_paragraph()
        fill_par(kick, [("核 心 内 容   ·   精 读 提 要",
                         {"color": GOLD, "bold": True, "cjk": HEAD, "latin": SANS,
                          "spacing": 2.0, "size": 9})],
                 size=9, after=0, before=10, line=1.2)
        set_par_border(kick, "top", GOLD_SOFT, sz=12, space=8)

        tlen = len(title)
        tsize = 26 if tlen <= 18 else (23 if tlen <= 26 else (20 if tlen <= 34 else 18))
        tpar = doc.add_paragraph()
        fill_par(tpar, [(title, {"color": NAVY, "bold": True, "cjk": HEAD, "latin": SANS,
                                 "size": tsize})],
                 size=tsize, after=4, before=18, line=1.22)

        if subtitle:
            sub = doc.add_paragraph()
            fill_par(sub, [(subtitle, {"color": GOLD, "cjk": HEAD, "latin": SANS,
                                       "size": 12, "spacing": 0.5})],
                     size=12, after=2, before=0, line=1.3)
        if keywords:
            kp = doc.add_paragraph()
            fill_par(kp, [("关键词　", {"color": GOLD, "bold": True, "cjk": HEAD, "latin": SANS, "size": 9.2, "spacing": 0.8}),
                          ("  ·  ".join(keywords[:8]), {"color": MUTED, "cjk": BODY, "size": 9.2})],
                     size=9.2, after=2, before=2, line=1.35)

        rule = doc.add_paragraph()
        fill_par(rule, [(" ", {"size": 2})], size=2, after=13, before=6, line=1.0)
        set_par_border(rule, "bottom", GOLD_LIGHT, sz=8, space=1)

        # dark core-sentence callout
        cc = self.single_box(fill=NAVY_DARK, borders={"left": ("D9B566", 30)},
                             margins=(250, 250, 340, 360))
        p = cc.paragraphs[0]
        fill_par(p, [("核 心 一 句 话", {"color": "E2BC78", "bold": True, "cjk": HEAD,
                                      "latin": SANS, "size": 8, "spacing": 1.6})],
                 size=8, after=9, before=0, line=1.2)
        if one_line:
            p2 = cc.add_paragraph()
            osize = 12.5 if len(one_line) <= 100 else (11.5 if len(one_line) <= 160 else 10.5)
            fill_par(p2, [("「" + one_line.strip("「」") + "」", {"color": "F5EFE2", "size": osize})],
                     size=osize, after=0, before=0, line=1.56)
        self.spacer(6)

        if quick:
            lab = doc.add_paragraph()
            fill_par(lab, [("◆  ", {"color": GOLD_SOFT, "size": 9, "latin": SANS}),
                           ("核心要点速览", {"color": NAVY, "bold": True, "cjk": HEAD,
                                          "latin": SANS, "size": 10.5, "spacing": 0.8})],
                     size=10.5, before=6, after=7, line=1.3, keep=True)
            for i, q in enumerate(quick[:6]):
                label = str(q.get("label") or "").strip()
                text = str(q.get("text") or "").strip()
                p = doc.add_paragraph()
                runs = [("%02d" % (i + 1), {"color": GOLD_SOFT, "bold": True, "latin": LATIN, "size": 11}),
                        ("   ", {})]
                if label:
                    runs += [(label, {"color": NAVY, "bold": True, "cjk": HEAD, "latin": SANS}),
                             ("　", {})]
                runs += [(text, {"color": INK})]
                fill_par(p, runs, size=10.3, after=5, before=0, line=1.42,
                         left=Cm(1.25), first=Cm(-1.25))

        orn = doc.add_paragraph()
        fill_par(orn, [("— ✦ —", {"color": GOLD_LIGHT, "size": 9, "latin": SANS})],
                 size=9, align=WD_ALIGN_PARAGRAPH.CENTER, before=24, after=0, line=1.2)
        pb = doc.add_paragraph()
        pb.add_run().add_break(WD_BREAK.PAGE)

    def add_blocks(self, blocks):
        for b in blocks or []:
            t = b.get("type")
            if t == "p":
                txt = str(b.get("text") or "").strip()
                if txt:
                    self.body([(txt, {})])
            elif t == "h":
                txt = str(b.get("text") or "").strip()
                if txt:
                    self.h2(txt)
            elif t == "list":
                for it in b.get("items") or []:
                    it = str(it).strip()
                    if it:
                        self.bullet(it)
            elif t == "quote":
                txt = str(b.get("text") or "").strip()
                if txt:
                    self.verse_box(txt, b.get("cite") or None)
            elif t == "table":
                headers = [str(x) for x in (b.get("headers") or [])]
                rows = [[str(c) for c in r] for r in (b.get("rows") or [])]
                if headers or rows:
                    self.data_table(headers, rows)

    def add_section(self, sec):
        head = str(sec.get("heading") or "").strip()
        blocks = sec.get("blocks") or []
        if not head and not blocks:
            return
        if head:
            self.h1(head)
        self.add_blocks(blocks)

    def add_closing(self, closing, fallback_quote="", fallback_cite=""):
        closing = closing or {}
        head = str(closing.get("heading") or "结语：三点提炼").strip() or "结语：三点提炼"
        points = [p for p in (closing.get("points") or []) if isinstance(p, dict) and (p.get("text") or p.get("label"))]
        self.h1(head)
        for i, q in enumerate(points[:4]):
            label = str(q.get("label") or "").strip()
            text = str(q.get("text") or "").strip()
            p = self.doc.add_paragraph()
            runs = [("%02d" % (i + 1), {"color": GOLD_SOFT, "bold": True, "latin": LATIN, "size": 12.5}),
                    ("   ", {})]
            if label:
                runs += [(label, {"color": NAVY, "bold": True, "cjk": HEAD, "latin": SANS}), ("　", {})]
            runs += [(text, {})]
            fill_par(p, runs, size=10.5, after=6, before=0, line=1.5, left=Cm(0.2), first=Cm(-0.2))
        quote = str(closing.get("quote") or fallback_quote or "").strip()
        cite = str(closing.get("cite") or fallback_cite or "").strip()
        if quote:
            qlen = len(quote)
            qsize = 14 if qlen <= 46 else (12.5 if qlen <= 70 else 11)
            runs = [("「" + quote.strip("「」") + "」", {"color": "3B2F1C", "cjk": KAI, "size": qsize})]
            if cite:
                runs.append(("　——" + cite, {"color": GOLD, "cjk": KAI, "size": qsize - 4}))
            final = self.doc.add_paragraph()
            fill_par(final, runs, size=qsize, align=WD_ALIGN_PARAGRAPH.CENTER,
                     before=12, after=0, line=1.4)

    def add_footer(self, title_text=""):
        doc = self.doc
        sec = doc.sections[0]
        sec.different_first_page_header_footer = True
        footer = sec.footer
        fp = footer.paragraphs[0]
        fp.paragraph_format.space_before = Pt(4)
        fp.paragraph_format.space_after = Pt(0)
        fp.paragraph_format.line_spacing = 1.0
        fp.paragraph_format.tab_stops.add_tab_stop(Cm(CONTENT_W), WD_TAB_ALIGNMENT.RIGHT)
        set_par_border(fp, "top", GOLD_LIGHT, sz=4, space=6)

        def frun(text):
            r = fp.add_run(text)
            style_run(r, size=8.5, color="8A94A6", cjk=HEAD, latin=SANS)
            return r

        label = "核心内容提要" + (" · " + title_text if title_text else "")
        if len(label) > 46:
            label = "核心内容提要"
        frun(label)
        frun("\t")
        frun("第 ")

        def add_field(instr, placeholder):
            r1 = fp.add_run(); style_run(r1, size=8.5, color="8A94A6", cjk=HEAD, latin=SANS)
            fc = OxmlElement("w:fldChar"); fc.set(qn("w:fldCharType"), "begin"); r1._r.append(fc)
            r2 = fp.add_run(); style_run(r2, size=8.5, color="8A94A6", cjk=HEAD, latin=SANS)
            it = OxmlElement("w:instrText"); it.set(qn("xml:space"), "preserve"); it.text = " %s " % instr; r2._r.append(it)
            r3 = fp.add_run(); style_run(r3, size=8.5, color="8A94A6", cjk=HEAD, latin=SANS)
            fc = OxmlElement("w:fldChar"); fc.set(qn("w:fldCharType"), "separate"); r3._r.append(fc)
            r4 = fp.add_run(placeholder); style_run(r4, size=8.5, color="8A94A6", cjk=HEAD, latin=SANS)
            r5 = fp.add_run(); style_run(r5, size=8.5, color="8A94A6", cjk=HEAD, latin=SANS)
            fc = OxmlElement("w:fldChar"); fc.set(qn("w:fldCharType"), "end"); r5._r.append(fc)

        add_field("PAGE", "1")
        frun(" 页 / 共 ")
        add_field("NUMPAGES", "1")
        frun(" 页")

    # ---------- optional full-page background (Word header anchored image) ----------
    def _word_bg_stream(self):
        im = Image.open(self.background)
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            rgba = im.convert("RGBA")
            base = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            im = Image.alpha_composite(base, rgba).convert("RGB")
        else:
            im = im.convert("RGB")
        tw, th = 1240, 1754
        w, h = im.size
        target = tw / float(th)
        cur = w / float(h)
        if cur > target:
            nw = int(round(h * target)); x0 = (w - nw) // 2
            im = im.crop((x0, 0, x0 + nw, h))
        elif cur < target:
            nh = int(round(w / target)); y0 = (h - nh) // 2
            im = im.crop((0, y0, w, y0 + nh))
        im = im.resize((tw, th), Image.LANCZOS)
        lum = ImageStat.Stat(im.convert("L")).mean[0] / 255.0
        veil = 0.72 if lum < 0.55 else 0.58
        white = Image.new("RGB", im.size, (255, 255, 255))
        im = Image.blend(im, white, veil)
        bio = io.BytesIO()
        im.save(bio, "JPEG", quality=88, optimize=True)
        bio.seek(0)
        return bio

    def _anchor_picture_in_header(self, header, bio, width_emu, height_emu, docpr_id):
        p = header.paragraphs[0] if header.paragraphs else header.add_paragraph()
        pf = p.paragraph_format
        pf.space_before = Pt(0)
        pf.space_after = Pt(0)
        pf.line_spacing = 1.0
        run = p.add_run()
        bio.seek(0)
        run.add_picture(bio, width=width_emu, height=height_emu)
        drawing = run._r.find(qn("w:drawing"))
        if drawing is None or len(drawing) == 0:
            return
        inline = drawing[0]
        extent = inline.find(qn("wp:extent"))
        docPr = inline.find(qn("wp:docPr"))
        cnv = inline.find(qn("wp:cNvGraphicFramePr"))
        graphic = inline.find(qn("a:graphic"))
        if extent is None or docPr is None or graphic is None:
            return
        anchor = OxmlElement("wp:anchor")
        for k, v in (("distT", "0"), ("distB", "0"), ("distL", "0"), ("distR", "0"),
                     ("simplePos", "0"), ("relativeHeight", "0"), ("behindDoc", "1"),
                     ("locked", "0"), ("layoutInCell", "1"), ("allowOverlap", "1")):
            anchor.set(k, v)
        sp = OxmlElement("wp:simplePos"); sp.set("x", "0"); sp.set("y", "0"); anchor.append(sp)
        posH = OxmlElement("wp:positionH"); posH.set("relativeFrom", "page")
        off = OxmlElement("wp:posOffset"); off.text = "0"; posH.append(off); anchor.append(posH)
        posV = OxmlElement("wp:positionV"); posV.set("relativeFrom", "page")
        off2 = OxmlElement("wp:posOffset"); off2.text = "0"; posV.append(off2); anchor.append(posV)
        anchor.append(deepcopy(extent))
        ee = OxmlElement("wp:effectExtent")
        for k in ("l", "t", "r", "b"):
            ee.set(k, "0")
        anchor.append(ee)
        anchor.append(OxmlElement("wp:wrapNone"))
        dp = deepcopy(docPr)
        dp.set("id", str(docpr_id))
        dp.set("name", "WordPageBackground%d" % docpr_id)
        anchor.append(dp)
        if cnv is not None:
            anchor.append(deepcopy(cnv))
        anchor.append(deepcopy(graphic))
        drawing.remove(inline)
        drawing.append(anchor)

    def apply_page_background(self):
        if not self.background or not os.path.isfile(self.background):
            return
        try:
            bio = self._word_bg_stream()
        except Exception as e:
            print("[warn] word background failed:", e)
            return
        sec = self.doc.sections[0]
        sec.different_first_page_header_footer = True
        for i, hdr in enumerate((sec.header, sec.first_page_header)):
            try:
                if hdr.is_linked_to_previous:
                    hdr.is_linked_to_previous = False
                bio.seek(0)
                self._anchor_picture_in_header(hdr, bio, sec.page_width, sec.page_height, 9100 + i)
            except Exception as e:
                print("[warn] word header background failed:", e)

    def build(self, st):
        self.add_cover(st)
        for sec in st.get("sections") or []:
            self.add_section(sec)
        self.add_closing(st.get("closing") or {}, "")
        self.add_footer(str(st.get("title") or ""))
        self.apply_page_background()
        cp = self.doc.core_properties
        cp.title = str(st.get("title") or "核心内容提要")
        cp.subject = "核心内容提要"
        cp.author = "LumenDraft"
        cp.language = "zh-CN"


def render_docx(structure, out_path, background=None):
    b = DocBuilder(background=background)
    b.build(structure)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    b.doc.save(out_path)
    return out_path
