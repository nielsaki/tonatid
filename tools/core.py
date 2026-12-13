"""Fælles kode for Tónatíð-værktøjerne.

Her ligger alt, som flere scripts deler:

* konfiguration (config.json)
* læsning og skrivning af songs.xlsx
* det permanente ID-register (data/id_registry.json)
* registret over printede kort (data/printed.json)
* normalisering og validering af sange, links og årstal
* dublet-søgning, statistik og rapport
* JSON til hjemmesiden

Scriptene generate_json.py, validate_songs.py, generate_cards.py og build.py
er tynde kommandolinje-lag oven på dette modul.
"""
from __future__ import annotations

import base64
import copy
import datetime as dt
import difflib
import json
import re
import shutil
import socket
import sys
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent

FIELDS = ["id", "artist", "title", "year", "spotify", "youtube",
          "album", "genre", "language", "source", "verified", "notes"]

FIELD_HELP = {
    "id": "Permanent kortnummer. Tildeles automatisk af build.py. Må aldrig ændres eller genbruges.",
    "artist": "Kunstner eller gruppe. Påkrævet.",
    "title": "Sangtitel. Påkrævet.",
    "year": "Oprindeligt udgivelsesår (fx 1985). Påkrævet.",
    "spotify": "Direkte link til sangen på Spotify (open.spotify.com/track/…). Mindst ét musiklink er påkrævet.",
    "youtube": "Direkte link til sangen på YouTube (youtube.com/watch?v=… eller youtu.be/…).",
    "album": "Album eller udgivelse. Valgfri.",
    "genre": "Genre. Valgfri.",
    "language": "Sprog, fx føroyskt, enskt. Valgfri.",
    "source": "Kilde til udgivelsesåret. Valgfri.",
    "verified": "ja, hvis udgivelsesåret er kontrolleret. Valgfri.",
    "notes": "Interne bemærkninger. Kommer aldrig på hjemmesiden eller kortene.",
}

SERVICES = ("spotify", "youtube")
LINK_FIELDS = SERVICES
TRUE_WORDS = {"ja", "já", "j", "yes", "y", "true", "sandt", "1", "x", "✓", "✔",
              "verified", "verificeret", "kontrolleret", "kannað", "váttað", "ok"}


class ToolError(Exception):
    """En fejl, der stopper værktøjet med en forståelig besked (ingen traceback)."""


# ---------------------------------------------------------------------------
# Konfiguration
# ---------------------------------------------------------------------------

