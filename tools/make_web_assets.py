#!/usr/bin/env python3
"""Laver hjemmesidens statiske grafik ud fra skrifttyperne og config.json.

    pip install -r requirements-dev.txt
    python3 tools/make_web_assets.py

Skriver til docs/assets/:
  fonts/*.woff2         små web-skrifttyper (kun latinske tegn inkl. alle færøske)
  logo.svg              logo (mærke + navn som kurver) til lyse baggrunde
  logo-light.svg        samme til mørke baggrunde
  apple-touch-icon.png  ikon til iPhone-hjemmeskærm

Kør kun igen, hvis navn, farver eller skrifttyper ændres. Resultatet ligger i git.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

try:
    from fontTools import subset
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.pens.transformPen import TransformPen
    from fontTools.ttLib import TTFont
    from PIL import Image, ImageDraw
except ImportError as exc:
    print(f"FEJL: {exc.name} mangler. Kør: pip install -r requirements-dev.txt", file=sys.stderr)
    sys.exit(1)

UNICODES = ("U+0020-007E,U+00A0-00FF,U+2013-2014,U+2018-201E,U+2022,U+2026,U+2191-2193,U+00B7")
WEB_FONTS = {"text": "FiraSans-Regular", "text_bold": "FiraSans-Bold", "wordmark": "FiraSans-ExtraBold",
             "year": "DMSerifDisplay-Regular"}


def make_woff2(src: Path, dst: Path) -> int:
    dst.parent.mkdir(parents=True, exist_ok=True)
    opts = subset.Options()
    opts.flavor = "woff2"
    opts.layout_features = ["kern", "liga", "calt", "ccmp", "locl", "mark", "mkmk"]
    opts.name_IDs = ["*"]
    font = TTFont(str(src))
    sub = subset.Subsetter(opts)
    sub.populate(unicodes=subset.parse_unicodes(UNICODES))
    sub.subset(font)
    font.flavor = "woff2"
    font.save(str(dst))
    return dst.stat().st_size


def wordmark_paths(font_path: Path, text: str, size: float, tracking: float) -> tuple[str, float, float]:
    """Teksten som SVG-kurver. Returnerer (path-data, bredde, versalhøjde)."""
    font = TTFont(str(font_path))
    upm = font["head"].unitsPerEm
    scale = size / upm
    cmap = font.getBestCmap()
    glyphs = font.getGlyphSet()
    hmtx = font["hmtx"]
    cap = getattr(font["OS/2"], "sCapHeight", 0) or upm * 0.7
    x = 0.0
    paths = []
    for ch in text:
        name = cmap.get(ord(ch))
        if name is None:
            raise SystemExit(f"Skrifttypen mangler tegnet {ch!r}")
        pen = SVGPathPen(glyphs)
        # flip y (SVG peger nedad) og placér grundlinjen ved y = versalhøjden
        glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, x, cap * scale)))
        paths.append(pen.getCommands())
        x += hmtx[name][0] * scale + tracking
    return " ".join(paths), x - tracking, cap * scale


def logo_svg(cfg: core.Config, bar: str, line: str, text_color: str) -> str:
    name = cfg["game"]["name"].upper()
    size = 100.0
    d, text_w, cap = wordmark_paths(cfg.font_path("wordmark"), name, size, tracking=size * 0.16)
    mark_h = cap * 1.38
    g = core.mark_geometry(mark_h)
    lift = g["line"][3] + mark_h * 0.11
    gap = size * 0.45
    pad = 8
    top_extra = size * 0.30  # plads til accenterne
    height = top_extra + cap + lift + pad * 2
    width = g["width"] + gap + text_w + pad * 2
    base_y = pad + top_extra + cap  # grundlinje i SVG-koordinater
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.1f} {height:.1f}" '
             f'role="img" aria-label="{cfg["game"]["name"]}">']
    for bx, by, bw, bh in g["bars"]:
        y = base_y + lift - by - bh
        parts.append(f'<rect x="{pad + bx:.1f}" y="{y:.1f}" width="{bw:.1f}" height="{bh:.1f}" '
                     f'rx="{bw / 2:.1f}" fill="{bar}"/>')
    lx, ly, lw, lh = g["line"]
    parts.append(f'<rect x="{pad:.1f}" y="{base_y + lift - lh:.1f}" width="{lw:.1f}" height="{lh:.1f}" '
                 f'rx="{lh / 2:.1f}" fill="{line}"/>')
    tx = pad + g["width"] + gap
    parts.append(f'<path transform="translate({tx:.1f} {base_y - cap:.1f})" fill="{text_color}" d="{d}"/>')
    parts.append("</svg>")
    return "".join(parts) + "\n"


def touch_icon(cfg: core.Config, path: Path, size: int = 180) -> None:
    c = cfg["colors"]
    img = Image.new("RGB", (size, size), c["navy"])
    draw = ImageDraw.Draw(img)
    g = core.mark_geometry(size * 0.52)
    ox = (size - g["width"]) / 2
    oy = (size - g["height"]) / 2
    for bx, by, bw, bh in g["bars"]:
        top = oy + g["height"] - by - bh
        draw.rounded_rectangle([ox + bx, top, ox + bx + bw, top + bh], radius=bw / 2, fill=c["cream"])
    lx, ly, lw, lh = g["line"]
    draw.rounded_rectangle([ox, oy + g["height"] - lh, ox + lw, oy + g["height"]], radius=lh / 2, fill=c["red"])
    img.save(path)


def main() -> int:
    cfg = core.load_config()
    assets = cfg.path("site_dir") / "assets"
    for key, name in WEB_FONTS.items():
        size = make_woff2(cfg.font_path(key), assets / "fonts" / f"{name}.woff2")
        print(f"  fonts/{name}.woff2  {size / 1024:.1f} KB")
    colors = cfg["colors"]
    core.write_if_changed(assets / "logo.svg", logo_svg(cfg, colors["navy"], colors["red"], colors["navy"]))
    core.write_if_changed(assets / "logo-light.svg", logo_svg(cfg, colors["cream"], colors["red"], colors["cream"]))
    touch_icon(cfg, assets / "apple-touch-icon.png")
    print("  logo.svg, logo-light.svg, apple-touch-icon.png")
    return 0


if __name__ == "__main__":
    core.cli(main)
