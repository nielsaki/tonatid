#!/usr/bin/env python3
"""Kontrollerer songs.xlsx og laver statistik. Ændrer ingenting i Excel-filen.

    python3 tools/validate_songs.py

Kontrollerer: dubletter, dublerede id'er, manglende titel/kunstner/årstal,
ugyldige årstal, manglende musiklinks, forkert URL-format og mulige dubletter
med små stavefejl. Statistikken viser antal sange, færdige/ufuldstændige,
fordeling pr. årti og pr. kunstner, links og verificerede årstal.

Den fulde rapport skrives til reports/rapport.md (ignoreres af git).
Afslutningskode 1, hvis der er fejl, som stopper opdateringen.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402


def step_validate(cfg: core.Config, registry: core.IdRegistry | None = None,
                  write_report: bool = True) -> tuple[core.Validation, dict, Path | None]:
    val = core.load_and_validate(cfg, registry)
    stats = core.statistics(val, cfg)
    report = core.write_report(val, stats, cfg) if write_report else None
    return val, stats, report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Validér songs.xlsx og vis statistik (skriver intet i Excel).")
    ap.add_argument("--config", help="sti til config.json (standard: projektets)")
    ap.add_argument("--all", action="store_true", help="vis alle linjer i terminalen (ikke kun de første 15)")
    args = ap.parse_args(argv)
    cfg = core.load_config(args.config)
    path = cfg.path("songs_xlsx")
    if core.lock_file(path).exists():
        print(f"OBS: {path.name} er åben i Excel – ikke-gemte ændringer er ikke med.\n")
    val, stats, report = step_validate(cfg)
    print(f"Validering af {path}\n")
    core.print_summary(val, stats, report, limit=10**9 if args.all else 15)
    if stats["distribution"]:
        print("\n  Fordeling (færdige / mål):")
        for d in stats["distribution"]:
            print(f"   {d['label']:<11} {d['complete']:>4} / {d['target']:<4}")
    top = stats["artists"].most_common(10)
    if top:
        print("\n  Flest sange pr. kunstner: " + ", ".join(f"{a} ({n})" for a, n in top))
    return 1 if val.fatal else 0


if __name__ == "__main__":
    core.cli(main)