DEFAULT_CONFIG: dict = {
    "game": {"name": "Tónatíð", "subtitle": "Føroyska tónleikaspælið"},
    "website": {
        "permanent_url": "",
        "test_url": "",
        "default_service": "spotify",
        "auto_order": ["spotify", "youtube"],
        "fallback_delay_ms": 1500,
        "public_fields": ["spotify", "youtube"],
        "play_without_cards": True,
    },
    "paths": {
        "songs_xlsx": "songs.xlsx",
        "id_registry": "data/id_registry.json",
        "printed_registry": "data/printed.json",
        "snapshot": "data/snapshot.local.json",
        "site_dir": "docs",
        "print_dir": "print",
        "reports_dir": "reports",
        "backups_dir": "data/backups",
        "spotify_credentials": "spotify.local.json",
        "spotify_cache": "data/spotify_cache.local.json",
    },
    "ids": {"min_digits": 4},
    "validation": {"year_min": 1900, "year_max": None, "require_verified": False,
                   "similarity_threshold": 0.86},
    "card": {"size_mm": 60, "qr_size_mm": 34, "qr_error_correction": "Q",
             "safe_margin_mm": 4.5, "front_bleed_mm": 0, "back_bleed_mm": 1.5},
    "print": {"paper": "A4", "printer_margin_mm": 6, "gap_mm": 4, "columns": "auto",
              "rows": "auto", "duplex": "long-edge", "back_offset_mm": [0, 0],
              "cut_guides": "lines"},
    "colors": {"navy": "#13233F", "cream": "#F4EEE1", "white": "#FFFFFF",
               "red": "#C23B32", "muted": "#6E7A91", "cut_line": "#B5B5B5"},
    "fonts": {
        "text": "fonts/FiraSans-Regular.ttf",
        "text_italic": "fonts/FiraSans-Italic.ttf",
        "text_semibold": "fonts/FiraSans-SemiBold.ttf",
        "text_bold": "fonts/FiraSans-Bold.ttf",
        "wordmark": "fonts/FiraSans-ExtraBold.ttf",
        "year": "fonts/DMSerifDisplay-Regular.ttf",
    },
    "spotify": {"market": "DK", "search_versions": True, "pause_seconds": 0.2},
    "distribution_targets": [],
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


class Config:
    """config.json + standardværdier. Relative stier regnes fra config-filens mappe."""

    def __init__(self, data: dict, root: Path):
        self.data = data
        self.root = Path(root)
        # Kun til demoen: kortnumre (rigtige sange), der må mangle årstal. Læses aldrig fra config.json.
        self.allow_missing_year: set[str] = set()

    def __getitem__(self, key):
        return self.data[key]

    def path(self, key: str) -> Path:
        p = Path(str(self.data["paths"][key])).expanduser()
        return p if p.is_absolute() else self.root / p

    def font_path(self, key: str) -> Path:
        p = Path(str(self.data["fonts"][key])).expanduser()
        return p if p.is_absolute() else self.root / p

    @property
    def digits(self) -> int:
        return max(1, int(self.data["ids"].get("min_digits", 4)))

    @property
    def year_min(self) -> int:
        return int(self.data["validation"].get("year_min") or 1900)

    @property
    def year_max(self) -> int:
        value = self.data["validation"].get("year_max")
        return int(value) if value else dt.date.today().year

    def with_paths(self, **paths: Path) -> "Config":
        """Kopi af konfigurationen med andre (absolutte) stier – bruges af demo og tests."""
        data = copy.deepcopy(self.data)
        for key, value in paths.items():
            data["paths"][key] = str(Path(value).resolve())
        new = Config(data, self.root)
        new.allow_missing_year = set(self.allow_missing_year)
        return new


def load_config(path: Path | str | None = None) -> Config:
    path = Path(path) if path else ROOT / "config.json"
    if not path.exists():
        raise ToolError(f"Kan ikke finde konfigurationen {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ToolError(f"{path.name} er ikke gyldig JSON (linje {exc.lineno}, kolonne {exc.colno}): {exc.msg}")
    raw = {k: v for k, v in raw.items() if not k.startswith("_")}
    cfg = Config(_deep_merge(DEFAULT_CONFIG, raw), path.resolve().parent)
    check_config(cfg)
    return cfg


def check_config(cfg: Config) -> None:
    web = cfg["website"]
    if web.get("default_service") not in ("auto", *SERVICES):
        raise ToolError("website.default_service skal være spotify, youtube eller auto")
    order = [s for s in web.get("auto_order") or [] if s in SERVICES]
    for s in SERVICES:
        if s not in order:
            order.append(s)
    web["auto_order"] = order
    unknown = [f for f in web.get("public_fields", []) if f not in FIELDS or f == "id"]
    if unknown:
        raise ToolError(f"website.public_fields indeholder ukendte felter: {', '.join(unknown)}")
    if not any(f in SERVICES for f in web.get("public_fields", [])):
        raise ToolError("website.public_fields skal mindst indeholde spotify eller youtube")
    if str(cfg["card"].get("qr_error_correction", "Q")).upper() not in "LMQH":
        raise ToolError("card.qr_error_correction skal være L, M, Q eller H")
    if cfg["print"].get("duplex") not in ("long-edge", "short-edge"):
        raise ToolError("print.duplex skal være long-edge eller short-edge")


# ---------------------------------------------------------------------------
# Adresser til QR-koderne
# ---------------------------------------------------------------------------

_PLACEHOLDER_HINTS = ("example.", "eksempel", "brugernavn", "username", "your-", "dit-", "din-", "xxx")


def permanent_url_problems(url: str) -> list[str]:
    """Tom liste = adressen kan bruges i produktionskort."""
    url = (url or "").strip()
    if not url:
        return ["website.permanent_url i config.json er ikke sat"]
    parts = urlsplit(url)
    problems = []
    if parts.scheme != "https":
        problems.append("adressen skal starte med https:// (GitHub Pages bruger HTTPS)")
    host = (parts.hostname or "").lower()
    if not host or "." not in host:
        problems.append("adressen mangler et rigtigt domæne")
    if host in ("localhost",) or host.endswith(".local") or re.fullmatch(r"[\d.]+", host or "x") or ":" in host:
        problems.append("lokale adresser og IP-adresser kan ikke bruges på produktionskort")
    if any(h in url.lower() for h in _PLACEHOLDER_HINTS):
        problems.append("adressen ligner en pladsholder – brug jeres rigtige adresse")
    if parts.query or parts.fragment:
        problems.append("adressen må ikke indeholde ? eller #")
    return problems


def base_url(url: str) -> str:
    url = url.strip()
    if url.lower().endswith("index.html"):
        url = url[: -len("index.html")]
    return url if url.endswith("/") else url + "/"


def card_url(base: str, card_id: str) -> str:
    return f"{base_url(base)}?id={card_id}"


def lan_ip() -> str:
    """Computerens adresse på det lokale netværk (til test på telefonen)."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # sender ingen pakker
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def test_url(cfg: Config, override: str | None = None) -> str:
    url = override or cfg["website"].get("test_url") or f"http://{lan_ip()}:8000/"
    return base_url(url)


# ---------------------------------------------------------------------------
# Normalisering
# ---------------------------------------------------------------------------

def is_blank(value) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def clean_text(value) -> str | None:
    """Trim, NFC-normalisér (vigtigt på macOS: ð, ø, á … kan ellers være 'opdelte') og saml mellemrum."""
    if value is None or isinstance(value, bool):
        return None if value is None else str(value)
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = unicodedata.normalize("NFC", str(value))
    text = text.replace(" ", " ").replace("​", "").replace("﻿", "")
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


_FOLD = str.maketrans({"æ": "ae", "ø": "o", "ð": "d", "þ": "th", "ß": "ss", "œ": "oe"})


def fold(text: str | None) -> str:
    """Sammenligningsnøgle: små bogstaver, uden accenter og tegnsætning."""
    text = (clean_text(text) or "").casefold().translate(_FOLD)
    text = "".join(ch for ch in unicodedata.normalize("NFKD", text) if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def fold_title(text: str | None) -> str:
    """Som fold(), men uden parenteser som '(live)' og '(remastered 2011)'."""
    text = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", clean_text(text) or "")
    text = re.split(r"\s+-\s+(?:remaster|live|radio edit|single version|mono|stereo)", text, flags=re.I)[0]
    return fold(text)


def format_id(number: int, digits: int) -> str:
    return str(number).zfill(digits)


def parse_id(value, digits: int) -> tuple[str | None, str | None]:
    """Returnerer (id, fejl). Både 42, '42' og '0042' bliver til '0042'."""
    if is_blank(value):
        return None, None
    if isinstance(value, bool):
        return None, f"ugyldigt id '{value}'"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, int):
        return (format_id(value, digits), None) if value >= 1 else (None, f"ugyldigt id '{value}'")
    text = clean_text(value) or ""
    if re.fullmatch(r"\d{1,8}", text) and int(text) >= 1:
        return format_id(int(text), digits), None
    return None, f"ugyldigt id '{text}' (kun tal er tilladt)"


def parse_year(value, year_min: int, year_max: int) -> tuple[int | None, str | None]:
    if is_blank(value):
        return None, "mangler årstal"
    if isinstance(value, bool):
        return None, f"ugyldigt årstal '{value}'"
    if isinstance(value, (dt.date, dt.datetime)):
        return None, "ugyldigt årstal (cellen er formateret som dato – skriv kun årstallet, fx 1985)"
    if isinstance(value, float):
        if not value.is_integer():
            return None, f"ugyldigt årstal '{value}'"
        value = int(value)
    if isinstance(value, str):
        text = clean_text(value) or ""
        if not re.fullmatch(r"\d{4}", text):
            return None, f"ugyldigt årstal '{text}' (skriv fire cifre, fx 1985)"
        value = int(text)
    if not isinstance(value, int):
        return None, f"ugyldigt årstal '{value}'"
    if not year_min <= value <= year_max:
        return None, f"ugyldigt årstal {value} (skal ligge mellem {year_min} og {year_max})"
    return value, None


def parse_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    return (clean_text(value) or "").casefold() in TRUE_WORDS


_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}")
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


def _prepare_url(raw) -> str:
    text = re.sub(r"\s+", "", clean_text(raw) or "")
    if text and not re.match(r"^[a-z][a-z0-9+.-]*:", text, re.I):
        text = "https://" + text  # fx 'open.spotify.com/track/…' uden https://
    return text


def normalize_spotify(raw) -> tuple[str | None, str | None]:
    """Returnerer (kanonisk link, fejl). Fjerner sporingsparametre som ?si=…"""
    text = clean_text(raw) or ""
    m = re.fullmatch(r"spotify:track:([A-Za-z0-9]{22})", text)
    if m:
        return f"https://open.spotify.com/track/{m.group(1)}", None
    text = _prepare_url(raw)
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return None, "Spotify-linket er ikke et gyldigt link"
    if host in ("spotify.link", "spoti.fi"):
        return None, "Spotify-kortlinks (spotify.link) understøttes ikke – åbn linket og kopiér det fulde open.spotify.com/track/…-link"
    if host != "open.spotify.com":
        return None, f"Spotify-linket peger på {host}, ikke open.spotify.com"
    segments = [s for s in parts.path.split("/") if s]
    if segments and segments[0].startswith("intl-"):
        segments = segments[1:]
    if len(segments) >= 2 and segments[0] == "track" and _SPOTIFY_ID.fullmatch(segments[1]):
        return f"https://open.spotify.com/track/{segments[1]}", None
    if segments and segments[0] in ("album", "playlist", "artist", "episode", "show"):
        return None, f"Spotify-linket peger på et {segments[0]}, ikke en enkelt sang (track)"
    return None, "Spotify-linket har forkert format (forventede open.spotify.com/track/…)"


def normalize_youtube(raw) -> tuple[str | None, str | None]:
    text = _prepare_url(raw)
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not host:
        return None, "YouTube-linket er ikke et gyldigt link"
    if host not in _YOUTUBE_HOSTS:
        return None, f"YouTube-linket peger på {host}, ikke youtube.com eller youtu.be"
    query = parse_qs(parts.query)
    segments = [s for s in parts.path.split("/") if s]
    video = None
    if host == "youtu.be":
        video = segments[0] if segments else None
    elif segments[:1] == ["watch"]:
        video = (query.get("v") or [None])[0]
    elif len(segments) >= 2 and segments[0] in ("shorts", "live", "embed", "v"):
        video = segments[1]
    if not video and "list" in query:
        return None, "YouTube-linket peger på en playliste, ikke en enkelt video"
    if not video or not _YOUTUBE_ID.fullmatch(video):
        return None, "YouTube-linket har forkert format (forventede youtube.com/watch?v=… eller youtu.be/…)"
    out_host = "music.youtube.com" if host == "music.youtube.com" else "www.youtube.com"
    url = f"https://{out_host}/watch?v={video}"
    start = (query.get("t") or query.get("start") or [None])[0]
    if start and re.fullmatch(r"\d+s?|(\d+h)?(\d+m)?(\d+s)?", start):
        url += f"&t={start}"
    return url, None


NORMALIZERS = {"spotify": normalize_spotify, "youtube": normalize_youtube}


# ---------------------------------------------------------------------------
# Excel
# ---------------------------------------------------------------------------

SHEET_NAME = "songs"


def _openpyxl():
    try:
        import openpyxl  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        raise ToolError("openpyxl mangler. Aktivér det virtuelle miljø og kør: pip install -r requirements.txt")
    return openpyxl


def songs_sheet(wb):
    return wb[SHEET_NAME] if SHEET_NAME in wb.sheetnames else wb.worksheets[0]


def header_columns(ws) -> dict[str, int]:
    columns: dict[str, int] = {}
    for cell in ws[1]:
        name = (clean_text(cell.value) or "").casefold()
        if name in FIELDS and name not in columns:
            columns[name] = cell.column
    missing = [f for f in FIELDS if f not in columns]
    if missing:
        raise ToolError(
            f"Overskriftsrækken i arket '{ws.title}' mangler kolonnerne: {', '.join(missing)}.\n"
            f"Række 1 skal indeholde: {', '.join(FIELDS)}"
        )
    return columns


def create_template(path: Path) -> None:
    """Opretter en tom songs.xlsx. Overskriver ALDRIG en eksisterende fil."""
    if path.exists():
        raise ToolError(f"{path} findes allerede – skabelonen oprettes ikke igen")
    openpyxl = _openpyxl()
    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = SHEET_NAME
    widths = {"id": 8, "artist": 28, "title": 36, "year": 8, "spotify": 48, "youtube": 46,
              "album": 26, "genre": 14, "language": 12, "source": 30, "verified": 10, "notes": 40}
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="13233F")
    for col, name in enumerate(FIELDS, start=1):
        cell = ws.cell(row=1, column=col, value=name)
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = Alignment(vertical="center")
        letter = cell.column_letter
        ws.column_dimensions[letter].width = widths[name]
    ws.column_dimensions["A"].number_format = "@"  # id som tekst → foranstillede nuller bevares
    ws.freeze_panes = "B2"
    last = 5000
    ws.auto_filter.ref = f"A1:L{last}"

    years = DataValidation(type="whole", operator="between", formula1="1900", formula2="2100",
                           allow_blank=True, showErrorMessage=True,
                           errorTitle="Årstal", error="Skriv et årstal med fire cifre, fx 1985.")
    verified = DataValidation(type="list", formula1='"ja,nei"', allow_blank=True)
    ws.add_data_validation(years)
    ws.add_data_validation(verified)
    years.add(f"D2:D{last}")
    verified.add(f"K2:K{last}")
    # Rød baggrund på rækker, der har indhold, men mangler et påkrævet felt.
    ws.conditional_formatting.add(
        f"A2:L{last}",
        FormulaRule(formula=['AND(COUNTA($B2:$L2)>0,OR($B2="",$C2="",$D2="",AND($E2="",$F2="")))'],
                    fill=PatternFill("solid", fgColor="FBE3E1")),
    )

    guide = wb.create_sheet("Vejledning")
    guide.column_dimensions["A"].width = 14
    guide.column_dimensions["B"].width = 100
    rows = [
        ("Tónatíð", "Sangdatabase. Arket 'songs' er den eneste datakilde for hjemmeside og spillekort."),
        ("", ""),
        ("Regler", "1. Skriv nye sange i den første tomme række. Lad id være tom – build.py udfylder den."),
        ("", "2. Ret ALDRIG et id, og giv aldrig et gammelt id til en ny sang. Kortnumre er trykt på kortene."),
        ("", "3. Sortér kun via filterpilene i række 1, så hele rækken flytter med."),
        ("", "4. En sang kommer først på kort og hjemmeside, når artist, title, year og mindst ét link er udfyldt."),
        ("", "5. Røde rækker mangler et påkrævet felt. De gemmes, men bliver ikke til kort endnu."),
        ("", "6. Luk filen i Excel, før du kører build.py (scriptet skriver nye id'er tilbage i filen)."),
        ("", "7. notes og de andre interne felter kommer aldrig på hjemmesiden."),
        ("", ""),
        ("Kolonne", "Betydning"),
    ]
    rows += [(name, FIELD_HELP[name]) for name in FIELDS]
    for r, (a, b) in enumerate(rows, start=1):
        guide.cell(row=r, column=1, value=a).font = Font(bold=bool(a))
        guide.cell(row=r, column=2, value=b).alignment = Alignment(wrap_text=True, vertical="top")
    guide["A1"].font = Font(bold=True, size=14)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)


@dataclass
class RawRow:
    row: int
    values: dict


def load_rows(path: Path) -> list[RawRow]:
    """Læser alle ikke-tomme rækker fra songs.xlsx (kun læsning)."""
    if not path.exists():
        raise ToolError(f"Kan ikke finde {path}. Kør build.py for at oprette en tom skabelon.")
    openpyxl = _openpyxl()
    try:
        wb = openpyxl.load_workbook(path, data_only=True)
    except Exception as exc:  # noqa: BLE001 – openpyxl kaster mange typer
        raise ToolError(f"Kan ikke læse {path.name}: {exc}")
    ws = songs_sheet(wb)
    columns = header_columns(ws)
    rows: list[RawRow] = []
    for r in range(2, ws.max_row + 1):
        values = {}
        for name, col in columns.items():
            cell = ws.cell(row=r, column=col)
            value = cell.value
            # Et link indsat som 'Spotify' med hyperlink bagved: brug selve hyperlinket.
            if name in LINK_FIELDS and cell.hyperlink is not None and cell.hyperlink.target:
                looks_like_link = isinstance(value, str) and re.match(
                    r"\s*(https?://|spotify:|open\.spotify\.com|(www\.|m\.|music\.)?youtu)", value, re.I)
                if not looks_like_link:
                    value = cell.hyperlink.target
            values[name] = value
        if all(is_blank(v) for v in values.values()):
            continue
        rows.append(RawRow(r, values))
    wb.close()
    return rows


def lock_file(path: Path) -> Path:
    return path.with_name("~$" + path.name)


def ensure_closed(path: Path) -> None:
    if lock_file(path).exists():
        raise ToolError(
            f"{path.name} ser ud til at være åben i Excel. Gem og luk filen, og kør igen.\n"
            f"(Er Excel ikke åben, så slet den skjulte fil {lock_file(path).name} i samme mappe.)"
        )


def backup(path: Path, backups_dir: Path, keep: int = 30) -> Path:
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    target = backups_dir / f"{path.stem}-{stamp}{path.suffix}"
    shutil.copy2(path, target)
    old = sorted(backups_dir.glob(f"{path.stem}-*{path.suffix}"))
    for extra in old[:-keep]:
        extra.unlink(missing_ok=True)
    return target


# ---------------------------------------------------------------------------
# Registre (JSON-filer i data/)
# ---------------------------------------------------------------------------

def _today() -> str:
    return dt.date.today().isoformat()


def _read_json(path: Path, default):
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ToolError(f"{path} er beskadiget (ugyldig JSON, linje {exc.lineno}). Gendan den fra git.")


def _write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp.replace(path)


class IdRegistry:
    """Permanent register over alle udstedte kortnumre. Et nummer genbruges aldrig.

    Registret indeholder kun numre og datoer – ingen titler – så det kan ligge
    i et offentligt repository uden at afsløre svarene.
    """

    INFO = ("Permanent register over udstedte kortnumre i Tónatíð. Vedligeholdes af tools/build.py. "
            "Ret ikke manuelt, og slet ikke filen: den sikrer, at et kortnummer aldrig genbruges.")

    def __init__(self, path: Path, digits: int):
        self.path = path
        self.digits = digits
        data = _read_json(path, {})
        self.last_issued = int(data.get("last_issued", 0))
        self.issued: dict[str, str] = dict(data.get("issued", {}))
        self.retired: dict[str, str] = dict(data.get("retired", {}))
        if self.issued:
            self.last_issued = max(self.last_issued, max(int(i) for i in self.issued))
        self.dirty = False

    def known(self, card_id: str) -> bool:
        return card_id in self.issued

    def register(self, card_id: str) -> None:
        if card_id not in self.issued:
            self.issued[card_id] = _today()
            self.last_issued = max(self.last_issued, int(card_id))
            self.dirty = True

    def issue(self, floor: int = 0) -> str:
        number = max(self.last_issued, floor) + 1
        card_id = format_id(number, self.digits)
        while card_id in self.issued:  # bør aldrig ske, men vær sikker
            number += 1
            card_id = format_id(number, self.digits)
        self.issued[card_id] = _today()
        self.last_issued = number
        self.dirty = True
        return card_id

    def sync_presence(self, present: set[str]) -> tuple[list[str], list[str]]:
        """Markerer numre, der er forsvundet fra Excel, som 'retired' (og omvendt)."""
        retired = sorted((i for i in self.issued if i not in present and i not in self.retired), key=int)
        revived = sorted((i for i in self.retired if i in present), key=int)
        for i in retired:
            self.retired[i] = _today()
        for i in revived:
            del self.retired[i]
        if retired or revived:
            self.dirty = True
        return retired, revived

    def save(self) -> None:
        if not self.dirty and self.path.exists():
            return
        _write_json(self.path, {
            "_info": self.INFO,
            "last_issued": self.last_issued,
            "issued": dict(sorted(self.issued.items(), key=lambda kv: int(kv[0]))),
            "retired": dict(sorted(self.retired.items(), key=lambda kv: int(kv[0]))),
        })
        self.dirty = False


class PrintedRegister:
    """Hvilke kort er printet, hvornår og med hvilken adresse i QR-koden."""

    INFO = "Kort, der er printet (opdateres med generate_cards.py --mark-printed). Bruges af --new."

    def __init__(self, path: Path):
        self.path = path
        self.cards: dict[str, dict] = dict(_read_json(path, {}).get("cards", {}))

    def is_printed(self, card_id: str) -> bool:
        return card_id in self.cards

    def mark(self, ids, url: str) -> None:
        for card_id in ids:
            self.cards[card_id] = {"date": _today(), "url": url}

    def unmark(self, ids) -> list[str]:
        return [i for i in ids if self.cards.pop(i, None) is not None]

    def urls(self) -> Counter:
        return Counter(c.get("url", "") for c in self.cards.values())

    def save(self) -> None:
        _write_json(self.path, {"_info": self.INFO,
                                "cards": dict(sorted(self.cards.items(), key=lambda kv: int(kv[0])))})


class Snapshot:
    """Lokal (ikke offentlig) kopi af kunstner/titel/år pr. kortnummer.

    Bruges til at opdage, om rækker er blevet blandet ved en forkert sortering,
    og om et allerede printet kort har fået ændret tekst eller årstal.
    """

    def __init__(self, path: Path):
        self.path = path
        data = _read_json(path, {})
        self.last_build: dict[str, list] = data.get("last_build", {})
        self.at_print: dict[str, list] = data.get("at_print", {})

    @staticmethod
    def entry(song: "Song") -> list:
        return [song.artist, song.title, song.year]

    def update_build(self, songs: list["Song"]) -> None:
        self.last_build = {s.id: self.entry(s) for s in songs if s.id}

    def update_print(self, songs: list["Song"]) -> None:
        for s in songs:
            self.at_print[s.id] = self.entry(s)

    def save(self) -> None:
        _write_json(self.path, {
            "_info": "Lokal kontrolfil (ignoreres af git). Kan slettes uden skade.",
            "last_build": dict(sorted(self.last_build.items(), key=lambda kv: int(kv[0]))),
            "at_print": dict(sorted(self.at_print.items(), key=lambda kv: int(kv[0]))),
        })


# ---------------------------------------------------------------------------
# Tildeling af permanente ID'er
# ---------------------------------------------------------------------------

@dataclass
class AssignResult:
    assigned: list = field(default_factory=list)    # (række, id, "kunstner – titel")
    converted: list = field(default_factory=list)   # (række, id) tal → tekst
    registered: list = field(default_factory=list)  # id'er fundet i Excel, men ikke i registret
    retired: list = field(default_factory=list)     # id'er, der er forsvundet fra Excel
    revived: list = field(default_factory=list)     # id'er, der er kommet tilbage
    skipped_rows: list = field(default_factory=list)  # rækker med data men uden kunstner/titel
    saved: bool = False
    backup: Path | None = None


def assign_ids(cfg: Config, registry: IdRegistry, dry_run: bool = False) -> AssignResult:
    """Giver nye sange et permanent id og gemmer det i songs.xlsx som tekst.

    Eksisterende id'er røres aldrig (bortset fra at tal som 42 skrives som teksten
    '0042'). Nye numre tages altid efter det højeste nummer, der nogensinde er udstedt.
    """
    path = cfg.path("songs_xlsx")
    if not path.exists():
        raise ToolError(f"Kan ikke finde {path}")
    openpyxl = _openpyxl()
    wb = openpyxl.load_workbook(path)  # uden data_only, så evt. formler bevares ved gem
    ws = songs_sheet(wb)
    columns = header_columns(ws)
    id_col = columns["id"]
    result = AssignResult()
    present: dict[str, int] = {}
    pending: list[tuple[int, str]] = []
    fatal: list[str] = []

    for r in range(2, ws.max_row + 1):
        id_cell = ws.cell(row=r, column=id_col)
        values = {name: ws.cell(row=r, column=col).value for name, col in columns.items() if name != "id"}
        if is_blank(id_cell.value):
            if all(is_blank(v) for v in values.values()):
                continue
            if is_blank(values["artist"]) and is_blank(values["title"]):
                result.skipped_rows.append(r)
                continue
            label = f"{clean_text(values['artist']) or '?'} – {clean_text(values['title']) or '?'}"
            pending.append((r, label))
            continue
        card_id, error = parse_id(id_cell.value, cfg.digits)
        if error:
            fatal.append(f"række {r}: {error}")
            continue
        if card_id in present:
            fatal.append(f"id {card_id} står i både række {present[card_id]} og række {r}")
            continue
        present[card_id] = r
        if id_cell.value != card_id:
            result.converted.append((r, card_id))

    if fatal:
        raise ToolError("Der kan ikke tildeles id'er, før disse fejl er rettet i songs.xlsx:\n  - "
                        + "\n  - ".join(fatal))

    for card_id in sorted(present, key=int):
        if not registry.known(card_id):
            registry.register(card_id)
            result.registered.append(card_id)

    floor = max((int(i) for i in present), default=0)
    for r, label in pending:
        new_id = registry.issue(floor)
        result.assigned.append((r, new_id, label))
        present[new_id] = r

    result.retired, result.revived = registry.sync_presence(set(present))

    if (result.assigned or result.converted) and not dry_run:
        ensure_closed(path)
        result.backup = backup(path, cfg.path("backups_dir"))
        for r, card_id, *_ in result.assigned + result.converted:
            cell = ws.cell(row=r, column=id_col)
            cell.value = card_id
            cell.number_format = "@"
        try:
            wb.save(path)
        except PermissionError:
            raise ToolError(f"Kunne ikke gemme {path.name} – er filen åben i Excel?")
        result.saved = True
    wb.close()
    if not dry_run:
        registry.save()
    return result


# ---------------------------------------------------------------------------
# Sange og validering
# ---------------------------------------------------------------------------

@dataclass
class Song:
    row: int
    id: str | None = None
    artist: str | None = None
    title: str | None = None
    year: int | None = None
    spotify: str | None = None
    youtube: str | None = None
    album: str | None = None
    genre: str | None = None
    language: str | None = None
    source: str | None = None
    verified: bool = False
    notes: str | None = None
    errors: list = field(default_factory=list)    # gør sangen ufuldstændig
    warnings: list = field(default_factory=list)  # bør ses på, men sangen kan bruges

    @property
    def complete(self) -> bool:
        return self.id is not None and not self.errors

    @property
    def name(self) -> str:
        return f"{self.artist or '?'} – {self.title or '?'}"

    @property
    def ref(self) -> str:
        return f"{self.id or 'uden id'} (række {self.row})"


def parse_song(raw: RawRow, cfg: Config) -> Song:
    v = raw.values
    song = Song(row=raw.row)
    song.id, error = parse_id(v.get("id"), cfg.digits)
    if error:
        song.errors.append(error)
    elif song.id is None:
        song.errors.append("mangler id – tildeles ved næste build")
    song.artist = clean_text(v.get("artist"))
    song.title = clean_text(v.get("title"))
    if not song.artist:
        song.errors.append("mangler kunstner")
    if not song.title:
        song.errors.append("mangler titel")
    song.year, error = parse_year(v.get("year"), cfg.year_min, cfg.year_max)
    if error == "mangler årstal" and song.id in cfg.allow_missing_year:
        song.warnings.append("mangler årstal – kun med i demoen (vises som ? på testkortet)")
    elif error:
        song.errors.append(error)
    for service in SERVICES:
        if is_blank(v.get(service)):
            continue
        url, error = NORMALIZERS[service](v.get(service))
        if error:
            song.warnings.append(error + " – linket bruges ikke")
        else:
            setattr(song, service, url)
    if not song.spotify and not song.youtube:
        has_raw = any(not is_blank(v.get(s)) for s in SERVICES)
        song.errors.append("intet gyldigt musiklink" if has_raw else "mangler musiklink")
    for name in ("album", "genre", "language", "source", "notes"):
        setattr(song, name, clean_text(v.get(name)))
    song.verified = parse_bool(v.get("verified"))
    if cfg["validation"].get("require_verified") and not song.verified:
        song.errors.append("årstallet er ikke markeret som verificeret (påkrævet i config.json)")
    return song


@dataclass
class Duplicate:
    a: Song
    b: Song
    kind: str  # "dublet" eller "mulig dublet"
    score: float


@dataclass
class Validation:
    songs: list
    fatal: list = field(default_factory=list)        # stopper JSON og kort
    notices: list = field(default_factory=list)      # generelle advarsler
    duplicates: list = field(default_factory=list)   # Duplicate
    similar_artists: list = field(default_factory=list)  # (navn, navn, score)
    artist_variants: list = field(default_factory=list)  # [[(stavemåde, antal), …], …]

    @property
    def complete(self) -> list:
        return [s for s in self.songs if s.complete]

    @property
    def incomplete(self) -> list:
        return [s for s in self.songs if not s.complete]

    @property
    def ok(self) -> bool:
        return not self.fatal


def _ratio(a: str, b: str, threshold: float) -> float:
    m = difflib.SequenceMatcher(None, a, b)
    if m.real_quick_ratio() < threshold or m.quick_ratio() < threshold:
        return 0.0
    return m.ratio()


def find_duplicates(songs: list[Song], threshold: float) -> tuple[list[Duplicate], list[tuple]]:
    """Finder dubletter og næsten-dubletter (små stavefejl, accenter, parenteser)."""
    items = [(s, fold(s.artist), fold_title(s.title)) for s in songs if s.artist and s.title]
    by_artist: dict[str, list] = defaultdict(list)
    for item in items:
        by_artist[item[1]].append(item)

    artist_keys = sorted(by_artist)
    similar_artists = []
    neighbours: dict[str, set] = defaultdict(set)
    for i, a in enumerate(artist_keys):
        for b in artist_keys[i + 1:]:
            score = _ratio(a, b, threshold)
            if score >= threshold:
                neighbours[a].add(b)
                name_a = Counter(s.artist for s, *_ in by_artist[a]).most_common(1)[0][0]
                name_b = Counter(s.artist for s, *_ in by_artist[b]).most_common(1)[0][0]
                similar_artists.append((name_a, name_b, score))

    duplicates = []
    for a_key in artist_keys:
        group = by_artist[a_key]
        others = [it for b_key in sorted(neighbours[a_key]) for it in by_artist[b_key]]
        for i, (s1, ak1, tk1) in enumerate(group):
            for s2, ak2, tk2 in group[i + 1:] + others:
                if not tk1 or not tk2:
                    continue
                if tk1 == tk2:
                    exact = ak1 == ak2 and fold(s1.title) == fold(s2.title)
                    duplicates.append(Duplicate(s1, s2, "dublet" if exact else "mulig dublet", 1.0))
                    continue
                if re.findall(r"\d+", tk1) != re.findall(r"\d+", tk2):
                    continue  # 'Vísa 1' og 'Vísa 2' er forskellige sange
                score = _ratio(tk1, tk2, threshold)
                if score >= threshold:
                    duplicates.append(Duplicate(s1, s2, "mulig dublet", score))
    return duplicates, similar_artists


def find_artist_variants(songs: list[Song], threshold: float) -> list[list[tuple[str, int]]]:
    """Grupper af kunstnernavne, der nok er samme kunstner stavet forskelligt:
    'Terji & Føstufressar' / 'Terji & føstufressar', 'Faroe5' / 'Faroe 5' / 'Faoe5'."""
    spellings: dict[str, Counter] = defaultdict(Counter)
    for s in songs:
        if s.artist:
            spellings[fold(s.artist)][s.artist] += 1
    keys = sorted(spellings)
    parent = {k: k for k in keys}

    def root(k):
        while parent[k] != k:
            parent[k] = parent[parent[k]]
            k = parent[k]
        return k

    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if a.replace(" ", "") == b.replace(" ", "") or _ratio(a, b, threshold) >= threshold:
                parent[root(b)] = root(a)
    groups: dict[str, Counter] = defaultdict(Counter)
    for k in keys:
        groups[root(k)].update(spellings[k])
    variants = [sorted(c.items(), key=lambda kv: (-kv[1], kv[0])) for c in groups.values() if len(c) > 1]
    return sorted(variants, key=lambda v: fold(v[0][0]))


def validate(rows: list[RawRow], cfg: Config, registry: IdRegistry | None = None,
             printed: PrintedRegister | None = None, snapshot: Snapshot | None = None) -> Validation:
    songs = [parse_song(r, cfg) for r in rows]
    result = Validation(songs=songs)

    # Dublerede id'er stopper alt – det er uklart, hvilken sang kortet hører til.
    rows_by_id: dict[str, list] = defaultdict(list)
    for s in songs:
        if s.id:
            rows_by_id[s.id].append(s.row)
    for card_id, rws in sorted(rows_by_id.items()):
        if len(rws) > 1:
            result.fatal.append(f"id {card_id} bruges i flere rækker: {', '.join(map(str, rws))}")
    for s in songs:
        if s.errors and s.errors[0].startswith("ugyldigt id"):
            result.fatal.append(f"række {s.row}: {s.errors[0]}")

    # Samme link på flere kort
    for service in SERVICES:
        users: dict[str, list] = defaultdict(list)
        for s in songs:
            if getattr(s, service):
                users[getattr(s, service)].append(s)
        for url, group in users.items():
            if len(group) > 1:
                ids = ", ".join(x.ref for x in group)
                for x in group:
                    x.warnings.append(f"samme {service.capitalize()}-link som {ids}")

    threshold = float(cfg["validation"].get("similarity_threshold") or 0.86)
    result.duplicates, result.similar_artists = find_duplicates(songs, threshold)
    result.artist_variants = find_artist_variants(songs, threshold)

    if registry is not None:
        unknown = sorted((s.id for s in songs if s.id and not registry.known(s.id)), key=int)
        if unknown:
            result.notices.append("id'er i Excel, som ikke står i id-registret (registreres ved næste build): "
                                  + ", ".join(unknown))
        reused = sorted((s.id for s in songs if s.id and s.id in registry.retired), key=int)
        for card_id in reused:
            result.notices.append(
                f"id {card_id} var slettet fra Excel ({registry.retired[card_id]}) og er dukket op igen. "
                "Det er i orden, hvis det er den samme sang (fx fortrudt sletning) – "
                "men et gammelt nummer må aldrig gives til en ny sang.")

    by_id = {s.id: s for s in songs if s.id}
    if printed is not None:
        for card_id in sorted(printed.cards, key=int):
            song = by_id.get(card_id)
            if song is None:
                result.notices.append(f"kort {card_id} er printet, men findes ikke længere i songs.xlsx – "
                                      "QR-koden på kortet giver nu 'ukendt kortnummer'")
            elif not song.complete:
                result.notices.append(f"kort {card_id} er printet, men er nu ufuldstændigt "
                                      f"({'; '.join(song.errors)}) og er derfor ikke på hjemmesiden")
        permanent = cfg["website"].get("permanent_url") or ""
        for url, count in printed.urls().items():
            if permanent and url and base_url(url) != base_url(permanent):
                result.notices.append(f"{count} printede kort peger på {url}, men permanent_url er nu "
                                      f"{permanent}. De gamle kort virker kun, hvis den gamle adresse stadig virker.")

    if snapshot is not None:
        # Rækker blandet ved en forkert sortering? Tegn: et korts gamle sang står nu ved et andet
        # nummer, eller mange kort har skiftet kunstner/titel på én gang.
        pairs = {(fold(s.artist), fold_title(s.title)): s.id for s in songs if s.id and s.artist and s.title}
        changed, swapped = [], False
        for card_id, song in sorted(by_id.items()):
            old = snapshot.last_build.get(card_id)
            if old and old[0] and old[1] and song.artist and song.title:
                moved_to = pairs.get((fold(old[0]), fold_title(old[1])))
                if moved_to and moved_to != card_id:
                    swapped = True
                    changed.append(f"{card_id}: '{old[0]} – {old[1]}' står nu ved {moved_to}")
                elif (_ratio(fold(old[0]), fold(song.artist), 0) < 0.5
                      or _ratio(fold_title(old[1]), fold_title(song.title), 0) < 0.5):
                    changed.append(f"{card_id}: '{old[0]} – {old[1]}' → '{song.name}'")
            printed_as = snapshot.at_print.get(card_id)
            if printed_as and printed_as != Snapshot.entry(song):
                result.notices.append(
                    f"kort {card_id} er printet som '{printed_as[0]} – {printed_as[1]} ({printed_as[2]})', men "
                    f"er nu '{song.name} ({song.year})'. Genprint kortet: "
                    f"python3 tools/generate_cards.py --ids {card_id} --mark-printed")
        if swapped or len(changed) >= 3:
            result.notices.insert(0,
                f"{len(changed)} kort har skiftet sang siden sidste build – er rækkerne blevet blandet ved en "
                "sortering af kun én kolonne? Fortryd i Excel eller gendan en kopi fra data/backups/, før du "
                "printer. Eksempler: " + "; ".join(changed[:5]))
    return result


# ---------------------------------------------------------------------------
# Statistik og rapport
# ---------------------------------------------------------------------------

def statistics(val: Validation, cfg: Config) -> dict:
    songs = val.songs
    complete = val.complete
    decades_all = Counter((s.year // 10) * 10 for s in songs if s.year)
    decades_ok = Counter((s.year // 10) * 10 for s in complete if s.year)
    spellings: dict[str, Counter] = defaultdict(Counter)
    for s in songs:
        if s.artist:
            spellings[fold(s.artist)][s.artist] += 1
    artists = Counter({c.most_common(1)[0][0]: sum(c.values()) for c in spellings.values()})

    distribution = []
    for t in cfg["distribution_targets"]:
        lo = t.get("from") or 0
        hi = t.get("to") or 9999
        distribution.append({
            "label": t["label"], "target": int(t.get("target") or 0),
            "complete": sum(1 for s in complete if s.year and lo <= s.year <= hi),
            "all": sum(1 for s in songs if s.year and lo <= s.year <= hi),
        })
    return {
        "total": len(songs),
        "complete": len(complete),
        "incomplete": len(songs) - len(complete),
        "decades": {d: {"all": decades_all[d], "complete": decades_ok[d]} for d in sorted(decades_all)},
        "distribution": distribution,
        "artists": artists,
        "spotify": sum(1 for s in songs if s.spotify),
        "youtube": sum(1 for s in songs if s.youtube),
        "both": sum(1 for s in songs if s.spotify and s.youtube),
        "verified": sum(1 for s in songs if s.verified),
        "verified_complete": sum(1 for s in complete if s.verified),
    }


def _md_cell(text) -> str:
    return str(text).replace("|", "\\|")


def report_markdown(val: Validation, stats: dict, cfg: Config) -> str:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    name = cfg["game"]["name"]
    out = [f"# {name} – datarapport", "", f"Genereret {now} fra `{cfg.path('songs_xlsx').name}`.", ""]
    out += ["## Oversigt", "", "| | Antal |", "|---|---:|",
            f"| Sange i alt | {stats['total']} |",
            f"| Færdige (kommer på kort og hjemmeside) | {stats['complete']} |",
            f"| Ufuldstændige | {stats['incomplete']} |",
            f"| Med Spotify-link | {stats['spotify']} |",
            f"| Med YouTube-link | {stats['youtube']} |",
            f"| Med begge links | {stats['both']} |",
            f"| Verificerede udgivelsesår | {stats['verified']} |", ""]
    if val.fatal:
        out += ["## Fejl, der stopper opdateringen", ""] + [f"- {f}" for f in val.fatal] + [""]
    if stats["distribution"]:
        out += ["## Fordeling i forhold til målsætningen", "",
                "| Periode | Mål | Færdige | Mangler | Alle (inkl. ufuldstændige) |", "|---|---:|---:|---:|---:|"]
        for d in stats["distribution"]:
            out.append(f"| {d['label']} | {d['target']} | {d['complete']} | "
                       f"{max(0, d['target'] - d['complete'])} | {d['all']} |")
        tot_t = sum(d["target"] for d in stats["distribution"])
        tot_c = sum(d["complete"] for d in stats["distribution"])
        out += [f"| **I alt** | **{tot_t}** | **{tot_c}** | **{max(0, tot_t - tot_c)}** | |", ""]
    out += ["## Sange pr. årti", "", "| Årti | Færdige | Alle |", "|---|---:|---:|"]
    out += [f"| {d}'erne | {v['complete']} | {v['all']} |" for d, v in stats["decades"].items()] + [""]
    out += ["## Sange pr. kunstner", "", "| Kunstner | Antal |", "|---|---:|"]
    out += [f"| {_md_cell(a)} | {n} |" for a, n in sorted(stats["artists"].items(), key=lambda kv: (-kv[1], kv[0]))]
    out.append("")
    if val.incomplete:
        out += ["## Ufuldstændige sange (kommer ikke på kort endnu)", "", "| Kort | Række | Sang | Mangler |",
                "|---|---:|---|---|"]
        for s in val.incomplete:
            out.append(f"| {s.id or '–'} | {s.row} | {_md_cell(s.name)} | {_md_cell('; '.join(s.errors))} |")
        out.append("")
    warned = [s for s in val.songs if s.warnings]
    if warned:
        out += ["## Advarsler", "", "| Kort | Række | Sang | Advarsel |", "|---|---:|---|---|"]
        for s in warned:
            out.append(f"| {s.id or '–'} | {s.row} | {_md_cell(s.name)} | {_md_cell('; '.join(s.warnings))} |")
        out.append("")
    if val.duplicates:
        out += ["## Dubletter og mulige dubletter", "", "| Type | Sang A | Sang B | Lighed |", "|---|---|---|---:|"]
        for d in sorted(val.duplicates, key=lambda d: (d.kind != "dublet", -d.score)):
            out.append(f"| {d.kind} | {_md_cell(d.a.name)} ({d.a.ref}) | {_md_cell(d.b.name)} ({d.b.ref}) | "
                       f"{d.score:.0%} |")
        out.append("")
    if val.artist_variants:
        out += ["## Kunstnernavne skrevet på flere måder", "",
                "Navnet trykkes på kortene præcis som det står i Excel. Stav det ens, hvis det er samme "
                "kunstner (tallet er antal sange med hver stavemåde).", ""]
        out += ["- " + " / ".join(f"{_md_cell(n)} ({c})" for n, c in v) for v in val.artist_variants] + [""]
    if val.notices:
        out += ["## Bemærkninger", ""] + [f"- {n}" for n in val.notices] + [""]
    return "\n".join(out)


def print_summary(val: Validation, stats: dict, report_path: Path | None = None, limit: int = 15) -> None:
    print(f"  Sange i alt:            {stats['total']}")
    print(f"  Færdige:                {stats['complete']}")
    print(f"  Ufuldstændige:          {stats['incomplete']}")
    print(f"  Spotify-links:          {stats['spotify']}")
    print(f"  YouTube-links:          {stats['youtube']}")
    print(f"  Verificerede årstal:    {stats['verified']}")
    if stats["decades"]:
        print("  Pr. årti (færdige/alle): " + ", ".join(
            f"{d}'erne {v['complete']}/{v['all']}" for d, v in stats["decades"].items()))
    for title, items in (("FEJL (stopper)", val.fatal), ("Bemærkninger", val.notices)):
        if items:
            print(f"\n  {title}:")
            for item in items[:limit]:
                print(f"   - {item}")
            if len(items) > limit:
                print(f"   … og {len(items) - limit} mere (se rapporten)")
    if val.incomplete:
        print(f"\n  Ufuldstændige sange ({len(val.incomplete)}):")
        for s in val.incomplete[:limit]:
            print(f"   - {s.ref}: {s.name} – {'; '.join(s.errors)}")
        if len(val.incomplete) > limit:
            print(f"   … og {len(val.incomplete) - limit} mere (se rapporten)")
    warned = [s for s in val.songs if s.warnings]
    if warned:
        print(f"\n  Advarsler ({len(warned)} sange):")
        for s in warned[:limit]:
            print(f"   - {s.ref}: {'; '.join(s.warnings)}")
    if val.duplicates:
        print(f"\n  Dubletter/mulige dubletter: {len(val.duplicates)}")
        for d in sorted(val.duplicates, key=lambda d: (d.kind != "dublet", -d.score))[:limit]:
            print(f"   - {d.kind}: {d.a.name} ({d.a.ref}) ~ {d.b.name} ({d.b.ref})")
    if val.artist_variants:
        print(f"\n  Kunstnernavne skrevet på flere måder ({len(val.artist_variants)}) – stav dem ens, "
              "hvis det er samme kunstner:")
        for v in val.artist_variants[:limit]:
            print("   - " + " / ".join(f"{n} ({c})" for n, c in v))
        if len(val.artist_variants) > limit:
            print(f"   … og {len(val.artist_variants) - limit} mere (se rapporten)")
    if report_path:
        print(f"\n  Fuld rapport: {report_path}")


# ---------------------------------------------------------------------------
# JSON og filer til hjemmesiden
# ---------------------------------------------------------------------------

def site_json_text(songs: list[Song], fields: list[str]) -> str:
    """Én sang pr. linje: lille fil, læselige ændringer i git, UTF-8 med færøske tegn."""
    entries = sorted((s for s in songs if s.complete), key=lambda s: int(s.id))
    lines = []
    for s in entries:
        obj = {f: getattr(s, f) for f in fields}
        lines.append(f"{json.dumps(s.id)}:{json.dumps(obj, ensure_ascii=False, separators=(',', ':'))}")
    return "{\n" + ",\n".join(lines) + "\n}\n" if lines else "{}\n"


# ---- Kodede svar til "Spæl uttan kort" (website.play_without_cards)
#
# IKKE kryptering: afkodningen står i docs/app.js. Koden sørger kun for, at årstal, kunstner og
# titel ikke kan læses ved et hurtigt kig i filen. Skal svare nøjagtigt til decodeAnswer() i
# docs/app.js (fælles testvektor i tests/test_tools.py og tests/app.test.mjs).
ANSWERS_FILE = "answers.json"


def _answer_keystream(card_id: str, length: int) -> bytes:
    state = 0x811C9DC5                                   # FNV-1a af "tonatid:<id>"
    for b in f"tonatid:{card_id}".encode("utf-8"):
        state = ((state ^ b) * 0x01000193) & 0xFFFFFFFF
    out = bytearray()
    for _ in range(length):                              # LCG; den øverste byte bruges
        state = (state * 1103515245 + 12345) & 0xFFFFFFFF
        out.append(state >> 24)
    return bytes(out)


def encode_answer(card_id: str, year: int, artist: str, title: str) -> str:
    plain = json.dumps([year, artist, title], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    key = _answer_keystream(card_id, len(plain))
    return base64.b64encode(bytes(a ^ b for a, b in zip(plain, key))).decode("ascii")


def decode_answer(card_id: str, encoded: str) -> list:
    data = base64.b64decode(encoded)
    key = _answer_keystream(card_id, len(data))
    return json.loads(bytes(a ^ b for a, b in zip(data, key)).decode("utf-8"))


def answers_json_text(songs: list[Song]) -> str:
    """Én linje pr. kort, ligesom songs.json. Kun færdige sange."""
    entries = sorted((s for s in songs if s.complete), key=lambda s: int(s.id))
    lines = [f"{json.dumps(s.id)}:{json.dumps(encode_answer(s.id, s.year, s.artist, s.title))}"
             for s in entries]
    return "{\n" + ",\n".join(lines) + "\n}\n" if lines else "{}\n"


def full_json_text(songs: list[Song]) -> str:
    data = {}
    for s in sorted((s for s in songs if s.complete), key=lambda s: int(s.id)):
        data[s.id] = {f: getattr(s, f) for f in FIELDS if f != "id"}
    return json.dumps(data, ensure_ascii=False, indent=4) + "\n"


def write_if_changed(path: Path, text: str) -> bool:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == text:
        return False
    path.write_text(text, encoding="utf-8")
    return True


def site_config_js(cfg: Config) -> str:
    web = cfg["website"]
    data = {
        "name": cfg["game"]["name"],
        "subtitle": cfg["game"]["subtitle"],
        "defaultService": web["default_service"],
        "autoOrder": web["auto_order"],
        "fallbackDelayMs": int(web.get("fallback_delay_ms") or 1500),
        "dataUrl": "data/songs.json",
        "idDigits": cfg.digits,
        "playWithoutCards": bool(web.get("play_without_cards", True)),
        "answersUrl": "data/" + ANSWERS_FILE,
    }
    return ("// GENERERET af tools/build.py ud fra config.json – ret i config.json, ikke her.\n"
            "window.TONATID_CONFIG = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n")


def theme_css(cfg: Config) -> str:
    c = cfg["colors"]
    return ("/* GENERERET af tools/build.py ud fra config.json – ret farverne dér. */\n"
            f":root {{\n  --navy: {c['navy']};\n  --cream: {c['cream']};\n  --white: {c['white']};\n"
            f"  --red: {c['red']};\n  --muted: {c['muted']};\n}}\n")


# Logo-mærket: lydbølge-søjler formet som et færøsk fjeldlandskab over en rød tidslinje.
MARK_BARS = (0.34, 0.58, 0.86, 1.0, 0.64, 0.82, 0.44)


def mark_geometry(height: float) -> dict:
    """Fælles mål for logo-mærket (bruges både i SVG og i PDF)."""
    line_h = height * 0.10
    line_gap = height * 0.11
    bar_area = height - line_h - line_gap
    bar_w = height * 0.155
    bar_gap = height * 0.095
    n = len(MARK_BARS)
    width = n * bar_w + (n - 1) * bar_gap
    bars = [(i * (bar_w + bar_gap), line_h + line_gap, bar_w, f * bar_area) for i, f in enumerate(MARK_BARS)]
    return {"width": width, "height": height, "bars": bars, "bar_w": bar_w,
            "line": (0, 0, width, line_h)}


def mark_svg(bar_color: str, line_color: str, background: str | None = None, size: int = 64) -> str:
    """SVG af mærket. Med baggrund → favicon (afrundet firkant)."""
    g = mark_geometry(100)
    pad = 26 if background else 4
    vb_w, vb_h = g["width"] + 2 * pad, g["height"] + 2 * pad
    side = max(vb_w, vb_h)
    ox, oy = (side - g["width"]) / 2, (side - g["height"]) / 2
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {side:.1f} {side:.1f}" '
             f'width="{size}" height="{size}">']
    if background:
        parts.append(f'<rect width="{side:.1f}" height="{side:.1f}" rx="{side * 0.22:.1f}" fill="{background}"/>')
    for x, y, w, h in g["bars"]:
        top = oy + g["height"] - y - h
        parts.append(f'<rect x="{ox + x:.1f}" y="{top:.1f}" width="{w:.1f}" height="{h:.1f}" '
                     f'rx="{w / 2:.1f}" fill="{bar_color}"/>')
    lx, ly, lw, lh = g["line"]
    parts.append(f'<rect x="{ox + lx:.1f}" y="{oy + g["height"] - lh:.1f}" width="{lw:.1f}" height="{lh:.1f}" '
                 f'rx="{lh / 2:.1f}" fill="{line_color}"/>')
    parts.append("</svg>")
    return "".join(parts) + "\n"


def write_site_files(val: Validation, cfg: Config) -> dict:
    """Skriver data/songs.json, site-config.js, theme.css og ikoner til hjemmesiden."""
    site = cfg.path("site_dir")
    colors = cfg["colors"]
    changed = {
        "songs.json": write_if_changed(site / "data" / "songs.json",
                                       site_json_text(val.songs, cfg["website"]["public_fields"])),
        "site-config.js": write_if_changed(site / "site-config.js", site_config_js(cfg)),
        "theme.css": write_if_changed(site / "theme.css", theme_css(cfg)),
        "favicon.svg": write_if_changed(site / "assets" / "favicon.svg",
                                        mark_svg(colors["cream"], colors["red"], colors["navy"])),
        "mark.svg": write_if_changed(site / "assets" / "mark.svg", mark_svg(colors["cream"], colors["red"])),
    }
    answers = site / "data" / ANSWERS_FILE
    if cfg["website"].get("play_without_cards", True):
        changed[ANSWERS_FILE] = write_if_changed(answers, answers_json_text(val.songs))
    else:  # slået fra: ingen svar på hjemmesiden
        changed[ANSWERS_FILE] = answers.exists()
        answers.unlink(missing_ok=True)
    reports = cfg.path("reports_dir")
    write_if_changed(reports / "songs_full.json", full_json_text(val.songs))
    return changed


def write_report(val: Validation, stats: dict, cfg: Config) -> Path:
    path = cfg.path("reports_dir") / "rapport.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report_markdown(val, stats, cfg), encoding="utf-8")
    return path


def parse_id_selection(text: str, digits: int) -> list[str]:
    """'0001, 0005-0010 12' → ['0001', '0005', …, '0010', '0012']"""
    ids: list[str] = []
    for part in re.split(r"[,\s;]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d{1,8})\s*[-–]\s*(\d{1,8})", part)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if a < 1 or b < a:
                raise ToolError(f"ugyldigt interval '{part}'")
            if b - a > 100000:
                raise ToolError(f"intervallet '{part}' er for stort")
            ids.extend(format_id(n, digits) for n in range(a, b + 1))
            continue
        card_id, error = parse_id(part, digits)
        if error or card_id is None:
            raise ToolError(f"ugyldigt kortnummer '{part}'")
        ids.append(card_id)
    return list(dict.fromkeys(ids))


def ensure_songs_file(cfg: Config) -> bool:
    """Opretter en tom skabelon, hvis songs.xlsx ikke findes. True = oprettet nu."""
    path = cfg.path("songs_xlsx")
    if path.exists():
        return False
    create_template(path)
    return True


def load_and_validate(cfg: Config, registry: IdRegistry | None = None) -> Validation:
    registry = registry or IdRegistry(cfg.path("id_registry"), cfg.digits)
    rows = load_rows(cfg.path("songs_xlsx"))
    return validate(rows, cfg, registry=registry, printed=PrintedRegister(cfg.path("printed_registry")),
                    snapshot=Snapshot(cfg.path("snapshot")))


def cli(main) -> None:
    """Kør et script: ToolError vises som en kort fejlbesked i stedet for en traceback."""
    try:
        sys.exit(main() or 0)
    except ToolError as exc:
        print(f"\nFEJL: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        sys.exit(130)
