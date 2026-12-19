# -*- coding: utf-8 -*-
"""Render a structured content dict into a dark-gold PowerPoint deck."""
import io
import os
import re
import math
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR, MSO_AUTO_SIZE
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.ns import qn
from lxml import etree

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE_DIR, "assets")
BG_COVER = os.path.join(ASSETS, "bg_cover.png")
BG_CONTENT = os.path.join(ASSETS, "bg_content.png")
BG_CLOSING = os.path.join(ASSETS, "bg_closing.png")

GOLD = "E3B865"
GOLD_BRIGHT = "F3D391"
GOLD_DIM = "A9823F"
GOLD_SOFT = "D8B56E"
CREAM = "F6F1E4"
TEXT = "DDE3EE"
MUTED = "93A0B8"
FAINT = "6E7B93"
PANEL = "111A2C"
PANEL_DEEP = "0E182B"
BORDER = "273550"
WHITE = "FFFFFF"

CJK = "微软雅黑"
LAT = "Arial"
SERIF = "Georgia"

M = 0.8
CW = 11.733
TOP = 1.74
BOTTOM = 6.56
AVAIL = BOTTOM - TOP
GAP = 0.15


# ----------------------------------------------------------------------------
# Background generation (only when assets are missing)
# ----------------------------------------------------------------------------
def _h2r(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _bg_make(name, top, bottom, glows, vignette=0.35, stars=0, seed=3, W=640, H=360):
    from PIL import Image
    import random
    top = _h2r(top); bottom = _h2r(bottom)
    rnd = random.Random(seed)
    img = Image.new("RGB", (W, H))
    px = img.load()
    base = []
    for y in range(H):
        t = y / (H - 1.0)
        base.append(tuple(top[i] + (bottom[i] - top[i]) * t for i in range(3)))
    for y in range(H):
        row = base[y]
        for x in range(W):
            r, g, b = row
            for gl in glows:
                dx = (x - gl["cx"] * W) / (gl["r"] * W)
                dy = (y - gl["cy"] * H) / (gl["r"] * W)
                d2 = dx * dx + dy * dy
                if d2 < 12:
                    a = gl["i"] * math.exp(-d2 * gl.get("k", 2.0))
                    if a > 0.002:
                        c = gl["c"]
                        r += (c[0] - r) * a; g += (c[1] - g) * a; b += (c[2] - b) * a
            vx = (x / W - 0.5) / 0.78
            vy = (y / H - 0.5) / 0.78
            v = 1.0 - vignette * min(1.0, (vx * vx + vy * vy) * 0.92)
            px[x, y] = (int(max(0, min(255, r * v))), int(max(0, min(255, g * v))), int(max(0, min(255, b * v))))
    for _ in range(stars):
        sx = rnd.randrange(0, W); sy = rnd.randrange(0, int(H * 0.72))
        cur = px[sx, sy]; d = rnd.randrange(18, 58)
        px[sx, sy] = (min(255, cur[0] + d), min(255, cur[1] + d), min(255, cur[2] + int(d * 1.15)))
    img = img.resize((1920, 1080), Image.BICUBIC)
    img.save(name, optimize=True)


def ensure_assets():
    os.makedirs(ASSETS, exist_ok=True)
    if not os.path.exists(BG_COVER):
        _bg_make(BG_COVER, "#071021", "#03060d", [
            {"cx": 0.775, "cy": 0.42, "r": 0.90, "c": (115, 80, 38), "i": 0.32, "k": 2.0},
            {"cx": 0.775, "cy": 0.42, "r": 0.46, "c": (205, 145, 68), "i": 0.55, "k": 2.2},
            {"cx": 0.775, "cy": 0.42, "r": 0.19, "c": (255, 214, 148), "i": 0.95, "k": 2.7},
            {"cx": 0.775, "cy": 0.42, "r": 0.080, "c": (255, 245, 218), "i": 1.0, "k": 3.0},
        ], vignette=0.36, stars=95, seed=11)
    if not os.path.exists(BG_CONTENT):
        _bg_make(BG_CONTENT, "#071021", "#050810", [
            {"cx": 0.95, "cy": -0.08, "r": 0.60, "c": (135, 92, 42), "i": 0.30, "k": 2.0},
            {"cx": 0.95, "cy": -0.08, "r": 0.30, "c": (215, 155, 80), "i": 0.30, "k": 2.3},
        ], vignette=0.34)
    if not os.path.exists(BG_CLOSING):
        _bg_make(BG_CLOSING, "#071021", "#05070e", [
            {"cx": 0.5, "cy": 1.13, "r": 0.85, "c": (150, 100, 45), "i": 0.52, "k": 1.8},
            {"cx": 0.5, "cy": 1.10, "r": 0.44, "c": (235, 170, 85), "i": 0.78, "k": 2.1},
            {"cx": 0.5, "cy": 1.07, "r": 0.18, "c": (255, 222, 158), "i": 0.90, "k": 2.5},
        ], vignette=0.38, stars=25, seed=5)


def _fit_blob(path, tw=1920, th=1080):
    """Center-crop any image to the slide aspect ratio and return JPEG bytes."""
    im = Image.open(path)
    im = ImageOps.exif_transpose(im)
    if im.mode in ("RGBA", "LA", "P"):
        rgba = im.convert("RGBA")
        base = Image.new("RGBA", rgba.size, (11, 17, 29, 255))
        im = Image.alpha_composite(base, rgba).convert("RGB")
    else:
        im = im.convert("RGB")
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
    bio = io.BytesIO()
    im.save(bio, "JPEG", quality=90, optimize=True)
    return bio.getvalue()


# ----------------------------------------------------------------------------
# pptx primitives
# ----------------------------------------------------------------------------
def E(tag, **attrs):
    el = etree.Element(qn(tag))
    for k, v in attrs.items():
        el.set(k, str(v))
    return el


def txt(s, x, y, w, h, anchor=MSO_ANCHOR.TOP, margins=(0, 0, 0, 0), wrap=True):
    tb = s.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = wrap
    tf.auto_size = MSO_AUTO_SIZE.NONE
    tf.vertical_anchor = anchor
    tf.margin_left = Inches(margins[0]); tf.margin_right = Inches(margins[1])
    tf.margin_top = Inches(margins[2]); tf.margin_bottom = Inches(margins[3])
    return tf


def _set_bullet(p, char="•", indent=0.24, color=GOLD):
    pPr = p._p.get_or_add_pPr()
    pPr.set("marL", str(int(Inches(indent))))
    pPr.set("indent", str(-int(Inches(indent))))
    buClr = E("a:buClr"); buClr.append(E("a:srgbClr", val=color))
    buFont = E("a:buFont", typeface="Arial")
    buChar = E("a:buChar", char=char)
    pPr.append(buClr); pPr.append(buFont); pPr.append(buChar)


def add_par(tf, runs, size=14, color=TEXT, bold=False, align=PP_ALIGN.LEFT,
            before=0, after=0, line=1.15, first=False, bullet=None,
            bullet_indent=0.24, spc=None, cjk=CJK, latin=LAT):
    if first and len(tf.paragraphs) == 1 and not tf.paragraphs[0].runs:
        p = tf.paragraphs[0]
    else:
        p = tf.add_paragraph()
    p.alignment = align
    p.space_before = Pt(before)
    p.space_after = Pt(after)
    if line:
        p.line_spacing = line
    if bullet:
        _set_bullet(p, bullet, bullet_indent)
    if isinstance(runs, str):
        runs = [runs]
    for item in runs:
        if isinstance(item, str):
            text, opts = item, {}
        else:
            text, opts = item
        r = p.add_run()
        r.text = text
        f = r.font
        f.size = Pt(opts.get("size", size))
        f.bold = opts.get("bold", bold)
        f.italic = opts.get("italic", False)
        f.name = opts.get("latin", latin)
        f.color.rgb = RGBColor.from_string(opts.get("color", color))
        rPr = r._r.get_or_add_rPr()
        sp = opts.get("spc", spc)
        if sp is not None:
            rPr.set("spc", str(int(round(sp * 100))))
        alpha = opts.get("alpha")
        if alpha is not None:
            sf = rPr.find(qn("a:solidFill"))
            if sf is not None:
                clr = sf.find(qn("a:srgbClr"))
                if clr is not None:
                    clr.append(E("a:alpha", val=str(int(round(alpha * 100000)))))
        rPr.append(E("a:ea", typeface=opts.get("cjk", cjk)))
        rPr.append(E("a:cs", typeface=opts.get("cs", "Arial")))
    return p


def _fill_alpha(sp, alpha):
    sf = sp._element.spPr.find(qn("a:solidFill"))
    clr = sf.find(qn("a:srgbClr"))
    clr.append(E("a:alpha", val=str(int(round(alpha * 100000)))))


def _line_alpha(sp, alpha):
    ln = sp._element.spPr.find(qn("a:ln"))
    sf = ln.find(qn("a:solidFill"))
    clr = sf.find(qn("a:srgbClr"))
    clr.append(E("a:alpha", val=str(int(round(alpha * 100000)))))


def rect(s, x, y, w, h, fill=None, line=None, line_w=0.75, radius=0.055,
         shape=MSO_SHAPE.ROUNDED_RECTANGLE, alpha=None, line_alpha=None):
    sp = s.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        try:
            sp.adjustments[0] = radius
        except Exception:
            pass
    if fill is None:
        sp.fill.background()
    else:
        sp.fill.solid()
        sp.fill.fore_color.rgb = RGBColor.from_string(fill)
        if alpha is not None:
            _fill_alpha(sp, alpha)
    if line is None:
        sp.line.fill.background()
    else:
        sp.line.color.rgb = RGBColor.from_string(line)
        sp.line.width = Pt(line_w)
        if line_alpha is not None:
            _line_alpha(sp, line_alpha)
    sp.shadow.inherit = False
    return sp


def line(s, x, y, w, h, color=GOLD, alpha=None):
    return rect(s, x, y, w, h, fill=color, shape=MSO_SHAPE.RECTANGLE, alpha=alpha)


def card(s, x, y, w, h, fill=PANEL, border=BORDER, radius=0.055):
    return rect(s, x, y, w, h, fill=fill, line=border, line_w=0.75, radius=radius)


# ----------------------------------------------------------------------------
# text metrics
# ----------------------------------------------------------------------------
def units(s):
    u = 0.0
    for ch in str(s or ""):
        o = ord(ch)
        if o < 128:
            u += 0.55
        elif ch == " ":
            u += 0.32
        else:
            u += 1.0
    return u


def est_lines(s, width_in, size_pt):
    cpl = max(4.0, width_in * 72.0 / max(size_pt, 6) * 0.97)
    return max(1, int(math.ceil(units(s) / cpl)))


def split_by_units(text, max_units):
    text = str(text or "").strip()
    if units(text) <= max_units:
        return [text] if text else []
    parts = re.split(r"(?<=[。！？!?；;])|\n+", text)
    chunks, cur, cu = [], "", 0.0
    for p in parts:
        p = p.strip()
        if not p:
            continue
        pu = units(p)
        if pu > max_units:
            if cur:
                chunks.append(cur); cur, cu = "", 0.0
            step = max(12, int(max_units))
            for i in range(0, len(p), step):
                chunks.append(p[i:i + step])
            continue
        if cur and cu + pu > max_units:
            chunks.append(cur); cur, cu = p, pu
        else:
            cur += p; cu += pu
    if cur:
        chunks.append(cur)
    return [c for c in chunks if c.strip()]


def prepare_blocks(blocks):
    out = []
    for b in blocks or []:
        t = b.get("type")
        if t == "p":
            for part in split_by_units(b.get("text", ""), 250):
                out.append({"type": "p", "text": part})
        elif t == "h":
            if str(b.get("text") or "").strip():
                out.append({"type": "h", "text": str(b.get("text")).strip()})
        elif t == "list":
            items = [str(x).strip() for x in (b.get("items") or []) if str(x).strip()]
            for i in range(0, len(items), 4):
                out.append({"type": "list", "items": items[i:i + 4]})
        elif t == "quote":
            parts = split_by_units(b.get("text", ""), 150)
            for i, part in enumerate(parts):
                out.append({"type": "quote", "text": part,
                            "cite": b.get("cite", "") if i == len(parts) - 1 else ""})
        elif t == "table":
            headers = [str(x) for x in (b.get("headers") or [])]
            rows = [[str(c) for c in r] for r in (b.get("rows") or [])]
            ncol = max([len(headers)] + [len(r) for r in rows] + [0])
            if ncol == 0:
                continue
            headers = (headers + [""] * ncol)[:ncol]
            rows = [(r + [""] * ncol)[:ncol] for r in rows]
            if len(rows) <= 6:
                out.append({"type": "table", "headers": headers, "rows": rows})
            else:
                for i in range(0, len(rows), 5):
                    out.append({"type": "table", "headers": headers, "rows": rows[i:i + 5]})
    return out


# ----------------------------------------------------------------------------
# table metrics + drawing
# ----------------------------------------------------------------------------
def table_metrics(headers, rows, width, fs=None):
    ncol = max(len(headers), max((len(r) for r in rows), default=0))
    if ncol == 0:
        return None
    headers = (headers + [""] * ncol)[:ncol]
    rows = [(r + [""] * ncol)[:ncol] for r in rows]
    weights = []
    for ci in range(ncol):
        vals = [headers[ci]] + [r[ci] for r in rows]
        mu = max(units(v) for v in vals)
        weights.append(max(4.0, min(20.0, mu)))
    tot = sum(weights) or 1.0
    widths = [width * w / tot for w in weights]
    if fs is None:
        fs = 11.5 if ncol <= 3 else (10.5 if ncol == 4 else 9.5)
    hh = 0.42
    for ci in range(ncol):
        lines = est_lines(headers[ci] or " ", max(0.4, widths[ci] - 0.22), fs)
        hh = max(hh, lines * fs * 1.28 / 72.0 + 0.20)
    rhs = []
    for r in rows:
        rh = 0.40
        for ci in range(ncol):
            lines = est_lines(r[ci] or " ", max(0.4, widths[ci] - 0.22), fs)
            rh = max(rh, lines * fs * 1.30 / 72.0 + 0.20)
        rhs.append(rh)
    return {"ncol": ncol, "widths": widths, "fs": fs, "hh": hh, "rhs": rhs,
            "total": hh + sum(rhs)}


def draw_table(slide, x, y, headers, rows, width=CW):
    m = table_metrics(headers, rows, width)
    if not m:
        return 0
    ncol, widths, fs, hh, rhs = m["ncol"], m["widths"], m["fs"], m["hh"], m["rhs"]
    headers = (headers + [""] * ncol)[:ncol]
    rows = [(r + [""] * ncol)[:ncol] for r in rows]
    y = y + 0.02
    # header
    cx = x
    for ci in range(ncol):
        tb = txt(slide, cx + 0.08, y, widths[ci] - 0.16, hh - 0.04,
                 anchor=MSO_ANCHOR.MIDDLE, wrap=True)
        add_par(tb, [(headers[ci], {"size": fs, "color": GOLD_BRIGHT, "bold": True})],
                first=True, line=1.18)
        cx += widths[ci]
    line(slide, x, y + hh - 0.03, width, 0.03, color=GOLD_DIM)
    ry = y + hh
    for ri, r in enumerate(rows):
        rh = rhs[ri]
        fillc = "121C30" if ri % 2 == 0 else "0D1628"
        rect(slide, x, ry, width, rh - 0.03, fill=fillc, shape=MSO_SHAPE.RECTANGLE)
        cx = x
        for ci in range(ncol):
            tb = txt(slide, cx + 0.08, ry, widths[ci] - 0.16, rh - 0.05,
                     anchor=MSO_ANCHOR.MIDDLE, wrap=True)
            if ci == 0:
                add_par(tb, [(r[ci], {"size": fs, "color": CREAM, "bold": True})],
                        first=True, line=1.18)
            else:
                add_par(tb, [(r[ci], {"size": fs, "color": "C3CDDF"})],
                        first=True, line=1.18)
            cx += widths[ci]
        ry += rh
    return ry - y


# ----------------------------------------------------------------------------
# block metrics + drawing
# ----------------------------------------------------------------------------
def _p_size(text):
    return 15 if units(text) <= 150 else 14


def _quote_size(text):
    u = units(text)
    if u <= 42:
        return 21
    if u <= 85:
        return 18.5
    if u <= 130:
        return 16
    return 14.5


def block_height(b):
    t = b.get("type")
    if t == "p":
        txt_ = b.get("text", "")
        size = _p_size(txt_)
        return est_lines(txt_, CW - 0.05, size) * size * 1.42 / 72.0 + 0.10
    if t == "h":
        return 0.46
    if t == "list":
        h = 0.02
        for it in b.get("items", []):
            lines = est_lines(it, CW - 0.34, 15)
            h += lines * 15 * 1.38 / 72.0 + 0.075
        return h
    if t == "quote":
        txt_ = b.get("text", "")
        size = _quote_size(txt_)
        lines = est_lines(txt_, CW - 0.80, size)
        return lines * size * 1.32 / 72.0 + 0.36 + (0.26 if b.get("cite") else 0.0)
    if t == "table":
        m = table_metrics(b.get("headers", []), b.get("rows", []), CW)
        return (m["total"] if m else 0) + 0.06
    return 0


def draw_block(slide, b, y):
    t = b.get("type")
    if t == "p":
        txt_ = b.get("text", "")
        size = _p_size(txt_)
        h = est_lines(txt_, CW - 0.05, size) * size * 1.42 / 72.0 + 0.10
        tb = txt(slide, M, y, CW, h)
        add_par(tb, [(txt_, {"size": size, "color": "D5DDEA"})], first=True, line=1.42)
        return y + h
    if t == "h":
        line(slide, M, y + 0.12, 0.055, 0.30, color=GOLD)
        tb = txt(slide, M + 0.20, y + 0.02, CW - 0.20, 0.42, anchor=MSO_ANCHOR.MIDDLE)
        add_par(tb, [(b.get("text", ""), {"size": 19, "color": GOLD_BRIGHT, "bold": True})],
                first=True, line=1.0)
        return y + 0.46
    if t == "list":
        items = b.get("items", [])
        h = 0.02
        for it in items:
            h += est_lines(it, CW - 0.34, 15) * 15 * 1.38 / 72.0 + 0.075
        tb = txt(slide, M, y, CW, h + 0.1)
        for i, it in enumerate(items):
            add_par(tb, [(it, {"size": 15, "color": "CDD7E5"})], first=(i == 0),
                    before=(0 if i == 0 else 5), line=1.38, bullet="•", bullet_indent=0.24)
        return y + h
    if t == "quote":
        txt_ = b.get("text", "")
        size = _quote_size(txt_)
        lines = est_lines(txt_, CW - 0.80, size)
        h = lines * size * 1.32 / 72.0 + 0.36 + (0.26 if b.get("cite") else 0.0)
        rect(slide, M, y, CW, h, fill=PANEL_DEEP, line="2A3A57", shape=MSO_SHAPE.RECTANGLE)
        line(slide, M, y, 0.055, h, color=GOLD)
        tb = txt(slide, M + 0.42, y + 0.10, CW - 0.78, h - 0.18, anchor=MSO_ANCHOR.MIDDLE)
        add_par(tb, [("「" + txt_.strip("「」") + "」", {"size": size, "color": CREAM})],
                first=True, line=1.30)
        if b.get("cite"):
            add_par(tb, [("—— " + str(b.get("cite")), {"size": 11, "color": "B79A63"})],
                    before=3, line=1.0)
        return y + h
    if t == "table":
        h = draw_table(slide, M, y, b.get("headers", []), b.get("rows", []), CW)
        return y + h + 0.06
    return y


def pack_blocks(blocks):
    blocks = prepare_blocks(blocks)
    pages, cur, curh = [], [], 0.0
    for b in blocks:
        hb = block_height(b)
        add = hb + (GAP if cur else 0)
        if cur and curh + add > AVAIL:
            pages.append(cur); cur = [b]; curh = hb
        else:
            cur.append(b); curh += add
    if cur:
        pages.append(cur)
    return pages or [[]]


# ----------------------------------------------------------------------------
# Deck
# ----------------------------------------------------------------------------
class Deck:
    def __init__(self, background=None):
        ensure_assets()
        self.prs = Presentation()
        self.prs.slide_width = Inches(13.333)
        self.prs.slide_height = Inches(7.5)
        self.blank = self.prs.slide_layouts[6]
        self.page_slots = []   # (slide_index, text_frame)
        self.bg_bytes = None
        if background and os.path.isfile(background):
            try:
                self.bg_bytes = _fit_blob(background, 1920, 1080)
            except Exception:
                self.bg_bytes = None
        # dark scrim strength so light text stays readable on arbitrary uploaded images
        self.scrim = {"cover": 0.56, "content": 0.66, "closing": 0.62}

    # ---------- chrome ----------
    def new_slide(self, bg, kind="content"):
        s = self.prs.slides.add_slide(self.blank)
        if self.bg_bytes:
            s.shapes.add_picture(io.BytesIO(self.bg_bytes), 0, 0,
                                 width=self.prs.slide_width, height=self.prs.slide_height)
            rect(s, 0, 0, 13.333, 7.5, fill="050912", shape=MSO_SHAPE.RECTANGLE,
                 alpha=self.scrim.get(kind, 0.62))
        else:
            s.shapes.add_picture(bg, 0, 0, width=self.prs.slide_width, height=self.prs.slide_height)
        return s

    def footer(self, s):
        idx = len(self.prs.slides)
        line(s, M, 6.99, CW, 0.012, color="1E2A42")
        tf = txt(s, M, 7.07, 8.0, 0.26)
        add_par(tf, [("核心内容提要 · LumenDraft", {"size": 8.5, "color": "65738C"})],
                first=True, line=1.0)
        tf = txt(s, 10.53, 7.07, 2.0, 0.26)
        add_par(tf, [("00 / 00", {"size": 8.5, "color": GOLD_DIM, "bold": True, "latin": SERIF})],
                first=True, align=PP_ALIGN.RIGHT, line=1.0)
        self.page_slots.append((idx, tf))

    def header(self, s, kicker, title):
        tf = txt(s, M, 0.40, 10.2, 0.3)
        add_par(tf, [(kicker, {"size": 11, "color": GOLD, "bold": True, "spc": 1.6})],
                first=True, line=1.0)
        u = units(title)
        tsize = 30 if u <= 18 else (26 if u <= 26 else 22)
        tf = txt(s, M, 0.67, 11.2, 0.66)
        add_par(tf, [(title, {"size": tsize, "color": CREAM, "bold": True, "spc": 0.4})],
                first=True, line=1.0)
        line(s, M, 1.46, 0.95, 0.045, color=GOLD)
        tf = txt(s, 9.3, 0.45, 3.23, 0.28)
        add_par(tf, [("CONTENT OVERVIEW", {"size": 9, "color": "6F6250", "bold": True, "spc": 3.0})],
                first=True, align=PP_ALIGN.RIGHT, line=1.0)
        self.footer(s)

    def notes(self, s, text):
        try:
            s.notes_slide.notes_text_frame.text = (text or "")[:1200]
        except Exception:
            pass

    # ---------- slides ----------
    def add_cover(self, st):
        s = self.new_slide(BG_COVER, "cover")
        title = st.get("title") or "核心内容提要"
        subtitle = st.get("subtitle") or "核心内容提要"
        kws = st.get("keywords") or []
        one_line = st.get("one_line") or ""

        # faint keyword watermark on the right
        if kws:
            kw = str(kws[0])
            wm_size = 150 if len(kw) <= 1 else (120 if len(kw) == 2 else (88 if len(kw) == 3 else (68 if len(kw) == 4 else 50)))
            if wm_size * max(1, len(kw)) / 72.0 > 3.3:
                wm_size = 3.3 * 72.0 / max(1, len(kw))
            tf = txt(s, 9.35, 2.95, 3.45, 2.1, anchor=MSO_ANCHOR.MIDDLE)
            add_par(tf, [(kw, {"size": wm_size, "color": "E9BE77", "alpha": 0.13,
                               "bold": True, "spc": 0.0})],
                    first=True, align=PP_ALIGN.CENTER, line=0.95)

        line(s, 0.97, 1.23, 0.62, 0.035, color=GOLD)
        tf = txt(s, 0.95, 1.39, 8.0, 0.35)
        add_par(tf, [("核心内容 · 精读提要", {"size": 13.5, "color": GOLD, "bold": True, "spc": 2.0})],
                first=True, line=1.0)

        u = units(title)
        tsize = 56 if u <= 10 else (46 if u <= 14 else (38 if u <= 19 else (31 if u <= 27 else 26)))
        tf = txt(s, 0.90, 1.84, 8.45, 2.42, anchor=MSO_ANCHOR.MIDDLE)
        add_par(tf, [(title, {"size": tsize, "color": CREAM, "bold": True, "spc": 1.0})],
                first=True, line=1.05)

        tf = txt(s, 0.95, 4.28, 8.9, 0.42)
        add_par(tf, [(subtitle, {"size": 20, "color": "C9D2E3", "spc": 0.4})], first=True, line=1.0)

        line(s, 0.97, 4.86, 1.42, 0.045, color=GOLD)

        show_one = one_line if len(one_line) <= 105 else one_line[:104] + "…"
        osize = 17.5 if len(show_one) <= 55 else (15.5 if len(show_one) <= 85 else 13.8)
        tf = txt(s, 0.95, 5.03, 8.35, 0.95)
        add_par(tf, [(show_one, {"size": osize, "color": "CED7E6"})], first=True, line=1.36)

        if kws:
            kwtxt = "  ·  ".join(str(k) for k in kws[:7])
            tf = txt(s, 0.95, 6.18, 8.9, 0.3)
            add_par(tf, [("关键词　", {"size": 10, "color": GOLD, "bold": True, "spc": 1.0}),
                         (kwtxt, {"size": 10, "color": "A9B6CC"})], first=True, line=1.0)

        tf = txt(s, 0.95, 6.74, 8.9, 0.28)
        add_par(tf, [("核心内容提要  ｜  Word · PPT", {"size": 9.5, "color": "6F7D96", "spc": 0.6})],
                first=True, line=1.0)
        self.notes(s, title + "。" + show_one)

    def add_summary(self, st):
        quick = [q for q in (st.get("quick_points") or []) if isinstance(q, dict)][:6]
        if not quick:
            return
        s = self.new_slide(BG_CONTENT)
        self.header(s, "核心速览", "核心要点速览")
        n = len(quick)
        area = BOTTOM - 1.80
        gap = 0.12
        rh = min(1.02, (area - gap * (n - 1)) / n)
        rh = max(0.62, rh)
        for i, q in enumerate(quick):
            y = 1.80 + i * (rh + gap)
            card(s, M, y, CW, rh)
            label = str(q.get("label") or "要点").strip()
            text = str(q.get("text") or "").strip()
            tb = txt(s, M + 0.26, y + 0.08, 0.62, rh - 0.16, anchor=MSO_ANCHOR.MIDDLE)
            add_par(tb, [("%02d" % (i + 1), {"size": 14, "color": GOLD_SOFT, "bold": True, "latin": SERIF})],
                    first=True, line=1.0)
            tb = txt(s, M + 0.92, y + 0.08, 2.05, rh - 0.16, anchor=MSO_ANCHOR.MIDDLE)
            add_par(tb, [(label, {"size": 16, "color": GOLD_BRIGHT, "bold": True})],
                    first=True, line=1.05)
            tb = txt(s, M + 3.02, y + 0.06, CW - 3.22, rh - 0.12, anchor=MSO_ANCHOR.MIDDLE)
            tsize = 13.5 if units(text) <= 72 else 12.3
            add_par(tb, [(text, {"size": tsize, "color": "C6D0E2"})], first=True, line=1.32)
        kws = st.get("keywords") or []
        self.notes(s, "关键词：" + "、".join(str(k) for k in kws))

    def add_section(self, sec, idx):
        heading = str(sec.get("heading") or "章节").strip()
        blocks = sec.get("blocks") or []
        pages = pack_blocks(blocks)
        for pi, chunk in enumerate(pages):
            s = self.new_slide(BG_CONTENT)
            title = heading + ("（续）" if pi > 0 else "")
            self.header(s, "章节 %02d" % idx if pi == 0 else "章节 %02d · 续" % idx, title)
            cur = TOP
            for bi, b in enumerate(chunk):
                if bi > 0:
                    cur += GAP
                cur = draw_block(s, b, cur)
            plain = []
            for b in blocks:
                if b.get("type") in ("p", "h", "quote"):
                    plain.append(str(b.get("text", "")))
                elif b.get("type") == "list":
                    plain.extend(str(x) for x in b.get("items", []))
            self.notes(s, heading + "：" + " ".join(plain)[:500])

    def add_closing(self, st):
        closing = st.get("closing") or {}
        s = self.new_slide(BG_CLOSING, "closing")
        tf = txt(s, M, 0.58, CW, 0.32)
        add_par(tf, [("结 语  ·  核 心 提 炼", {"size": 12, "color": GOLD, "bold": True, "spc": 2.4})],
                first=True, align=PP_ALIGN.CENTER, line=1.0)

        points = [p for p in (closing.get("points") or []) if isinstance(p, dict)][:3]
        n = len(points)
        if n == 3:
            xs = [0.8, 4.7815, 8.763]; ws = [3.77, 3.77, 3.77]
        elif n == 2:
            xs = [0.8, 6.74]; ws = [5.78, 5.78]
        elif n == 1:
            xs = [3.4]; ws = [6.53]
        else:
            xs, ws = [], []
        for i, p in enumerate(points):
            x, w = xs[i], ws[i]
            label = str(p.get("label") or "").strip()
            text = str(p.get("text") or "").strip()
            line(s, x, 1.22, 0.65, 0.035, color=GOLD)
            tb = txt(s, x, 1.36, w, 0.3)
            add_par(tb, [(label or "要点", {"size": 12.5, "color": GOLD_BRIGHT, "bold": True, "spc": 2.0})],
                    first=True, line=1.0)
            tsize = 19.5 if units(text) <= 20 else (16.5 if units(text) <= 34 else 14.5)
            tb = txt(s, x, 1.72, w, 1.15)
            add_par(tb, [(text, {"size": tsize, "color": CREAM, "bold": True})],
                    first=True, line=1.34)

        quote = str(closing.get("quote") or st.get("one_line") or st.get("title") or "").strip()
        cite = str(closing.get("cite") or "").strip()
        # choose a font size that fits inside ~1.55in
        qsize = 44
        for cand in (44, 38, 33, 28, 24, 21, 18, 15.5):
            qsize = cand
            lines = est_lines(quote, 11.2, cand)
            if lines * cand * 1.28 / 72.0 <= 1.52:
                break
        short_quote = (not self.bg_bytes) and units(quote) <= 14
        if short_quote:
            qcolor, ccolor = "16203A", "3A2B14"
        else:
            # long quotes sit wider than the sunrise glow: add a soft dark scrim and use light text
            rect(s, 0.92, 4.18, 11.49, 1.92, fill="050912", line=None, alpha=0.52, radius=0.06)
            qcolor, ccolor = CREAM, "C9A45C"
        tb = txt(s, 1.0, 4.36, 11.33, 1.56, anchor=MSO_ANCHOR.MIDDLE)
        add_par(tb, [(quote, {"size": qsize, "color": qcolor, "bold": True, "spc": 0.8})],
                first=True, align=PP_ALIGN.CENTER, line=1.22)
        if cite:
            tb = txt(s, 1.0, 5.96, 11.33, 0.34)
            add_par(tb, [("—— " + cite, {"size": 13, "color": ccolor, "bold": True, "spc": 0.8})],
                    first=True, align=PP_ALIGN.CENTER, line=1.0)
        tf = txt(s, 1.0, 6.52, 11.33, 0.3)
        add_par(tf, [("—  ✦  —", {"size": 11, "color": "2B2213"})],
                first=True, align=PP_ALIGN.CENTER, line=1.0)
        self.notes(s, "结语。" + " ".join((str(p.get("text") or "") for p in points))[:400])

    # ---------- build ----------
    def build(self, st):
        self.add_cover(st)
        self.add_summary(st)
        for i, sec in enumerate((st.get("sections") or [])[:8]):
            self.add_section(sec, i + 1)
        self.add_closing(st)
        total = len(self.prs.slides)
        for idx, tf in self.page_slots:
            try:
                p = tf.paragraphs[0]
                if p.runs:
                    p.runs[0].text = "%02d / %02d" % (idx, total)
            except Exception:
                pass
        cp = self.prs.core_properties
        cp.title = str(st.get("title") or "核心内容提要")
        cp.subject = str(st.get("subtitle") or "核心内容提要")
        cp.author = "LumenDraft"
        cp.language = "zh-CN"


def render_pptx(structure, out_path, background=None):
    deck = Deck(background=background)
    deck.build(structure)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    deck.prs.save(out_path)
    return out_path
