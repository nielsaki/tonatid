#!/usr/bin/env python3
"""Læser songs.xlsx, tildeler permanente id'er, validerer og skriver JSON til hjemmesiden.

    python3 tools/generate_json.py            # tildel id'er + skriv docs/data/songs.json
    python3 tools/generate_json.py --check    # vis kun, hvad der ville ske (skriver intet)

Kun færdige sange (kunstner, titel, årstal og mindst ét gyldigt link) kommer i JSON.
Ufuldstændige sange beholder deres id og rapporteres.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
from core import ToolError  # noqa: E402


def step_assign_ids(cfg: core.Config, dry_run: bool = False) -> core.IdRegistry:
    """Trin: opret evt. skabelon og tildel permanente id'er. Returnerer registret."""
    if not dry_run and core.ensure_songs_file(cfg):
        print(f"   Oprettede en tom skabelon: {cfg.path('songs_xlsx')}")
    registry = core.IdRegistry(cfg.path("id_registry"), cfg.digits)
    result = core.assign_ids(cfg, registry, dry_run=dry_run)
    for row, card_id, label in result.assigned:
        print(f"   + {card_id}  række {row:<5} {label}")
    if result.assigned:
        verb = "ville blive tildelt" if dry_run else "tildelt og gemt i songs.xlsx"
        print(f"   {len(result.assigned)} nye id'er {verb}.")
        if result.backup:
            print(f"   Sikkerhedskopi: {result.backup}")
    else:
        print("   Ingen nye sange uden id.")
    if result.converted:
        print(f"   {len(result.converted)} id'er gemt som tekst med foranstillede nuller "
              f"(fx række {result.converted[0][0]} → {result.converted[0][1]}).")
    if result.registered:
        print(f"   Registrerede id'er, som ikke var i registret: {', '.join(result.registered)}")
    if result.retired:
        print(f"   Slettet fra Excel (numrene genbruges aldrig): {', '.join(result.retired)}")
    if result.revived:
        print(f"   Dukket op igen efter sletning: {', '.join(result.revived)} – kontrollér, at det er samme sang.")
    if result.skipped_rows:
        rows = ", ".join(map(str, result.skipped_rows))
        print(f"   Rækker med data, men uden kunstner og titel (får intet id endnu): {rows}")
    return registry


def step_write_json(cfg: core.Config, val: core.Validation) -> None:
    """Trin: skriv den offentlige JSON + site-config.js/theme.css + lokal fuld JSON."""
    if not val.ok:
        raise ToolError("JSON er ikke opdateret, fordi der er fejl i databasen (se ovenfor).")
    changed = core.write_site_files(val, cfg)
    site = cfg.path("site_dir")
    status = "opdateret" if changed["songs.json"] else "uændret"
    fields = ", ".join(cfg["website"]["public_fields"])
    print(f"   {site / 'data' / 'songs.json'}: {len(val.complete)} kort ({status}; felter: {fields})")
    if cfg["website"].get("play_without_cards", True):
        status = "opdateret" if changed[core.ANSWERS_FILE] else "uændret"
        print(f"   {site / 'data' / core.ANSWERS_FILE}: kodede svar til 'Tak eitt kort' ({status}; "
              "ikke læselige ved et kig, men kan afkodes af den, der vil snyde)")
    elif changed[core.ANSWERS_FILE]:
        print(f"   {site / 'data' / core.ANSWERS_FILE}: slettet (website.play_without_cards er false)")
    others = [name for name, did in changed.items() if did and name not in ("songs.json", core.ANSWERS_FILE)]
    if others:
        print(f"   Opdaterede også: {', '.join(others)}")
    print(f"   Lokal fuld udgave (ikke offentlig): {cfg.path('reports_dir') / 'songs_full.json'}")
    snapshot = core.Snapshot(cfg.path("snapshot"))
    snapshot.update_build(val.songs)
    snapshot.save()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Tildel id'er, validér og generér JSON til hjemmesiden.")
    ap.add_argument("--check", action="store_true", help="vis kun, hvad der ville ske – skriv intet")
    ap.add_argument("--config", help="sti til config.json (standard: projektets)")
    args = ap.parse_args(argv)
    cfg = core.load_config(args.config)

    print("1) Permanente id'er")
    registry = step_assign_ids(cfg, dry_run=args.check)
    print("\n2) Validering")
    val = core.load_and_validate(cfg, registry)
    stats = core.statistics(val, cfg)
    report = None if args.check else core.write_report(val, stats, cfg)
    core.print_summary(val, stats, report)
    if args.check:
        print("\n(--check: intet er skrevet)")
        return 1 if val.fatal else 0
    print("\n3) JSON")
    step_write_json(cfg, val)
    return 0


if __name__ == "__main__":
    core.cli(main)
