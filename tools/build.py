#!/usr/bin/env python3
"""Opdaterer hele projektet med én kommando.

    python3 tools/build.py              # id'er → validering → JSON → kort → statistik
    python3 tools/build.py --no-cards   # spring PDF'erne over
    python3 tools/build.py --demo       # afprøvning i demo/: dine første sange + syntetiske testdata

Trin:
  1. Tildeler permanente id'er til nye sange (og gemmer dem i songs.xlsx).
  2. Validerer musikdatabasen (rapport i reports/rapport.md).
  3. Genererer docs/data/songs.json m.m. til hjemmesiden.
  4. Genererer spillekort: alle kort + nye, endnu ikke printede kort
     (kun når website.permanent_url er sat – ellers springes trinnet over).
  5. Viser statistik.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
import generate_json  # noqa: E402
import make_test_data  # noqa: E402
import validate_songs  # noqa: E402
from core import ToolError  # noqa: E402

DEMO_MARKER = ".tonatid-demo"
DEMO_REAL_LIMIT = 12  # højst ét ark rigtige sange forrest i demoen


def real_songs_for_demo(cfg: core.Config, limit: int = DEMO_REAL_LIMIT) -> list:
    """De første færdige sange fra den rigtige songs.xlsx (læses kun – ændres ikke)."""
    path = cfg.path("songs_xlsx")
    if not path.exists():
        return []
    try:
        val = core.validate(core.load_rows(path), cfg)
    except ToolError as exc:
        print(f"   (Rigtige sange springes over i demoen: {exc})")
        return []
    if not val.ok:
        print("   (Rigtige sange springes over i demoen, fordi songs.xlsx har fejl, der stopper build.)")
        return []
    # Færdige sange – og sange, hvor KUN årstallet mangler (vises som ? på demo-testkortet).
    usable = [s for s in val.songs if s.complete or (s.id and s.errors == ["mangler årstal"])]
    return sorted(usable, key=lambda s: int(s.id))[:limit]


def card_args(**kw) -> SimpleNamespace:
    base = dict(ids=None, new=False, all=False, test_sheet=False, test_cards=False, url=None,
                mark_printed=False, out=None)
    base.update(kw)
    return SimpleNamespace(**base)


def run(cfg: core.Config, cards: bool = True, demo_url: str | None = None) -> int:
    name = cfg["game"]["name"]
    print(f"{name} · build\n")
    print("1/5 Tildeler permanente id'er")
    registry = generate_json.step_assign_ids(cfg)

    print("\n2/5 Validerer musikdatabasen")
    val, stats, report = validate_songs.step_validate(cfg, registry)
    if val.fatal:
        print("   Fejl, der skal rettes i songs.xlsx, før hjemmeside og kort kan opdateres:")
        for f in val.fatal:
            print(f"   - {f}")
        print(f"\n   Rapport: {report}")
        return 1
    print(f"   {len(val.complete)} færdige og {len(val.incomplete)} ufuldstændige sange. Rapport: {report}")

    print("\n3/5 Genererer JSON til hjemmesiden")
    generate_json.step_write_json(cfg, val)

    print("\n4/5 Genererer spillekort")
    if not cards:
        print("   Sprunget over (--no-cards).")
    elif demo_url:
        import generate_cards  # noqa: PLC0415 – reportlab indlæses kun, når der skal laves kort
        generate_cards.make_cards(cfg, val, card_args(test_cards=True, url=demo_url))
        generate_cards.make_cards(cfg, val, card_args(test_sheet=True, url=demo_url))
    else:
        problems = core.permanent_url_problems(cfg["website"].get("permanent_url") or "")
        if problems:
            print(f"   Sprunget over: {problems[0]}.")
            print("   Produktionskort laves først, når den permanente adresse er fastlagt (se README).")
            print("   Afprøvning: python3 tools/generate_cards.py --test-sheet  eller  --test-cards")
        elif not val.complete:
            print("   Ingen færdige sange endnu.")
        else:
            import generate_cards  # noqa: PLC0415
            generate_cards.make_cards(cfg, val, card_args(all=True))
            printed = core.PrintedRegister(cfg.path("printed_registry"))
            if any(not printed.is_printed(s.id) for s in val.complete):
                generate_cards.make_cards(cfg, val, card_args(new=True))
            else:
                print("   Alle kort er allerede markeret som printet.")

    print("\n5/5 Statistik")
    core.print_summary(val, stats, report)
    if stats["distribution"]:
        print("\n  Fordeling (færdige / mål):")
        for d in stats["distribution"]:
            print(f"   {d['label']:<11} {d['complete']:>4} / {d['target']:<4}")
    print("\nFærdig.")
    return 0


def run_demo(cfg: core.Config, url: str | None) -> int:
    """Komplet afprøvning i demo/. Rører ikke jeres rigtige filer.

    De første (op til 12) færdige sange fra songs.xlsx kopieres forrest med deres egne
    kortnumre, så testkortene kan afspille rigtig musik. Resten er syntetiske testsange.
    """
    demo = core.ROOT / "demo"
    if demo.exists():
        if not (demo / DEMO_MARKER).exists():
            raise ToolError(f"{demo} findes, men er ikke lavet af --demo. Flyt eller slet den selv først.")
        shutil.rmtree(demo)
    demo.mkdir()
    (demo / DEMO_MARKER).write_text("Lavet af tools/build.py --demo. Hele mappen kan slettes.\n", encoding="utf-8")
    site_src = cfg.path("site_dir")
    shutil.copytree(site_src, demo / "site", ignore=shutil.ignore_patterns("songs.json", core.ANSWERS_FILE))
    demo_cfg = cfg.with_paths(
        songs_xlsx=demo / "songs.xlsx", id_registry=demo / "data" / "id_registry.json",
        printed_registry=demo / "data" / "printed.json", snapshot=demo / "data" / "snapshot.local.json",
        site_dir=demo / "site", print_dir=demo / "print", reports_dir=demo / "reports",
        backups_dir=demo / "data" / "backups")
    real = real_songs_for_demo(cfg)
    demo_cfg.allow_missing_year = {s.id for s in real if s.year is None}
    make_test_data.create(demo_cfg.path("songs_xlsx"), real_rows=make_test_data.real_rows_from(real))
    url = core.test_url(cfg, url)
    print(f"DEMO i {demo}")
    if real:
        print(f"Rigtige sange forrest (fra songs.xlsx, med deres egne kortnumre): "
              + ", ".join(f"{s.id} {s.name}" + (" (årstal mangler – vises som ?)" if s.year is None else "")
                          for s in real))
    print("Resten er syntetiske testsange (TEST).\n")
    code = run(demo_cfg, demo_url=url)
    port = url.rsplit(":", 1)[-1].strip("/") if url.count(":") > 1 else "8000"
    print(f"""
Prøv hjemmesiden med testdata:
  python3 -m http.server {port} -d demo/site
  Computer: http://localhost:{port}/        Telefon (samme wifi): {url}
  Testkort: demo/print/   (QR-koderne peger på {url})""")
    return code


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Opdatér hele projektet: id'er, validering, JSON, kort og statistik.")
    ap.add_argument("--no-cards", action="store_true", help="lav ikke PDF'er")
    ap.add_argument("--demo", action="store_true", help="afprøv alt i demo/: dine første rigtige sange + syntetiske testdata")
    ap.add_argument("--url", help="midlertidig adresse til demo-testkort (standard: computerens netværksadresse)")
    ap.add_argument("--config", help="sti til config.json (standard: projektets)")
    args = ap.parse_args(argv)
    cfg = core.load_config(args.config)
    if args.demo:
        return run_demo(cfg, args.url)
    return run(cfg, cards=not args.no_cards)


if __name__ == "__main__":
    core.cli(main)
