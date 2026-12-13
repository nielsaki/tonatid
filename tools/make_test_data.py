#!/usr/bin/env python3
"""Laver en Excel-fil med SYNTETISKE, tydeligt markerede testsange.

    python3 tools/make_test_data.py demo/songs.xlsx --count 60

Alle kunstnere starter med 'TEST', alle titler med 'Testsangur', og links er
falske (Spotify-id'er starter med TEST). Filen indeholder med vilje nogle
fejl (manglende årstal, ugyldigt link, dublet …), så valideringen kan afprøves.
Rigtige sange skal brugeren selv indsamle – dette script opfinder ingen.
"""
from __future__ import annotations

import argparse
import random
import string
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402

ARTISTS = ["TEST Listafólk Á", "TEST Bólkurin Ð", "TEST Kórið Ørindi", "TEST Hljómsveitin Ýlur",
           "TEST Æðuvísur", "TEST Sólo Úlvur", "TEST Tríóið Í", "TEST Duo Óðin", "TEST Gentan",
           "TEST Dreingirnir", "TEST Brøðurnir", "TEST Kvintettin"]
WORDS = ["um tíðina", "við havið", "á heiðini", "í Gøtu", "um náttina", "til tín", "ævintýr",
         "góðan dag", "heim aftur", "ljósið", "sólarlag", "í summar", "eyðkent", "ðrey"]
PERIODS = [(1955, 1969, 24), (1970, 1979, 90), (1980, 1989, 110), (1990, 1999, 120),
           (2000, 2009, 100), (2010, 2019, 90), (2020, 2026, 65)]
NOTE = "SYNTETISK TESTDATA – ikke en rigtig sang"


def fake_spotify(rng: random.Random) -> str:
    return "https://open.spotify.com/track/TEST" + "".join(rng.choices(string.ascii_letters + string.digits, k=18))


def fake_youtube(rng: random.Random) -> str:
    return "https://www.youtube.com/watch?v=TEST" + "".join(rng.choices(string.ascii_letters + string.digits + "-_", k=7))


def synthetic_rows(count: int, seed: int = 7) -> list[dict]:
    rng = random.Random(seed)
    weights = [p[2] for p in PERIODS]
    rows = []
    for n in range(1, count + 1):
        lo, hi, _ = rng.choices(PERIODS, weights=weights)[0]
        links = rng.random()
        rows.append({
            "artist": rng.choice(ARTISTS),
            "title": f"Testsangur {n:03d} – {rng.choice(WORDS)}",
            "year": rng.randint(lo, hi),
            "spotify": fake_spotify(rng) if links < 0.85 else None,
            "youtube": fake_youtube(rng) if links > 0.55 else None,
            "album": f"TEST Album {rng.randint(1, 20)}",
            "genre": rng.choice(["pop", "rock", "vísa", "jazz", "folk"]),
            "language": rng.choice(["føroyskt", "føroyskt", "enskt"]),
            "source": "syntetisk",
            "verified": "ja" if rng.random() < 0.6 else None,
            "notes": NOTE,
        })
    # Med vilje: fejl og grænsetilfælde til valideringen
    if count >= 10:
        rows[2]["year"] = None                                      # mangler årstal
        rows[3]["spotify"], rows[3]["youtube"] = None, None         # mangler musiklink
        rows[4]["year"] = "198"                                     # ugyldigt årstal
        rows[5]["spotify"] = "https://open.spotify.com/album/TESTalbumTESTalbum0001"  # album, ikke sang
        rows[5]["youtube"] = fake_youtube(rng)
        rows[6]["artist"], rows[6]["title"] = rows[7]["artist"], rows[7]["title"]     # dublet
        rows[8]["artist"] = rows[9]["artist"]                                          # næsten-dublet:
        rows[8]["title"] = rows[9]["title"].replace("Testsangur", "Testsangurr")       # stavefejl
        rows[1]["artist"] = unicodedata.normalize("NFD", rows[1]["artist"])           # opdelte accenter (macOS)
    return rows


REAL_FIELDS = ["id", "artist", "title", "year", "spotify", "youtube", "album", "genre", "language", "source"]
REAL_NOTE = "RIGTIG SANG kopieret fra songs.xlsx til demoen"


def real_rows_from(songs: list) -> list[dict]:
    """Færdige sange fra den rigtige database → rækker til demoen (uden interne noter)."""
    rows = []
    for s in songs:
        row = {f: getattr(s, f) for f in REAL_FIELDS}
        row["verified"] = "ja" if s.verified else None
        rows.append(row)
    return rows


def create(path: Path, count: int = 60, seed: int = 7, real_rows: list[dict] | None = None) -> None:
    """Opretter en NY fil. Nægter at overskrive en eksisterende.

    real_rows (valgfri) skrives øverst med deres egne kortnumre; de syntetiske
    sange kommer bagefter uden id og får numre efter de rigtige.
    """
    core.create_template(path)  # fejler, hvis filen findes
    openpyxl = core._openpyxl()
    wb = openpyxl.load_workbook(path)
    ws = core.songs_sheet(wb)
    cols = core.header_columns(ws)
    r = 2
    for row in real_rows or []:
        for name, value in row.items():
            ws.cell(row=r, column=cols[name], value=value)
        ws.cell(row=r, column=cols["id"]).number_format = "@"
        ws.cell(row=r, column=cols["notes"], value=REAL_NOTE)
        r += 1
    for row in synthetic_rows(count, seed):
        for name, value in row.items():
            ws.cell(row=r, column=cols[name], value=value)
        r += 1
    wb.save(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lav en Excel-fil med syntetiske testsange.")
    ap.add_argument("path", help="ny fil, fx demo/songs.xlsx (overskriver aldrig)")
    ap.add_argument("--count", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args(argv)
    create(Path(args.path), args.count, args.seed)
    print(f"Oprettede {args.path} med {args.count} syntetiske testsange.")
    return 0


if __name__ == "__main__":
    core.cli(main)
