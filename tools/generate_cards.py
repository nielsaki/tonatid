#!/usr/bin/env python3
"""Printklare PDF'er med Tónatíð-spillekort.

Hver A4-side med forsider efterfølges af en side med de tilhørende bagsider,
spejlet, så de passer ved dobbeltsidet print (lang kant som standard).

    python3 tools/generate_cards.py                     # alle færdige kort
    python3 tools/generate_cards.py --ids 0042          # ét kort
    python3 tools/generate_cards.py --ids 0001-0024,0100
    python3 tools/generate_cards.py --new               # kort, der ikke er printet endnu
    python3 tools/generate_cards.py --new --mark-printed
    python3 tools/generate_cards.py --test-sheet        # testark (orientering + QR)
    python3 tools/generate_cards.py --test-cards        # alle kort som TESTKORT med midlertidig URL

Produktionskort kræver, at website.permanent_url er sat i config.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import math
import re
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
from core import Song, ToolError  # noqa: E402

try:
    import qrcode
    from qrcode.constants import ERROR_CORRECT_H, ERROR_CORRECT_L, ERROR_CORRECT_M, ERROR_CORRECT_Q
    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4, LETTER
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas as rl_canvas
except ImportError as exc:  # pragma: no cover
    print(f"FEJL: {exc.name} mangler. Aktivér det virtuelle miljø og kør: pip install -r requirements.txt",
          file=sys.stderr)
    sys.exit(1)

EC_LEVELS = {"L": ERROR_CORRECT_L, "M": ERROR_CORRECT_M, "Q": ERROR_CORRECT_Q, "H": ERROR_CORRECT_H}
QUIET_ZONE = 4            # moduler hvid margen rundt om QR-koden (ISO-standard)
MIN_MODULE_MM = 0.5       # mindre moduler bliver svære at scanne efter laminering
FAROESE = "áíóúýæøðÁÍÓÚÝÆØÐ"

F_TEXT, F_ITALIC, F_SEMI, F_BOLD, F_WORDMARK, F_YEAR = (
    "Tonatid-Text", "Tonatid-Italic", "Tonatid-SemiBold", "Tonatid-Bold", "Tonatid-Wordmark", "Tonatid-Year")
FONT_KEYS = {"text": F_TEXT, "text_italic": F_ITALIC, "text_semibold": F_SEMI,
             "text_bold": F_BOLD, "wordmark": F_WORDMARK, "year": F_YEAR}

# Et lille strikkemønster-motiv (inspireret af færøske bindingarmynstur).
MOTIF = ("..#..", ".#.#.", "#.#.#", ".#.#.", "..#..")


# ---------------------------------------------------------------------------
# Opsætning
# ---------------------------------------------------------------------------

def register_fonts(cfg: core.Config) -> None:
    """Registrerer og indlejrer TrueType-skrifttyperne (krav: alle færøske bogstaver)."""
    registered = set(pdfmetrics.getRegisteredFontNames())
    for key, name in FONT_KEYS.items():
        path = cfg.font_path(key)
        if not path.exists():
            raise ToolError(f"Skrifttypen {path} mangler (config.json → fonts.{key})")
        if name not in registered:
            pdfmetrics.registerFont(TTFont(name, str(path)))
        glyphs = pdfmetrics.getFont(name).face.charToGlyph
        missing = [ch for ch in FAROESE if ord(ch) not in glyphs]
        if missing:
            raise ToolError(f"Skrifttypen {path.name} mangler færøske tegn: {' '.join(missing)}")


def cap_height(font: str) -> float:
    return pdfmetrics.getFont(font).face.capHeight / 1000.0


def text_width(text: str, font: str, size: float, char_space: float = 0.0) -> float:
    return pdfmetrics.stringWidth(text, font, size) + char_space * max(0, len(text) - 1)


@dataclass
class Layout:
    page_w: float
    page_h: float
    size: float
    gap: float
    cols: int
    rows: int
    x0: float
    y0: float
    margin: float
    duplex: str
    back_dx: float
    back_dy: float

    @property
    def per_sheet(self) -> int:
        return self.cols * self.rows

    @property
    def grid_w(self) -> float:
        return self.cols * self.size + (self.cols - 1) * self.gap

    @property
    def grid_h(self) -> float:
        return self.rows * self.size + (self.rows - 1) * self.gap

    def front_xy(self, col: int, row: int) -> tuple[float, float]:
        """Nederste venstre hjørne af kortet i kolonne col, række row (række 0 = øverst)."""
        return (self.x0 + col * (self.size + self.gap),
                self.y0 + (self.rows - 1 - row) * (self.size + self.gap))

    def back_slot(self, col: int, row: int) -> tuple[int, int]:
        """Hvor bagsiden af kortet på forsidens plads (col, row) skal stå på bagsidens side."""
        if self.duplex == "short-edge":
            return col, self.rows - 1 - row
        return self.cols - 1 - col, row

    def back_xy(self, col: int, row: int) -> tuple[float, float]:
        x, y = self.front_xy(*self.back_slot(col, row))
        return x + self.back_dx, y + self.back_dy


def compute_layout(cfg: core.Config) -> Layout:
    pr, card = cfg["print"], cfg["card"]
    paper = str(pr.get("paper", "A4")).upper()
    if paper not in ("A4", "LETTER"):
        raise ToolError("print.paper skal være A4 eller Letter")
    page_w, page_h = A4 if paper == "A4" else LETTER
    size = float(card["size_mm"]) * mm
    gap = float(pr["gap_mm"]) * mm
    margin = float(pr["printer_margin_mm"]) * mm
    bleed = max(float(card.get("front_bleed_mm", 0)), float(card.get("back_bleed_mm", 0))) * mm
    footer = 5 * mm
    if size < 30 * mm:
        raise ToolError("card.size_mm skal være mindst 30 mm (QR-koden skal kunne scannes)")
    max_cols = math.floor((page_w - 2 * margin - 2 * bleed + gap) / (size + gap))
    max_rows = math.floor((page_h - 2 * margin - 2 * bleed - 2 * footer + gap) / (size + gap))

    def pick(value, maximum, name):
        if value in (None, "", "auto"):
            return maximum
        value = int(value)
        if value > maximum:
            raise ToolError(f"print.{name} = {value}, men der er kun plads til {maximum} med de valgte mål")
        return value

    cols, rows = pick(pr.get("columns"), max_cols, "columns"), pick(pr.get("rows"), max_rows, "rows")
    if cols < 1 or rows < 1:
        raise ToolError("Kortene kan ikke være på papiret – gør kortene, mellemrummet eller margenen mindre")
    offset = pr.get("back_offset_mm") or [0, 0]
    layout = Layout(page_w, page_h, size, gap, cols, rows, 0, 0, margin, pr["duplex"],
                    float(offset[0]) * mm, float(offset[1]) * mm)
    layout.x0 = (page_w - layout.grid_w) / 2  # centreret → spejlingen passer
    layout.y0 = (page_h - layout.grid_h) / 2
    return layout


class Palette:
    def __init__(self, cfg: core.Config):
        for key, value in cfg["colors"].items():
            if not key.startswith("_"):
                setattr(self, key, HexColor(value))


@dataclass
class Context:
    cfg: core.Config
    layout: Layout
    palette: Palette
    k: float            # skalering i forhold til et 60 mm-kort
    safe: float
    qr_size: float
    ec: int
    name: str
    front_bleed: float
    back_bleed: float

    @classmethod
    def create(cls, cfg: core.Config) -> "Context":
        register_fonts(cfg)
        layout = compute_layout(cfg)
        card = cfg["card"]
        return cls(cfg=cfg, layout=layout, palette=Palette(cfg), k=layout.size / (60 * mm),
                   safe=float(card["safe_margin_mm"]) * mm, qr_size=float(card["qr_size_mm"]) * mm,
                   ec=EC_LEVELS[str(card.get("qr_error_correction", "Q")).upper()],
                   name=cfg["game"]["name"], front_bleed=float(card.get("front_bleed_mm", 0)) * mm,
                   back_bleed=float(card.get("back_bleed_mm", 0)) * mm)


# ---------------------------------------------------------------------------
# Tekst
# ---------------------------------------------------------------------------

def wrap(text: str, font: str, size: float, width: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        while pdfmetrics.stringWidth(word, font, size) > width and len(word) > 1:
            cut = len(word) - 1
            while cut > 1 and pdfmetrics.stringWidth(word[:cut] + "-", font, size) > width:
                cut -= 1
            if current:
                lines.append(current)
                current = ""
            lines.append(word[:cut] + "-")
            word = word[cut:]
        trial = f"{current} {word}" if current else word
        if pdfmetrics.stringWidth(trial, font, size) <= width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def balanced_wrap(text: str, font: str, size: float, width: float) -> list[str]:
    """Samme antal linjer som wrap(), men så lige lange som muligt."""
    lines = wrap(text, font, size, width)
    if len(lines) < 2:
        return lines
    lo, hi = width * 0.4, width
    for _ in range(14):
        mid = (lo + hi) / 2
        if len(wrap(text, font, size, mid)) == len(lines):
            hi = mid
        else:
            lo = mid
    return wrap(text, font, size, hi)


def fit_text(text: str, font: str, max_size: float, min_size: float, width: float,
             max_lines: int, max_height: float, leading: float = 1.16) -> tuple[float, list[str], bool]:
    """Største skriftstørrelse, hvor teksten kan være. (størrelse, linjer, forkortet?)"""
    size = max_size
    while size >= min_size - 1e-9:
        lines = balanced_wrap(text, font, size, width)
        if len(lines) <= max_lines and len(lines) * size * leading <= max_height + 0.01:
            return size, lines, False
        size -= 0.25
    size = min_size
    lines = wrap(text, font, size, width)
    allowed = max(1, min(max_lines, int((max_height + 0.01) // (size * leading))))
    if len(lines) <= allowed:
        return size, lines, False
    lines = lines[:allowed]
    last = lines[-1].rstrip("-")
    while last and pdfmetrics.stringWidth(last + "…", font, size) > width:
        last = last[:-1]
    lines[-1] = last.rstrip() + "…"
    return size, lines, True


def draw_lines(c, lines, font, size, cx, top, leading, color) -> None:
    """Tegner centrerede linjer; hver linje centreres lodret i sin linjeboks."""
    c.setFont(font, size)
    c.setFillColor(color)
    box = size * leading
    for i, line in enumerate(lines):
        baseline = top - box * (i + 0.5) - cap_height(font) * size / 2
        c.drawCentredString(cx, baseline, line)


def draw_spaced(c, text, font, size, x, baseline, char_space, color) -> None:
    # Tegnafstand (Tc) er en del af PDF'ens grafiktilstand – gem/gendan, så den ikke smitter af.
    c.saveState()
    t = c.beginText()
    t.setFont(font, size)
    t.setCharSpace(char_space)
    t.setFillColor(color)
    t.setTextOrigin(x, baseline)
    t.textOut(text)
    c.drawText(t)
    c.restoreState()


# ---------------------------------------------------------------------------
# Grafik
# ---------------------------------------------------------------------------

def draw_mark(c, x, y, height, bar_color, line_color) -> float:
    """Logo-mærket (samme geometri som hjemmesidens SVG). Returnerer bredden."""
    g = core.mark_geometry(height)
    c.setFillColor(bar_color)
    for bx, by, bw, bh in g["bars"]:
        c.roundRect(x + bx, y + by, bw, bh, radius=bw / 2, stroke=0, fill=1)
    lx, ly, lw, lh = g["line"]
    c.setFillColor(line_color)
    c.roundRect(x + lx, y + ly, lw, lh, radius=lh / 2, stroke=0, fill=1)
    return g["width"]


def draw_motif(c, cx, cy, px, color) -> None:
    c.setFillColor(color)
    n = len(MOTIF)
    for r, row in enumerate(MOTIF):
        for col, ch in enumerate(row):
            if ch == "#":
                c.rect(cx + (col - n / 2) * px, cy + (n / 2 - r - 1) * px, px, px, stroke=0, fill=1)


def qr_matrix(data: str, ec: int) -> tuple[list[list[bool]], int]:
    qr = qrcode.QRCode(error_correction=ec, border=0, box_size=1)
    qr.add_data(data)
    qr.make(fit=True)
    return qr.get_matrix(), qr.version


def draw_qr(c, x, y, size, matrix, color) -> float:
    """QR-koden som vektorgrafik (skarp i enhver opløsning). Returnerer modulstørrelsen."""
    n = len(matrix)
    module = size / (n + 2 * QUIET_ZONE)
    c.setFillColor(color)
    for r, row in enumerate(matrix):
        start = None
        for col in range(n + 1):
            on = col < n and row[col]
            if on and start is None:
                start = col
            elif not on and start is not None:
                c.rect(x + (QUIET_ZONE + start) * module, y + size - (QUIET_ZONE + r + 1) * module,
                       (col - start) * module, module * 1.02, stroke=0, fill=1)
                start = None
    return module


def draw_test_ribbon(c, x, y, ctx: Context, label="TEST", corner="top") -> None:
    """Rødt TEST-bånd over kortets øverste (forside) eller nederste (bagside) højre hjørne."""
    S, k, P = ctx.layout.size, ctx.k, ctx.palette
    c.saveState()
    path = c.beginPath()
    path.rect(x, y, S, S)
    c.clipPath(path, stroke=0, fill=0)
    if corner == "top":
        c.translate(x + S - 7 * mm * k, y + S - 7 * mm * k)
        c.rotate(-45)
    else:
        c.translate(x + S - 7 * mm * k, y + 7 * mm * k)
        c.rotate(45)
    h = 5 * mm * k
    c.setFillColor(P.red)
    c.rect(-15 * mm * k, -h / 2, 30 * mm * k, h, stroke=0, fill=1)
    c.setFillColor(P.white)
    c.setFont(F_BOLD, 7 * k)
    c.drawCentredString(0, -cap_height(F_BOLD) * 7 * k / 2, label)
    c.restoreState()


# ---------------------------------------------------------------------------
# Kortets to sider
# ---------------------------------------------------------------------------

def draw_front(c, x, y, card_id: str, url: str, ctx: Context, test: bool, stats: dict) -> None:
    S, k, P, safe = ctx.layout.size, ctx.k, ctx.palette, ctx.safe
    b = ctx.front_bleed
    c.setFillColor(P.navy)
    c.rect(x - b, y - b, S + 2 * b, S + 2 * b, stroke=0, fill=1)

    # Logo: mærke + navn, øverst i midten
    name = ctx.name.upper()
    wm_size = 10.5 * k
    wm_space = 0.16 * wm_size
    wm_cap = cap_height(F_WORDMARK) * wm_size
    mark_h = wm_cap * 1.38
    geo = core.mark_geometry(mark_h)
    lift = geo["line"][3] + mark_h * 0.11   # søjlerne står på grundlinjen, tidslinjen under
    gap = 1.7 * mm * k
    total = geo["width"] + gap + text_width(name, F_WORDMARK, wm_size, wm_space)
    left = x + (S - total) / 2
    baseline = y + S - safe - wm_cap - 0.26 * wm_size  # plads til accenterne over Ó og Í
    draw_mark(c, left, baseline - lift, mark_h, P.cream, P.red)
    draw_spaced(c, name, F_WORDMARK, wm_size, left + geo["width"] + gap, baseline, wm_space, P.cream)

    # Kortnummer nederst, med to små strikkemotiver
    num_size = 9.5 * k
    num_space = 0.14 * num_size
    num_text = f"TEST {card_id}" if test else card_id
    num_w = text_width(num_text, F_SEMI, num_size, num_space)
    num_base = y + safe + 0.2 * mm * k
    draw_spaced(c, num_text, F_SEMI, num_size, x + (S - num_w) / 2, num_base, num_space,
                P.red if test else P.cream)
    px = 0.3 * mm * k
    mid = num_base + cap_height(F_SEMI) * num_size / 2
    for side in (-1, 1):
        draw_motif(c, x + S / 2 + side * (num_w / 2 + 3.2 * mm * k), mid, px, P.red)

    # QR-flade i midten
    top_limit = baseline - lift - 2.6 * mm * k
    bottom_limit = num_base + cap_height(F_SEMI) * num_size + 2.6 * mm * k
    available = top_limit - bottom_limit
    qr_size = min(ctx.qr_size, available, S - 2 * safe)
    if qr_size < ctx.qr_size - 0.01:
        stats["qr_shrunk"] = qr_size
    qx = x + (S - qr_size) / 2
    qy = bottom_limit + (available - qr_size) / 2
    c.setFillColor(P.white)
    c.roundRect(qx, qy, qr_size, qr_size, radius=1.6 * mm * k, stroke=0, fill=1)
    matrix, version = qr_matrix(url, ctx.ec)
    module = draw_qr(c, qx, qy, qr_size, matrix, P.navy)
    stats["qr_version"] = max(stats.get("qr_version", 0), version)
    stats["module_mm"] = min(stats.get("module_mm", 99), module / mm)
    if test:
        draw_test_ribbon(c, x, y, ctx)


def draw_back(c, x, y, song: Song, ctx: Context, test: bool, stats: dict) -> None:
    S, k, P, safe = ctx.layout.size, ctx.k, ctx.palette, ctx.safe
    b = ctx.back_bleed
    c.setFillColor(P.cream)
    c.rect(x - b, y - b, S + 2 * b, S + 2 * b, stroke=0, fill=1)
    cx = x + S / 2
    inner = S - 2 * safe

    if test:  # svagt vandmærke bag teksten
        c.saveState()
        c.setFillColor(P.red)
        c.setFillAlpha(0.10)
        c.translate(cx, y + S / 2)
        c.rotate(35)
        c.setFont(F_WORDMARK, 13 * k)
        c.drawCentredString(0, -4.5 * k, "TESTKORT")
        c.restoreState()

    # Kortnummer nederst
    num_size = 6.8 * k
    num_space = 0.12 * num_size
    num_text = song.id or ""
    num_w = text_width(num_text, F_SEMI, num_size, num_space)
    num_base = y + 3.9 * mm * k
    draw_spaced(c, num_text, F_SEMI, num_size, cx - num_w / 2, num_base, num_space, P.muted)
    mid = num_base + cap_height(F_SEMI) * num_size / 2
    for side in (-1, 1):
        draw_motif(c, cx + side * (num_w / 2 + 2.6 * mm * k), mid, 0.24 * mm * k, P.red)

    # Årstallet – det største element
    year = str(song.year) if song.year else "?"  # '?' kun i demoen (rigtig sang uden årstal)
    year_size = min(62 * k, 62 * k * (0.74 * S) / text_width(year, F_YEAR, 62 * k))
    year_base = y + S * 0.405
    year_top = year_base + cap_height(F_YEAR) * year_size
    c.setFillColor(P.navy)
    c.setFont(F_YEAR, year_size)
    c.drawCentredString(cx, year_base, year)

    # Rød tidslinje under årstallet
    line_y = year_base - 3.3 * mm * k
    line_h = 0.6 * mm * k
    c.setFillColor(P.red)
    c.roundRect(cx - 5 * mm * k, line_y, 10 * mm * k, line_h, radius=line_h / 2, stroke=0, fill=1)

    # Titel under tidslinjen
    t_top = line_y - 1.8 * mm * k
    t_bottom = num_base + cap_height(F_SEMI) * num_size + 2.0 * mm * k
    size, lines, cut = fit_text(song.title or "", F_ITALIC, 10 * k, 6.2 * k, inner, 3, t_top - t_bottom)
    draw_lines(c, lines, F_ITALIC, size, cx, t_top, 1.16, P.navy)
    if cut:
        stats.setdefault("truncated", []).append(f"{song.id} titel: {song.title}")

    # Kunstner øverst, centreret i feltet over årstallet
    a_top = y + S - safe
    a_bottom = year_top + 2.4 * mm * k
    size, lines, cut = fit_text(song.artist or "", F_BOLD, 11.5 * k, 6.5 * k, inner, 3, a_top - a_bottom)
    block = len(lines) * size * 1.16
    draw_lines(c, lines, F_BOLD, size, cx, a_bottom + (a_top - a_bottom + block) / 2, 1.16, P.navy)
    if cut:
        stats.setdefault("truncated", []).append(f"{song.id} kunstner: {song.artist}")
    if test:
        draw_test_ribbon(c, x, y, ctx, corner="bottom")


# ---------------------------------------------------------------------------
# Sider
# ---------------------------------------------------------------------------

def draw_cut_guides(c, ctx: Context) -> None:
    mode = ctx.cfg["print"].get("cut_guides", "lines")
    if mode not in ("lines", "marks"):
        return
    L = ctx.layout
    S, g = L.size, L.gap
    xs = sorted({L.x0 + i * (S + g) for i in range(L.cols)} | {L.x0 + i * (S + g) + S for i in range(L.cols)})
    ys = sorted({L.y0 + i * (S + g) for i in range(L.rows)} | {L.y0 + i * (S + g) + S for i in range(L.rows)})
    ext_x = max(0.0, min(9 * mm, L.x0 - L.margin - 0.5 * mm))
    ext_y = max(0.0, min(9 * mm, L.y0 - L.margin - 6 * mm))
    c.setStrokeColor(ctx.palette.cut_line)
    c.setLineWidth(0.3)
    gx0, gx1, gy0, gy1 = L.x0, L.x0 + L.grid_w, L.y0, L.y0 + L.grid_h
    if mode == "lines":
        for x in xs:
            c.line(x, gy0 - ext_y, x, gy1 + ext_y)
        for y in ys:
            c.line(gx0 - ext_x, y, gx1 + ext_x, y)
    else:
        off = 1.5 * mm
        for x in xs:
            c.line(x, gy1 + off, x, gy1 + max(off, ext_y))
            c.line(x, gy0 - off, x, gy0 - max(off, ext_y))
        for y in ys:
            c.line(gx0 - off, y, gx0 - max(off, ext_x), y)
            c.line(gx1 + off, y, gx1 + max(off, ext_x), y)


def draw_footer(c, ctx: Context, text: str, color=None) -> None:
    L = ctx.layout
    size = 6.5
    while size > 4 and pdfmetrics.stringWidth(text, F_TEXT, size) > L.page_w - 2 * L.margin - 4 * mm:
        size -= 0.25
    c.setFont(F_TEXT, size)
    c.setFillColor(color or ctx.palette.muted)
    c.drawCentredString(L.page_w / 2, L.margin + 1.5 * mm, text)


def duplex_label(ctx: Context) -> str:
    return "lang kant" if ctx.layout.duplex == "long-edge" else "kort kant"


def draw_card_sheets(c, songs: list[Song], ctx: Context, base: str, test: bool, stats: dict,
                     label: str = "") -> int:
    """Tegner forside-/bagsidepar for alle sange. Returnerer antal ark."""
    L = ctx.layout
    sheets = [songs[i:i + L.per_sheet] for i in range(0, len(songs), L.per_sheet)]
    for no, sheet in enumerate(sheets, start=1):
        ids = f"{sheet[0].id}–{sheet[-1].id}" if len(sheet) > 1 else sheet[0].id
        tag = "TESTKORT – IKKE TIL PRODUKTION · " if test else ""
        draw_cut_guides(c, ctx)
        for i, song in enumerate(sheet):
            x, y = L.front_xy(i % L.cols, i // L.cols)
            draw_front(c, x, y, song.id, core.card_url(base, song.id), ctx, test, stats)
        draw_footer(c, ctx, f"{tag}{ctx.name} · {label}Forsider · ark {no}/{len(sheets)} · kort {ids} · "
                            f"print 100 % (faktisk størrelse), tosidet: {duplex_label(ctx)} · QR: {base}",
                    ctx.palette.red if test else None)
        c.showPage()
        for i, song in enumerate(sheet):
            x, y = L.back_xy(i % L.cols, i // L.cols)
            draw_back(c, x, y, song, ctx, test, stats)
        draw_footer(c, ctx, f"{tag}{ctx.name} · {label}Bagsider · ark {no}/{len(sheets)} · kort {ids}",
                    ctx.palette.red if test else None)
        c.showPage()
    return len(sheets)


def new_canvas(path: Path, ctx: Context, title: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    c = rl_canvas.Canvas(str(path), pagesize=(ctx.layout.page_w, ctx.layout.page_h))
    c.setTitle(title)
    c.setAuthor(ctx.name)
    c.setSubject(f"{ctx.name} – spillekort")
    c.setCreator("Tónatíð tools/generate_cards.py")
    return c


def render_cards(path: Path, songs: list[Song], ctx: Context, base: str, test: bool = False) -> dict:
    stats: dict = {}
    c = new_canvas(path, ctx, f"{ctx.name} – {'TESTKORT' if test else 'spillekort'}")
    stats["sheets"] = draw_card_sheets(c, songs, ctx, base, test, stats)
    c.save()
    stats["cards"] = len(songs)
    stats["pages"] = stats["sheets"] * 2
    return stats


def sample_songs() -> list[Song]:
    """Syntetiske, tydeligt markerede testsange til testarket."""
    data = [
        ("TEST Listafólk", "Testsangur", 1968),
        ("TEST Bólkurin Ð", "Ein heldur langur testtitul við ð, ø, æ, á, í, ó, ú og ý", 1974),
        ("TEST Kórið í Ørindavík og Hljómsveitin Ýlur", "Stuttur", 1983),
        ("TEST Æ", "Testsangur um tíðina", 1991),
        ("TEST Sólo", "Ófatiliga langur testtitul, sum skal síggja, hvussu tekstur verður styttur, "
                      "tá ið hann als ikki kann vera á kortinum", 1999),
        ("TEST Úlvur", "Testsangur (live)", 2004),
        ("TEST Duo", "Á", 2012),
        ("TEST Tríó", "Heiðin og havið", 2017),
        ("TEST Nýggj", "Testsangur 2020", 2021),
        ("TEST Gomul", "Ljóð", 1955),
        ("TEST Bólkur 11", "Testsangur 11", 1987),
        ("TEST Bólkur 12", "Testsangur 12", 2026),
    ]
    return [Song(row=0, id=f"{i:04d}", artist=a, title=t, year=y) for i, (a, t, y) in enumerate(data, start=1)]


def render_test_sheet(path: Path, ctx: Context, base: str) -> dict:
    """Side 1–2: orientering og forskydning ved dobbeltsidet print. Side 3–4: testkort med QR."""
    L, P = ctx.layout, ctx.palette
    c = new_canvas(path, ctx, f"{ctx.name} – testark")
    S = L.size

    def slot_label(col, row):
        return f"{chr(65 + col)}{row + 1}"

    def header(lines):
        c.setFillColor(P.red)
        c.setFont(F_BOLD, 9)
        top = L.page_h - L.margin - 4 * mm
        c.drawCentredString(L.page_w / 2, top, lines[0])
        c.setFont(F_TEXT, 7.5)
        c.setFillColor(P.navy)
        for i, line in enumerate(lines[1:], start=1):
            c.drawCentredString(L.page_w / 2, top - i * 3.6 * mm, line)

    def crosshair(cx, cy, ticks):
        c.setStrokeColor(P.red)
        c.setLineWidth(0.4)
        r = 7 * mm
        c.line(cx - r, cy, cx + r, cy)
        c.line(cx, cy - r, cx, cy + r)
        if ticks:  # millimeter-skala til at måle forskydning
            c.setLineWidth(0.25)
            for i in range(-6, 7):
                t = (1.6 if i % 5 == 0 else 0.8) * mm
                c.line(cx + i * mm, cy - t, cx + i * mm, cy + t)
                c.line(cx - t, cy + i * mm, cx + t, cy + i * mm)

    def slot(x, y, label, side, ticks):
        c.setStrokeColor(P.navy)
        c.setLineWidth(0.6)
        c.rect(x, y, S, S, stroke=1, fill=0)
        c.setFillColor(P.navy)
        c.setFont(F_BOLD, 20 * ctx.k)
        c.drawCentredString(x + S / 2, y + S * 0.70, label)
        c.setFont(F_SEMI, 7 * ctx.k)
        c.drawCentredString(x + S / 2, y + S * 0.62, side)
        c.drawCentredString(x + S / 2, y + S * 0.15, "↑ OP")
        crosshair(x + S / 2, y + S * 0.38, ticks)

    def ruler():
        y = L.y0 - 7 * mm
        x0 = (L.page_w - 100 * mm) / 2
        c.setStrokeColor(P.navy)
        c.setLineWidth(0.4)
        c.line(x0, y, x0 + 100 * mm, y)
        for i in range(0, 101, 5):
            t = (2 if i % 10 == 0 else 1) * mm
            c.line(x0 + i * mm, y, x0 + i * mm, y + t)
        c.setFont(F_TEXT, 6.5)
        c.setFillColor(P.navy)
        c.drawCentredString(L.page_w / 2, y - 3 * mm,
                            "Denne streg skal måle præcis 100 mm. Ellers skalerer printeren – vælg 100 % / faktisk størrelse.")

    draw_cut_guides(c, ctx)
    for row in range(L.rows):
        for col in range(L.cols):
            x, y = L.front_xy(col, row)
            slot(x, y, slot_label(col, row), "FORSIDE", False)
    header([f"{ctx.name} · TESTARK · side 1 af 4 (forsider)",
            f"Print side 1–2 tosidet, vend på {duplex_label(ctx)}, 100 % / faktisk størrelse, A4.",
            "Hold derefter arket op mod lyset: hvert felt skal have samme bogstav/tal på bagsiden, og krydsene skal dække hinanden."])
    ruler()
    draw_footer(c, ctx, f"TESTARK · {ctx.name} · forsider · duplex: {duplex_label(ctx)}", P.red)
    c.showPage()

    for row in range(L.rows):
        for col in range(L.cols):
            x, y = L.back_xy(col, row)
            slot(x, y, slot_label(col, row), "BAGSIDE", True)
    header([f"{ctx.name} · TESTARK · side 2 af 4 (bagsider)",
            "Står A1 bag A1 osv.? Hvis bagsiden står på hovedet eller byttet om, så skift mellem lang og kort kant i printerdialogen",
            "(eller print.duplex i config.json). Mål forskydningen på mm-skalaen og skriv den i print.back_offset_mm."])
    draw_footer(c, ctx, f"TESTARK · {ctx.name} · bagsider · back_offset_mm = {ctx.cfg['print'].get('back_offset_mm')}",
                P.red)
    c.showPage()

    stats: dict = {}
    songs = sample_songs()[: L.per_sheet]
    draw_card_sheets(c, songs, ctx, base, True, stats, label="Testark side 3–4 · ")
    c.save()
    stats.update({"pages": 4, "cards": len(songs), "sheets": 2})
    return stats


# ---------------------------------------------------------------------------
# Kommandolinje
# ---------------------------------------------------------------------------

def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", core.fold(text)).strip("-") or "kort"


def select_songs(val: core.Validation, args, cfg: core.Config) -> tuple[list[Song], list[str], str]:
    """Returnerer (sange, beskeder, filnavnsdel)."""
    complete = {s.id: s for s in val.complete}
    messages: list[str] = []
    if args.ids:
        wanted = core.parse_id_selection(args.ids, cfg.digits)
        by_id = {s.id: s for s in val.songs if s.id}
        songs = []
        for card_id in wanted:
            if card_id in complete:
                songs.append(complete[card_id])
            elif card_id in by_id:
                messages.append(f"{card_id} springes over – ufuldstændig: {'; '.join(by_id[card_id].errors)}")
            elif len(wanted) <= 50:
                messages.append(f"{card_id} findes ikke i songs.xlsx")
        missing = [i for i in wanted if i not in by_id]
        if len(wanted) > 50 and missing:
            messages.append(f"{len(missing)} af de valgte numre findes ikke (fx {missing[0]})")
        part = wanted[0] if len(wanted) == 1 else f"{wanted[0]}-{wanted[-1]}"
        return songs, messages, f"kort-{part}"
    if args.new:
        printed = core.PrintedRegister(cfg.path("printed_registry"))
        songs = [s for s in complete.values() if not printed.is_printed(s.id)]
        return songs, messages, f"kort-nye-{dt.date.today().isoformat()}"
    return list(complete.values()), messages, "kort-alle"


def production_base(cfg: core.Config) -> str:
    url = cfg["website"].get("permanent_url") or ""
    problems = core.permanent_url_problems(url)
    if problems:
        raise ToolError(
            "Produktionskort kan ikke laves endnu: " + "; ".join(problems) + ".\n"
            "Sæt website.permanent_url i config.json til hjemmesidens endelige adresse, fx\n"
            "  https://<github-brugernavn>.github.io/tonatid/   eller   https://jeres-domæne.fo/\n"
            "Til afprøvning: tilføj --test-cards (midlertidig adresse, kortene mærkes TEST) eller brug --test-sheet.")
    return core.base_url(url)


def test_sheet_base(cfg: core.Config, override: str | None) -> str:
    """Testarket bruger --url, ellers test_url, ellers den permanente adresse, ellers netværksadressen."""
    if override:
        return core.base_url(override)
    if cfg["website"].get("test_url"):
        return core.test_url(cfg)
    permanent = cfg["website"].get("permanent_url") or ""
    if not core.permanent_url_problems(permanent):
        return core.base_url(permanent)
    return core.test_url(cfg)


def print_stats(path: Path, stats: dict, ctx: Context) -> None:
    L = ctx.layout
    print(f"   {path}")
    print(f"   {stats['cards']} kort på {stats['sheets']} ark ({stats['pages']} sider), "
          f"{L.cols}×{L.rows} = {L.per_sheet} pr. ark à {L.size / mm:.0f} mm, duplex: {duplex_label(ctx)}")
    if "module_mm" in stats:
        print(f"   QR: version {stats['qr_version']}, modul {stats['module_mm']:.2f} mm "
              f"(fejlkorrektion {str(ctx.cfg['card'].get('qr_error_correction', 'Q')).upper()})")
        if stats["module_mm"] < MIN_MODULE_MM:
            print(f"   ADVARSEL: QR-modulerne er under {MIN_MODULE_MM} mm – gør card.qr_size_mm større "
                  "eller brug en kortere adresse.")
    if "qr_shrunk" in stats:
        print(f"   OBS: QR-fladen blev gjort mindre ({stats['qr_shrunk'] / mm:.1f} mm) for at være på kortet.")
    for line in stats.get("truncated", []):
        print(f"   OBS: teksten blev forkortet med … ({line})")


def make_cards(cfg: core.Config, val: core.Validation, args, quiet: bool = False) -> Path | None:
    """Laver én PDF ud fra argumenterne. Bruges også af build.py."""
    ctx = Context.create(cfg)
    out_dir = cfg.path("print_dir")
    prefix = slug(ctx.name)
    if args.test_sheet:
        base = test_sheet_base(cfg, args.url)
        path = Path(args.out) if args.out else out_dir / f"{prefix}-testark.pdf"
        stats = render_test_sheet(path, ctx, base)
        print_stats(path, stats, ctx)
        print(f"   QR-koderne på testkortene peger på {base}?id=0001 … (mærket TEST)")
        return path
    if not val.ok:
        raise ToolError("Der er fejl i databasen, som skal rettes først:\n  - " + "\n  - ".join(val.fatal))
    test = bool(args.test_cards)
    if test and getattr(args, "mark_printed", False):
        raise ToolError("--mark-printed kan ikke bruges med testkort")
    base = core.test_url(cfg, args.url) if test else production_base(cfg)
    songs, messages, part = select_songs(val, args, cfg)
    for m in messages:
        print(f"   {m}")
    if not songs:
        print("   Ingen kort at generere.")
        return None
    songs.sort(key=lambda s: int(s.id))
    name = f"{'TEST-' if test else ''}{prefix}-{part}.pdf"
    path = Path(args.out) if args.out else out_dir / name
    stats = render_cards(path, songs, ctx, base, test=test)
    print_stats(path, stats, ctx)
    if test:
        print(f"   TESTKORT – QR-koderne peger på den midlertidige adresse {base}")
    if getattr(args, "mark_printed", False):
        printed = core.PrintedRegister(cfg.path("printed_registry"))
        printed.mark([s.id for s in songs], base)
        printed.save()
        snapshot = core.Snapshot(cfg.path("snapshot"))
        snapshot.update_print(songs)
        snapshot.save()
        print(f"   {len(songs)} kort er markeret som printet i {cfg.path('printed_registry')}")
    return path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generér printklare PDF'er med spillekort.")
    sel = ap.add_mutually_exclusive_group()
    sel.add_argument("--all", action="store_true", help="alle færdige kort (standard)")
    sel.add_argument("--ids", help="enkelte kort og intervaller, fx 0042 eller 0001-0024,0100")
    sel.add_argument("--new", action="store_true", help="kun kort, der ikke er markeret som printet")
    sel.add_argument("--test-sheet", action="store_true", help="testark: dobbeltsidet orientering + QR-test")
    sel.add_argument("--unmark-printed", metavar="IDS", help="fjern printet-markering, fx 0010-0020")
    ap.add_argument("--test-cards", action="store_true",
                    help="testkort: midlertidig adresse og tydelig TEST-mærkning (kræver ikke permanent_url)")
    ap.add_argument("--url", help="midlertidig adresse til testkort/testark, fx http://192.168.1.20:8000/")
    ap.add_argument("--mark-printed", action="store_true", help="markér kortene i PDF'en som printet")
    ap.add_argument("--out", help="filnavn for PDF'en (standard: print/…)")
    ap.add_argument("--config", help="sti til config.json (standard: projektets)")
    args = ap.parse_args(argv)
    cfg = core.load_config(args.config)

    if args.unmark_printed:
        printed = core.PrintedRegister(cfg.path("printed_registry"))
        removed = printed.unmark(core.parse_id_selection(args.unmark_printed, cfg.digits))
        printed.save()
        print(f"Fjernede printet-markering fra {len(removed)} kort.")
        return 0
    val = core.Validation(songs=[]) if args.test_sheet else core.load_and_validate(cfg)
    print("Spillekort")
    make_cards(cfg, val, args)
    return 0


if __name__ == "__main__":
    core.cli(main)
