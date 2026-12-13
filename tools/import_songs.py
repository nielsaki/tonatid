#!/usr/bin/env python3
"""Indsæt mange sange på én gang fra en tabel (kopieret fra Excel, Numbers, Google Sheets …).

    python3 tools/import_songs.py --clipboard           # fra udklipsholderen (⌘C først)
    python3 tools/import_songs.py sange.tsv             # fra en fil (tabulator-separeret)
    python3 tools/import_songs.py --clipboard --check   # vis kun, hvad der ville ske

Kolonner:
  * Har første linje overskrifter (id, artist, title, year, spotify, youtube, album, …), bruges de.
  * Ellers: Spotify-/YouTube-links og årstal genkendes automatisk; de to første tekstfelter
    er kunstner og titel, et evt. tredje er album.
  * En linje med kun et årstal eller et link (fx "2010") hører til sangen ovenover.

Sange, der allerede findes (samme link eller samme kunstner + titel), springes over.
Nye sange tilføjes nederst uden id – de får kortnummer ved næste build.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
from core import ToolError  # noqa: E402

IMPORT_FIELDS = [f for f in core.FIELDS if f != "id"]


def _classify(cell: str) -> str | None:
    text = cell.strip()
    if not text:
        return None
    if re.search(r"(open\.spotify\.com|^spotify:track:|spotify\.link)", text, re.I):
        return "spotify"
    if re.search(r"(youtube\.com|youtu\.be)", text, re.I):
        return "youtube"
    if re.fullmatch(r"\d{4}", text):
        return "year"
    return "text"


def parse_table(text: str) -> list[dict]:
    """Tabulator-separeret tekst → liste af rækker {felt: værdi}."""
    lines = [line for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n") if line.strip()]
    if not lines:
        return []
    first = [(core.clean_text(c) or "").casefold() for c in lines[0].split("\t")]
    header = first if sum(1 for c in first if c in core.FIELDS) >= 2 else None
    rows: list[dict] = []
    for line in lines[1:] if header else lines:
        cells = line.split("\t")
        row: dict = {}
        if header:
            for i, name in enumerate(header):
                if name in IMPORT_FIELDS and i < len(cells) and cells[i].strip():
                    row[name] = cells[i].strip()
        else:
            texts = []
            for cell in cells:
                kind = _classify(cell)
                if kind in ("spotify", "youtube", "year") and kind not in row:
                    row[kind] = cell.strip()
                elif kind == "text":
                    texts.append(cell.strip())
            for name, value in zip(("artist", "title", "album"), texts):
                row[name] = value
        # En linje uden kunstner og titel (fx kun "2010") supplerer sangen ovenover.
        if rows and not row.get("artist") and not row.get("title"):
            for name, value in row.items():
                rows[-1].setdefault(name, value)
            continue
        if row:
            rows.append(row)
    return rows


def _keys(artist, title, spotify, youtube) -> list:
    keys = []
    if spotify:
        keys.append(("spotify", spotify))
    if youtube:
        keys.append(("youtube", youtube))
    if artist and title:
        keys.append(("name", core.fold(artist), core.fold_title(title)))
    return keys


def prepare(rows: list[dict], existing: list[core.Song], cfg: core.Config) -> tuple[list[dict], list[str]]:
    """Renser rækkerne og fjerner dem, der allerede findes. Returnerer (nye rækker, beskeder)."""
    seen: dict = {}
    for s in existing:
        for key in _keys(s.artist, s.title, s.spotify, s.youtube):
            seen.setdefault(key, f"findes allerede som {s.id or 'række ' + str(s.row)}")
    new_rows, messages = [], []
    for n, raw in enumerate(rows, start=1):
        row = {k: core.clean_text(v) for k, v in raw.items() if core.clean_text(v)}
        for service in core.SERVICES:
            if row.get(service):
                url, error = core.NORMALIZERS[service](row[service])
                if url:
                    row[service] = url
        if row.get("year") and re.fullmatch(r"\d{4}", row["year"]):
            row["year"] = int(row["year"])
        label = f"{row.get('artist', '?')} – {row.get('title', '?')}"
        if not row.get("artist") and not row.get("title"):
            messages.append(f"linje {n} springes over: hverken kunstner eller titel")
            continue
        duplicate = next((seen[k] for k in _keys(row.get("artist"), row.get("title"),
                                                  row.get("spotify"), row.get("youtube")) if k in seen), None)
        if duplicate:
            messages.append(f"{label} springes over: {duplicate}")
            continue
        for key in _keys(row.get("artist"), row.get("title"), row.get("spotify"), row.get("youtube")):
            seen[key] = f"står to gange i det indsatte (linje {n})"
        new_rows.append(row)
    return new_rows, messages


def append_rows(cfg: core.Config, rows: list[dict]) -> int:
    """Skriver rækkerne nederst i songs.xlsx. Returnerer første rækkenummer."""
    path = cfg.path("songs_xlsx")
    core.ensure_closed(path)
    core.backup(path, cfg.path("backups_dir"))
    openpyxl = core._openpyxl()
    wb = openpyxl.load_workbook(path)
    ws = core.songs_sheet(wb)
    cols = core.header_columns(ws)
    last = 1
    for r in range(2, ws.max_row + 1):
        if any(not core.is_blank(ws.cell(row=r, column=c).value) for c in cols.values()):
            last = r
    start = last + 1
    for i, row in enumerate(rows):
        for name, value in row.items():
            ws.cell(row=start + i, column=cols[name], value=value)
    try:
        wb.save(path)
    except PermissionError:
        raise ToolError(f"Kunne ikke gemme {path.name} – er filen åben i Excel?")
    return start


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Indsæt mange sange på én gang i songs.xlsx.")
    ap.add_argument("file", nargs="?", help="tabulator-separeret fil (ellers --clipboard eller stdin)")
    ap.add_argument("--clipboard", action="store_true", help="læs fra udklipsholderen (macOS)")
    ap.add_argument("--check", action="store_true", help="vis kun, hvad der ville ske")
    ap.add_argument("--config", help="sti til config.json (standard: projektets)")
    args = ap.parse_args(argv)
    cfg = core.load_config(args.config)

    if args.clipboard:
        text = subprocess.run(["pbpaste"], capture_output=True, text=True, check=True).stdout
    elif args.file:
        text = Path(args.file).read_text(encoding="utf-8-sig")
    else:
        text = sys.stdin.read()

    core.ensure_songs_file(cfg)
    existing = core.validate(core.load_rows(cfg.path("songs_xlsx")), cfg).songs
    rows, messages = prepare(parse_table(text), existing, cfg)
    for m in messages:
        print(f"  - {m}")
    if not rows:
        print("Ingen nye sange at tilføje.")
        return 0
    for row in rows:
        links = " ".join(s for s in core.SERVICES if row.get(s)) or "intet link"
        print(f"  + {row.get('artist', '?')} – {row.get('title', '?')}  ({row.get('year', 'uden år')}, {links})")
    if args.check:
        print(f"\n{len(rows)} nye sange ville blive tilføjet (--check: intet er skrevet).")
        return 0
    start = append_rows(cfg, rows)
    print(f"\n{len(rows)} nye sange tilføjet nederst i {cfg.path('songs_xlsx').name} (fra række {start}).")
    print("Kør nu: python3 tools/build.py   (giver dem kortnumre og validerer)")
    return 0


if __name__ == "__main__":
    core.cli(main)
