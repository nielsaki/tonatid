#!/usr/bin/env python3
"""Slå sangene op i Spotify: udgivelsesår, album og officielle navne (valgfrit, kun lokalt).

Hjemmesiden bruger ALDRIG Spotifys API. Dette værktøj kører kun på din egen computer og
kræver en Spotify-udviklerapp – se README, afsnittet "Spotify-opslag".

    python3 tools/spotify_lookup.py --check          # vis, hvad der ville ske – skriv intet
    python3 tools/spotify_lookup.py                  # udfyld TOMME felter: år, album, kilde
    python3 tools/spotify_lookup.py --apply-names    # … og ret kunstnernavne efter Spotify
    python3 tools/spotify_lookup.py --ids 0003-0040  # kun nogle kort
    python3 tools/spotify_lookup.py --refresh        # spørg Spotify igen (ellers bruges cachen)

VIGTIGT: Spotifys udgivelsesdato er datoen for den udgivelse, sangen ligger på – ikke
nødvendigvis sangens oprindelige år. Opsamlinger, genudgivelser og gamle sange, der først er
lagt på Spotify senere, giver ofte et for sent årstal. Derfor:
  * udfyldes årstallet kun, når feltet er tomt – og aldrig fra en opsamling, genudgivelse
    eller en særlig version (live, remix, remaster …),
  * søges der efter andre udgivelser af samme sang, og den ældste bruges,
  * skrives "ikke verificeret" i kolonnen source, og kolonnen verified røres aldrig,
  * står alle årstal fra Spotify i reports/spotify.md, så du kan gennemgå dem.
"""
from __future__ import annotations

import argparse
import base64
import datetime as dt
import difflib
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core  # noqa: E402
from core import ToolError  # noqa: E402

TOKEN_URL = "https://accounts.spotify.com/api/token"
API_URL = "https://api.spotify.com/v1"
SEARCH_LIMIT = 10          # Spotifys maksimum for udviklerapps siden februar 2026
TRACK_ID = re.compile(r"open\.spotify\.com/track/([A-Za-z0-9]{22})")
SOURCE_PREFIX = "Spotify:"
NOTE_PREFIX = "Spotify-tjek:"
RENAMED_PREFIX = "Rettet efter Spotify:"

# Udgivelser, hvis dato sjældent er sangens oprindelige år.
COMPILATION_WORDS = re.compile(
    r"best\s+of|greatest|\bhits\b|collection|anthology|essential|\bgold\b|samling|samlede|"
    r"úrval|\burval\b|tað\s+besta|tey\s+bestu|\bbestu\b|\bsavn\b|\b\d+\s*ár\b|jubil|anniversary|"
    r"remaster|deluxe|edition|\blive\b|konsert|koncert", re.I)
# Særlige versioner af en sang (et andet år end originalen).
VERSION_WORDS = re.compile(
    r"remaster|\blive\b|remix|\bmix\b|version|\bedit\b|acoustic|akustisk|\bdemo\b|instrumental|"
    r"nýupptøka|re-?record|karaoke|unplugged|\bmono\b|\bstereo\b", re.I)
HARMLESS_TAGS = re.compile(r"single version|radio edit|original (?:version|mix)|^feat|^ft\.|^with ", re.I)
ARTIST_SEPARATORS = re.compile(
    r"(\s*(?:,|&|\+|/|\s-\s|\bog\b|\band\b|\bfeat\.?|\bft\.|\bx\b|\bvs\.?|\bwith\b)\s*)", re.I)
TYPE_NAMES = {"album": "album", "single": "single/EP", "compilation": "opsamling"}

CREDENTIALS_HELP = """Spotify-nøglerne mangler. Sådan får du dem (gratis, men ejeren af appen skal have Spotify Premium):
  1. Log ind på https://developer.spotify.com/dashboard og vælg "Create app".
  2. Udfyld navn og beskrivelse. Feltet Redirect URI er påkrævet, men bruges ikke her –
     skriv fx http://127.0.0.1:8888/callback. Sæt flueben ved "Web API" og gem.
  3. Åbn appens "Settings" og kopiér "Client ID" og "Client secret".
  4. Indsæt dem i {path}{created}
     – eller sæt dem i terminalen: export SPOTIFY_CLIENT_ID=… SPOTIFY_CLIENT_SECRET=…
Nøglerne er hemmelige: del dem aldrig (heller ikke i en chat), og læg dem aldrig i git."""


class RequestError(Exception):
    """En enkelt forespørgsel fejlede (fx et ugyldigt id) – resten af kørslen fortsætter."""


# ---------------------------------------------------------------------------
# Nøgler
# ---------------------------------------------------------------------------

def is_git_ignored(path: Path) -> bool | None:
    """True/False = om git ignorerer filen; None = ikke et git-repository (eller git mangler)."""
    try:
        result = subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=path.parent,
                                capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 1: False}.get(result.returncode)


def load_credentials(cfg: core.Config) -> tuple[str, str]:
    client_id = (os.environ.get("SPOTIFY_CLIENT_ID") or "").strip()
    secret = (os.environ.get("SPOTIFY_CLIENT_SECRET") or "").strip()
    if client_id and secret:
        return client_id, secret
    path = cfg.path("spotify_credentials")
    created = ""
    if path.exists():
        if is_git_ignored(path) is False:
            raise ToolError(f"{path.name} står ikke i .gitignore. Tilføj den, før du gemmer nøgler i den – "
                            "ellers kan de ende i det offentlige repository.")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ToolError(f"{path.name} er ikke gyldig JSON (linje {exc.lineno}): {exc.msg}")
        client_id = str(data.get("client_id") or "").strip()
        secret = str(data.get("client_secret") or "").strip()
        if client_id and secret:
            return client_id, secret
    elif is_git_ignored(path):
        path.write_text(json.dumps({
            "_hjaelp": "HEMMELIGT. Nøgler fra developer.spotify.com/dashboard. Står i .gitignore – del aldrig filen.",
            "client_id": "", "client_secret": "",
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        created = " (filen er oprettet nu og står i .gitignore)"
    raise ToolError(CREDENTIALS_HELP.format(path=path, created=created))


# ---------------------------------------------------------------------------
# HTTP og Spotify Web API
# ---------------------------------------------------------------------------

CA_BUNDLES = ("/etc/ssl/cert.pem",                       # macOS (Apples liste)
              "/etc/ssl/certs/ca-certificates.crt",     # Debian/Ubuntu
              "/etc/pki/tls/certs/ca-bundle.crt")       # Fedora/RHEL
_ssl_context: ssl.SSLContext | None = None


def ssl_context() -> ssl.SSLContext:
    """HTTPS med certifikatkontrol. Python fra python.org på macOS har ingen rodcertifikater, før man
    kører 'Install Certificates.command' – så bruges certifi (hvis installeret) eller systemets liste.
    Kontrollen slås aldrig fra."""
    global _ssl_context
    if _ssl_context is None:
        ctx = ssl.create_default_context()
        if not ctx.cert_store_stats().get("x509_ca") and not ctx.get_ca_certs():
            try:
                import certifi
                ctx.load_verify_locations(certifi.where())
            except ImportError:
                for bundle in CA_BUNDLES:
                    if os.path.exists(bundle):
                        ctx.load_verify_locations(bundle)
                        break
        _ssl_context = ctx
    return _ssl_context


def urllib_transport(method: str, url: str, headers: dict, body: bytes | None):
    """(status, headers med små bogstaver, body). Kan udskiftes i testene."""
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20, context=ssl_context()) as resp:
            return resp.status, {k.lower(): v for k, v in resp.headers.items()}, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in (exc.headers or {}).items()}, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, ssl.SSLCertVerificationError):
            raise ToolError(f"Spotifys HTTPS-certifikat kunne ikke kontrolleres ({reason.verify_message}). Bruger du "
                            "Python fra python.org, så dobbeltklik på 'Install Certificates.command' i mappen "
                            "/Applications/Python 3.x/ og prøv igen.")
        raise ToolError(f"Kunne ikke kontakte Spotify ({reason}). Er du på nettet?")


def _json(body: bytes, default=None):
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        if default is not None:
            return default
        raise ToolError("Uventet svar fra Spotify (ikke JSON).")


class SpotifyClient:
    def __init__(self, client_id: str, client_secret: str, transport=urllib_transport,
                 sleep=time.sleep, pause: float = 0.2):
        self.client_id = client_id
        self.client_secret = client_secret
        self.transport = transport
        self.sleep = sleep
        self.pause = pause
        self.token: str | None = None
        self.calls = 0

    def _authorize(self) -> None:
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        status, _, body = self.transport(
            "POST", TOKEN_URL,
            {"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
            b"grant_type=client_credentials")
        if status in (400, 401):
            raise ToolError("Spotify afviste nøglerne (Client ID / Client secret). "
                            "Tjek dem under appens Settings på developer.spotify.com/dashboard.")
        if status != 200:
            raise ToolError(f"Login hos Spotify fejlede (HTTP {status}). Prøv igen senere.")
        self.token = _json(body).get("access_token")
        if not self.token:
            raise ToolError("Spotify sendte intet adgangstoken.")

    def get(self, path: str, params: dict | None = None) -> dict | None:
        """GET mod Web API. None = 404 (findes ikke)."""
        if self.token is None:
            self._authorize()
        url = API_URL + path + ("?" + urllib.parse.urlencode(params) if params else "")
        refreshed, retries = False, 0
        while True:
            if self.calls and self.pause:
                self.sleep(self.pause)
            self.calls += 1
            status, headers, body = self.transport(
                "GET", url, {"Authorization": f"Bearer {self.token}", "Accept": "application/json"}, None)
            if status == 200:
                return _json(body)
            if status == 404:
                return None
            if status == 401 and not refreshed:      # token udløbet
                refreshed = True
                self._authorize()
                continue
            if status == 429:
                if "QUOTA_EXCEEDED" in body.decode("utf-8", "replace"):
                    raise ToolError("Spotify-kvoten for din udviklerkonto er brugt op (QUOTA_EXCEEDED). Prøv igen "
                                    "senere – svarene indtil nu er gemt, så der fortsættes, hvor der slap.")
                retries += 1
                if retries > 4:
                    raise ToolError("Spotify afviser stadig for mange forespørgsler (429). Prøv igen om lidt – "
                                    "svarene indtil nu er gemt.")
                try:
                    wait = float(headers.get("retry-after") or 2 ** retries)
                except ValueError:
                    wait = 2 ** retries
                self.sleep(min(60.0, max(1.0, wait)))
                continue
            if status >= 500 and retries < 2:
                retries += 1
                self.sleep(2.0 * retries)
                continue
            if status == 403:
                raise ToolError(
                    "Spotify nægtede adgang (403). Mulige årsager: appens ejer har ikke (længere) Spotify Premium, "
                    "appen er ikke sat op til Web API, eller Spotify har ændret reglerne for udviklerapps. "
                    "Se developer.spotify.com/dashboard.")
            message = _json(body, default={}).get("error", {})
            message = message.get("message") if isinstance(message, dict) else message
            raise RequestError(f"HTTP {status}" + (f": {message}" if message else ""))


def slim_track(t: dict) -> dict:
    """Kun de felter, vi bruger (holder cachen lille og uafhængig af Spotifys ekstra felter)."""
    album = t.get("album") or {}
    return {
        "id": t.get("id"),
        "name": t.get("name") or "",
        "artists": [{"id": a.get("id"), "name": a.get("name") or ""} for a in t.get("artists") or []],
        "album": {
            "name": album.get("name") or "",
            "album_type": (album.get("album_type") or "").lower(),
            "release_date": album.get("release_date") or "",
        },
        "isrc": (t.get("external_ids") or {}).get("isrc"),
        "is_playable": t.get("is_playable"),
    }


class Cache:
    """Svar fra Spotify gemmes lokalt (data/spotify_cache.local.json), så en ny kørsel er gratis."""

    def __init__(self, path: Path):
        self.path = path
        self.data = {"version": 1, "tracks": {}, "searches": {}}
        if path.exists():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if loaded.get("version") == 1:
                    self.data.update(loaded)
            except (json.JSONDecodeError, AttributeError):
                pass  # en ødelagt cache spørger bare Spotify igen
        self.dirty = False

    def save(self) -> None:
        if self.dirty:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                 encoding="utf-8")
            self.dirty = False


class Lookup:
    """Henter sange og andre udgivelser af dem – fra cachen, eller fra Spotify, når det er nødvendigt."""

    def __init__(self, cache: Cache, client_factory, market: str = "", refresh: bool = False):
        self.cache = cache
        self.client_factory = client_factory
        self.market = market
        self.refresh = refresh
        self._client = None
        self._fresh: set[str] = set()   # nøgler, der allerede er hentet i denne kørsel
        self.notices: list[str] = []

    @property
    def client(self) -> SpotifyClient:
        if self._client is None:
            self._client = self.client_factory()   # nøgler kræves først her
        return self._client

    def _params(self, **params) -> dict:
        if self.market:
            params["market"] = self.market
        return params

    def _use_cache(self, key: str) -> bool:
        return key in self._fresh or not self.refresh

    def track(self, track_id: str) -> dict | None:
        key = f"{self.market}|{track_id}"
        tracks = self.cache.data["tracks"]
        if key in tracks and self._use_cache(key):
            entry = tracks[key]
            return None if entry.get("missing") else entry
        data = self.client.get(f"/tracks/{track_id}", self._params())
        entry = slim_track(data) if data else {"missing": True}
        entry["fetched"] = dt.date.today().isoformat()
        tracks[key] = entry
        self._fresh.add(key)
        self.cache.dirty = True
        return None if entry.get("missing") else entry

    def versions(self, track: dict) -> list[dict]:
        """Andre udgivelser af samme sang (samme kunstner og titel) – fx det oprindelige album."""
        artist = track["artists"][0]["name"] if track.get("artists") else ""
        title = base_title(track.get("name") or "")
        if not artist or not title:
            return []
        key = f"{self.market}|{core.fold(artist)}|{core.fold_title(title)}"
        searches = self.cache.data["searches"]
        if key in searches and self._use_cache(key):
            return searches[key]
        try:
            data = self.client.get("/search", self._params(
                q=f'track:"{title}" artist:"{artist}"', type="track", limit=SEARCH_LIMIT))
        except RequestError as exc:
            self.notices.append(f"søgning efter '{artist} – {title}' fejlede ({exc}); kun det linkede nummer er brugt")
            return []
        items = ((data or {}).get("tracks") or {}).get("items") or []
        searches[key] = [slim_track(t) for t in items if t]
        self._fresh.add(key)
        self.cache.dirty = True
        return searches[key]


# ---------------------------------------------------------------------------
# Sammenligning (ren logik – testes uden netværk)
# ---------------------------------------------------------------------------

def _nospace(text: str) -> str:
    return core.fold(text).replace(" ", "")


def _ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _non_ascii(text: str) -> int:
    """Antal ikke-ASCII-BOGSTAVER (ð, ø, á …) – tegn som ´ ’ … tæller ikke."""
    return sum(1 for ch in text if ord(ch) > 127 and ch.isalpha())


def _words(text: str) -> set[str]:
    return set(core.fold(text).split())


def version_tag(name: str) -> str | None:
    """'Ljóðmynd - Live' → 'Live'. Harmløse tilføjelser som 'Radio Edit' tæller ikke."""
    tags = re.findall(r"\(([^)]*)\)|\[([^\]]*)\]", name or "")
    tags = [a or b for a, b in tags]
    if " - " in (name or ""):
        tags.append(name.split(" - ", 1)[1])
    for tag in tags:
        tag = tag.strip()
        if VERSION_WORDS.search(tag) and not HARMLESS_TAGS.search(tag):
            return tag
    return None


def base_title(name: str) -> str:
    """Titlen uden Spotifys tilføjelser som '(Live)' og ' - Remastered 2011' (men med accenter og store bogstaver)."""
    text = name or ""
    if " - " in text:
        head, tail = text.split(" - ", 1)
        if (VERSION_WORDS.search(tail) or HARMLESS_TAGS.search(tail)
                or re.match(r"(from|fra|frá|úr|bonus)\b", tail, re.I)):
            text = head
    text = re.sub(r"\s*[(\[](?:[^)\]]*(?:remaster|live|version|edit|mix|feat|ft\.|with|demo|mono|stereo|bonus|"
                  r"duett?|saman við|við )[^)\]]*)[)\]]", "", text, flags=re.I)
    text = re.sub(r"\s*(\.\.\.|…)\s*$", "", text)
    return core.clean_text(text) or ""


def _prefer(user: str, spotify: str) -> str | None:
    """Samme navn (bortset fra store/små bogstaver, mellemrum eller accenter): skal Spotifys stavemåde bruges?"""
    if user == spotify:
        return None
    if spotify.isupper() and len(spotify) > 3 and not user.isupper():
        return None   # 'DYNAMIT' er en stilisering – behold din skrivemåde
    if user.casefold() != spotify.casefold() and _non_ascii(spotify) < _non_ascii(user):
        return None   # Spotify har tabt accenterne (ø, á, ð …) – behold din
    return spotify


def _related_name(user: str, names: list[str]) -> str | None:
    """Et Spotify-navn, hvor alle ord i det korteste navn står i det længste – fx 'Chase' og 'Chase FO'.
    Kræver mindst ét ord på 3+ bogstaver, så 'P' alene ikke matcher."""
    uw = _words(user)
    for name in names:
        nw = _words(name)
        small = uw if len(uw) <= len(nw) else nw
        if small and (uw <= nw or nw <= uw) and any(len(w) >= 3 for w in small) and uw != nw:
            return name
    return None


@dataclass
class Comparison:
    status: str                      # same | match (stavemåde) | similar (mulig stavefejl) | different
    suggestion: str | None = None
    info: list = field(default_factory=list)


def compare_artist(user: str, spotify_names: list[str]) -> Comparison:
    names = [n for n in spotify_names if n]
    if not user or not names:
        return Comparison("same")
    by_key = {_nospace(n): n for n in names}
    whole = by_key.get(_nospace(user))
    if whole is not None:                           # fx 'Elin & Kári' er ét navn på Spotify
        others = [n for n in names if n != whole]
        info = [f"Spotify nævner også: {', '.join(others)}"] if others else []
        suggestion = _prefer(user, whole)
        return Comparison("match" if suggestion else "same", suggestion, info)
    tokens = ARTIST_SEPARATORS.split(user)
    out, used, matched, similar, aliases = list(tokens), set(), 0, 0, []
    for i in range(0, len(tokens), 2):
        key = _nospace(tokens[i])
        if not key:
            continue
        if key in by_key:
            out[i] = _prefer(tokens[i], by_key[key]) or tokens[i]
            used.add(by_key[key])
            matched += 1
            continue
        related = _related_name(tokens[i], names)
        if related:
            used.add(related)
            matched += 1
            if _nospace(related) != key:
                aliases.append(related)
            continue
        best = max(names, key=lambda n: _ratio(key, _nospace(n)))
        if _ratio(key, _nospace(best)) >= 0.8:
            out[i] = best
            used.add(best)
            similar += 1
    if not matched and not similar:
        best = max(names, key=lambda n: _ratio(_nospace(user), _nospace(n)))
        if _ratio(_nospace(user), _nospace(best)) >= 0.8:
            return Comparison("similar", best)
        return Comparison("different")
    info = [f"Spotify kalder kunstneren '{a}'" for a in aliases]
    missing = [n for n in names if n not in used]
    if missing:
        info.append(f"Spotify nævner også: {', '.join(missing)}")
    suggestion = "".join(out)
    if suggestion == user:
        return Comparison("same", None, info)
    return Comparison("similar" if similar else "match", suggestion, info)


def compare_title(user: str, spotify_name: str) -> Comparison:
    """Titler rettes aldrig automatisk: Spotifys titler har tit stavefejl ('Contry'), 'Hvert Ord Med Stort'
    og tilføjelser. suggestion er derfor kun Spotifys titel til gennemsyn."""
    if not user or not spotify_name:
        return Comparison("same")
    base = base_title(spotify_name)
    fu, fs = core.fold_title(user).replace(" ", ""), core.fold_title(base).replace(" ", "")
    if not fu or not fs:
        return Comparison("same")
    if fu == fs:
        # Samme bogstaver. Nævn det kun, hvis Spotify har accenter (ð, ø, á …), som din titel mangler.
        if _non_ascii(base) > _non_ascii(user):
            return Comparison("match", spotify_name)
        return Comparison("same")
    if _ratio(fu, fs) >= 0.75:
        return Comparison("similar", spotify_name)
    if fu in fs or fs in fu:
        return Comparison("same", None, [f"Spotify skriver titlen '{spotify_name}'"])
    return Comparison("different")


def release_year(track: dict) -> int | None:
    m = re.match(r"(\d{4})", (track.get("album") or {}).get("release_date") or "")
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def doubtful_release(track: dict) -> str | None:
    """Hvorfor udgivelsens dato nok ikke er sangens oprindelige år – eller None."""
    album = track.get("album") or {}
    if album.get("album_type") == "compilation":
        return f"opsamlingen '{album.get('name')}'"
    if COMPILATION_WORDS.search(album.get("name") or ""):
        return f"'{album.get('name')}' (ligner en opsamling/genudgivelse)"
    tag = version_tag(track.get("name") or "")
    if tag:
        return f"en særlig version ('{tag}')"
    return None


def same_song(a: dict, b: dict) -> bool:
    ids_a = {x.get("id") for x in a.get("artists") or [] if x.get("id")}
    ids_b = {x.get("id") for x in b.get("artists") or [] if x.get("id")}
    if not ids_a & ids_b:
        return False
    return (core.fold_title(base_title(a.get("name"))).replace(" ", "")
            == core.fold_title(base_title(b.get("name"))).replace(" ", ""))


def _release(track: dict) -> str:
    album = track["album"]
    kind = TYPE_NAMES.get(album.get("album_type"), album.get("album_type") or "udgivelse")
    return f"'{album.get('name')}' ({kind}, {album.get('release_date')})"


@dataclass
class Finding:
    song: core.Song
    track: dict | None = None
    chosen: dict | None = None                       # udgivelsen, årstallet kommer fra
    spotify_year: int | None = None
    fill: dict = field(default_factory=dict)         # felt → værdi (kun tomme felter)
    names: dict = field(default_factory=dict)        # kun "artist" → (forslag, slags); rettes med --apply-names
    title_hint: tuple | None = None                  # (Spotifys titel, slags) – rettes aldrig automatisk
    problems: list = field(default_factory=list)     # bør tjekkes: forkert link? fjernet?
    year_notes: list = field(default_factory=list)   # hvorfor årstallet ikke blev udfyldt
    info: list = field(default_factory=list)
    error: str | None = None

    @property
    def note(self) -> str:
        return "; ".join(self.problems + self.year_notes)


def analyze(song: core.Song, track: dict | None, versions: list[dict], cfg: core.Config,
            market: str = "") -> Finding:
    f = Finding(song, track)
    if track is None:
        f.problems.append("findes ikke på Spotify – fjernet, eller forkert link")
        return f
    spotify_artists = [a["name"] for a in track.get("artists") or []]
    artist = compare_artist(song.artist or "", spotify_artists)
    title = compare_title(song.title or "", track.get("name") or "")
    if artist.status == "different":
        f.problems.append(f"Spotify siger kunstner '{', '.join(spotify_artists)}' – forkert link eller en coverversion?")
    elif artist.suggestion:
        f.names["artist"] = (artist.suggestion, artist.status)
    if title.status == "different":
        f.problems.append(f"Spotify siger titel '{track.get('name')}' – forkert link?")
    elif title.suggestion:
        f.title_hint = (title.suggestion, title.status)
    f.info += artist.info + title.info
    if market and track.get("is_playable") is False:
        f.problems.append(f"kan ikke afspilles i {market} på Spotify")

    # Årstal: den ældste troværdige udgivelse af samme sang.
    candidates = [track] + [v for v in versions if v.get("id") != track.get("id") and same_song(track, v)]
    dated = [(release_year(c), c) for c in candidates]
    dated = [(y, c) for y, c in dated if y and cfg.year_min <= y <= cfg.year_max]
    trusted = sorted(((y, c) for y, c in dated if not doubtful_release(c)),
                     key=lambda yc: (yc[0], yc[1]["album"]["release_date"]))
    doubtful = sorted(((y, c) for y, c in dated if doubtful_release(c)), key=lambda yc: yc[0])
    if not dated:
        f.year_notes.append("Spotify har ingen brugbar udgivelsesdato")
        return f
    if not trusted:
        y, c = doubtful[0]
        f.year_notes.append(f"kun fundet på {doubtful_release(c)} fra {c['album']['release_date']} – "
                            f"sangen er altså fra {y} eller før; find det oprindelige år")
        return f
    year, chosen = trusted[0]
    f.spotify_year, f.chosen = year, chosen
    older = [(y, c) for y, c in doubtful if y < year]
    if song.verified:
        if song.year and song.year != year:
            f.info.append(f"Excel siger {song.year} (verificeret), Spotify {year} {_release(chosen)}")
        return f
    if song.year:
        if song.year != year:
            f.info.append(f"Excel siger {song.year}, Spotify {year} {_release(chosen)} – tjek, hvis du er i tvivl")
        return f
    if older:
        y, c = older[0]
        f.year_notes.append(f"{doubtful_release(c)} er fra {c['album']['release_date']} – før {_release(chosen)}; "
                            "find det oprindelige år")
        return f
    if f.problems:
        f.year_notes.append(f"årstal ikke udfyldt, fordi linket måske er forkert (Spotify: {year})")
        return f
    f.fill["year"] = year
    if not song.album:
        f.fill["album"] = chosen["album"]["name"]
    source = f"{SOURCE_PREFIX} {_release(chosen)}"
    if chosen.get("id") != track.get("id"):
        source += f", fundet ved søgning – dit link er {_release(track)}"
    source += " – ikke verificeret"
    if not song.source or song.source.startswith(SOURCE_PREFIX):
        f.fill["source"] = source
    else:
        f.fill["source"] = f"{song.source} | {source}"
    return f


def set_note(notes: str | None, text: str, prefix: str = NOTE_PREFIX) -> str | None:
    """Erstatter vores egen bemærkning i notes – resten af dine noter bevares."""
    parts = [p.strip() for p in (notes or "").split(" | ")
             if p.strip() and not p.strip().startswith(prefix)]
    if text:
        parts.append(f"{prefix} {text}")
    return " | ".join(parts) or None


# ---------------------------------------------------------------------------
# Kørsel
# ---------------------------------------------------------------------------

@dataclass
class RunResult:
    findings: list
    skipped: list
    notices: list
    report: Path
    written: dict = field(default_factory=dict)
    backup: Path | None = None


def write_changes(cfg: core.Config, findings: list[Finding], apply_names: bool) -> tuple[dict, Path | None]:
    path = cfg.path("songs_xlsx")
    planned = []
    for f in findings:
        if f.error:
            continue   # opslaget fejlede – rør ikke rækken (heller ikke en gammel bemærkning)
        updates = dict(f.fill)
        renamed = []
        if apply_names:
            for name, (value, _kind) in f.names.items():
                updates[name] = value
                renamed.append(f"{'kunstner' if name == 'artist' else 'titel'} var '{getattr(f.song, name)}'")
        notes = set_note(f.song.notes, f.note)
        if renamed:
            notes = set_note(notes, "; ".join(renamed), RENAMED_PREFIX)
        if notes != f.song.notes:
            updates["notes"] = notes
        if updates:
            planned.append((f.song.id, updates))
    counts = {"year": 0, "album": 0, "source": 0, "artist": 0, "title": 0, "notes": 0}
    if not planned:
        return counts, None
    core.ensure_closed(path)
    backup = core.backup(path, cfg.path("backups_dir"))
    wb = core._openpyxl().load_workbook(path)
    ws = core.songs_sheet(wb)
    cols = core.header_columns(ws)
    rows = {}
    for r in range(2, ws.max_row + 1):
        card_id, _ = core.parse_id(ws.cell(row=r, column=cols["id"]).value, cfg.digits)
        if card_id:
            rows[card_id] = r
    for card_id, updates in planned:
        r = rows.get(card_id)
        if r is None:
            continue
        for name, value in updates.items():
            cell = ws.cell(row=r, column=cols[name])
            if name in ("year", "album") and not core.is_blank(cell.value):
                continue   # udfyldt i mellemtiden – overskriv aldrig
            cell.value = value
            counts[name] += 1
    try:
        wb.save(path)
    except PermissionError:
        raise ToolError(f"Kunne ikke gemme {path.name} – er filen åben i Excel?")
    return counts, backup


def _md(text) -> str:
    return str(text).replace("|", "\\|")


def report_markdown(result: RunResult, cfg: core.Config, market: str, check: bool, apply_names: bool) -> str:
    now = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    findings = result.findings
    filled = [f for f in findings if "year" in f.fill]
    not_filled = [f for f in findings if f.year_notes]
    problems = [f for f in findings if f.problems]
    names = [f for f in findings if f.names]
    info = [f for f in findings if f.info]
    errors = [f for f in findings if f.error]
    verb = "ville blive udfyldt (--check)" if check else "udfyldt"
    out = [f"# {cfg['game']['name']} – Spotify-opslag", "",
           f"Genereret {now}. Marked: {market or '–'}. {len(findings)} sange med Spotify-link tjekket.", "",
           "> **Husk:** Spotifys udgivelsesdato er datoen for den udgivelse, sangen ligger på – ikke "
           "nødvendigvis sangens oprindelige år. Gamle færøske sange er ofte først lagt på Spotify mange år "
           "senere. Gennemgå årstallene herunder (især for sange, du ved er ældre), ret dem i songs.xlsx, og "
           "skriv `ja` i kolonnen *verified*, når et årstal er kontrolleret.", ""]
    out += [f"## Årstal {verb} ({len(filled)})", "", "| Kort | Sang | År | Kilde |", "|---|---|---:|---|"]
    out += [f"| {f.song.id} | {_md(f.song.name)} | {f.fill['year']} | {_md(f.fill.get('source', ''))} |"
            for f in filled]
    out += ["", f"## Årstal ikke udfyldt – find det selv ({len(not_filled)})", "", "| Kort | Sang | Hvorfor |",
            "|---|---|---|"]
    out += [f"| {f.song.id} | {_md(f.song.name)} | {_md('; '.join(f.year_notes))} |" for f in not_filled]
    out += ["", f"## Mulige problemer med linket ({len(problems)})", "", "| Kort | Sang | Problem |", "|---|---|---|"]
    out += [f"| {f.song.id} | {_md(f.song.name)} | {_md('; '.join(f.problems))} |" for f in problems]
    state = "rettet (--apply-names)" if apply_names and not check else "ikke rettet – kør med --apply-names"
    out += ["", f"## Kunstnernavne: Spotifys stavemåde ({len(names)}, {state})", "",
            "*stavemåde* = samme navn med andre store/små bogstaver, mellemrum eller accenter. "
            "*stavefejl?* = næsten ens – tjek, at det er den samme kunstner.", "",
            "| Kort | I Excel | På Spotify | Slags |", "|---|---|---|---|"]
    for f in names:
        value, kind = f.names["artist"]
        out.append(f"| {f.song.id} | {_md(f.song.artist)} | {_md(value)} | "
                   f"{'stavemåde' if kind == 'match' else 'stavefejl?'} |")
    hints = [f for f in findings if f.title_hint]
    out += ["", f"## Titler, Spotify staver anderledes ({len(hints)}) – rettes aldrig automatisk", "",
            "Spotifys titler har tit stavefejl, 'Hvert Ord Med Stort' og tilføjelser. Ret kun i Excel, hvis "
            "*din* titel er forkert.", "",
            "| Kort | Kunstner | I Excel | På Spotify |", "|---|---|---|---|"]
    out += [f"| {f.song.id} | {_md(f.song.artist)} | {_md(f.song.title)} | {_md(f.title_hint[0])} |" for f in hints]
    if info:
        out += ["", f"## Til orientering ({len(info)})", ""]
        out += [f"- {f.song.id} {_md(f.song.name)}: {_md('; '.join(f.info))}" for f in info]
    if errors or result.notices or result.skipped:
        out += ["", "## Fejl og bemærkninger", ""]
        out += [f"- {f.song.id} {_md(f.song.name)}: {_md(f.error)}" for f in errors]
        out += [f"- {_md(n)}" for n in result.notices + result.skipped]
    return "\n".join(out) + "\n"


def track_id(url: str | None) -> str | None:
    m = TRACK_ID.search(url or "")
    return m.group(1) if m else None


def run(cfg: core.Config, args, transport=urllib_transport, sleep=time.sleep) -> RunResult:
    spotify_cfg = cfg["spotify"]
    market = (args.market if args.market is not None else spotify_cfg.get("market") or "").strip().upper()
    if market and not re.fullmatch(r"[A-Z]{2}", market):
        raise ToolError(f"Ugyldig landekode '{market}' – brug to bogstaver, fx DK.")
    search = bool(spotify_cfg.get("search_versions", True)) and not args.no_search
    if not cfg.path("songs_xlsx").exists():
        raise ToolError(f"Kan ikke finde {cfg.path('songs_xlsx')}.")
    val = core.load_and_validate(cfg)
    if val.fatal:
        raise ToolError("Ret først disse fejl (kør python3 tools/validate_songs.py):\n  - " + "\n  - ".join(val.fatal))
    songs = val.songs
    if args.ids:
        wanted = set(core.parse_id_selection(args.ids, cfg.digits))
        songs = [s for s in songs if s.id in wanted]
    skipped = [f"{s.ref} {s.name}: har intet kortnummer endnu – kør python3 tools/build.py først"
               for s in songs if s.spotify and not s.id]
    songs = [s for s in songs if s.spotify and s.id]

    cache = Cache(cfg.path("spotify_cache"))
    pause = float(spotify_cfg.get("pause_seconds") or 0)
    lookup = Lookup(cache, lambda: SpotifyClient(*load_credentials(cfg), transport=transport, sleep=sleep,
                                                 pause=pause), market, args.refresh)
    findings: list[Finding] = []
    tty = sys.stdout.isatty()
    try:
        for i, song in enumerate(songs, start=1):
            if tty:
                print(f"\r  Slår op hos Spotify … {i}/{len(songs)}", end="", flush=True)
            tid = track_id(song.spotify)
            if tid is None:
                findings.append(Finding(song, error="kan ikke læse sang-id'et i Spotify-linket"))
                continue
            try:
                track = lookup.track(tid)
                versions = lookup.versions(track) if track and search else []
            except RequestError as exc:
                findings.append(Finding(song, error=f"Spotify svarede {exc}"))
                continue
            findings.append(analyze(song, track, versions, cfg, market))
    finally:
        cache.save()
        if tty and songs:
            print()
    result = RunResult(findings, skipped, lookup.notices, cfg.path("reports_dir") / "spotify.md")
    if not args.check:
        result.written, result.backup = write_changes(cfg, findings, args.apply_names)
    result.report.parent.mkdir(parents=True, exist_ok=True)
    result.report.write_text(report_markdown(result, cfg, market, args.check, args.apply_names), encoding="utf-8")
    return result


def print_result(result: RunResult, check: bool, apply_names: bool, limit: int = 15) -> None:
    f_all = result.findings

    def section(title: str, lines: list[str]) -> None:
        if not lines:
            return
        print(f"\n  {title} ({len(lines)}):")
        for line in lines[:limit]:
            print(f"   - {line}")
        if len(lines) > limit:
            print(f"   … og {len(lines) - limit} mere (se rapporten)")

    filled = [f for f in f_all if "year" in f.fill]
    print(f"  Tjekket: {len(f_all)} sange med Spotify-link")
    section("Årstal, der ville blive udfyldt" if check else "Årstal udfyldt (ikke verificeret)",
            [f"{f.song.id} {f.song.name}: {f.fill['year']} – {_release(f.chosen)}" for f in filled])
    section("Årstal IKKE udfyldt – find det selv",
            [f"{f.song.id} {f.song.name}: {'; '.join(f.year_notes)}" for f in f_all if f.year_notes])
    section("Mulige problemer med linket",
            [f"{f.song.id} {f.song.name}: {'; '.join(f.problems)}" for f in f_all if f.problems])
    names = [f"{f.song.id} '{f.song.artist}' → '{f.names['artist'][0]}'"
             + ("" if f.names["artist"][1] == "match" else "  (stavefejl? tjek)") for f in f_all if f.names]
    applied = apply_names and not check
    section("Kunstnernavne rettet efter Spotify" if applied
            else "Kunstnernavne, Spotify staver anderledes (rettes med --apply-names)", names)
    section("Titler, Spotify staver anderledes – rettes aldrig automatisk (ret selv, hvis DIN er forkert)",
            [f"{f.song.id} {f.song.artist}: '{f.song.title}' – Spotify: '{f.title_hint[0]}'"
             for f in f_all if f.title_hint])
    section("Fejl", [f"{f.song.id} {f.song.name}: {f.error}" for f in f_all if f.error]
            + result.notices + result.skipped)
    if not check:
        w = result.written
        if any(w.values()):
            print(f"\n  Skrevet i songs.xlsx: {w['year']} årstal, {w['album']} album, {w['source']} kilder, "
                  f"{w['artist'] + w['title']} navne, {w['notes']} bemærkninger (kolonnen notes).")
            print(f"  Sikkerhedskopi: {result.backup}")
        else:
            print("\n  Intet at skrive i songs.xlsx.")
    print(f"\n  Fuld rapport: {result.report}")
    print("  HUSK: Spotifys årstal er ikke nødvendigvis det oprindelige år – gennemgå dem, før du printer.")
    if not check and any(result.written.values()):
        print("  Kør nu: python3 tools/build.py")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Hent årstal, album og officielle navne fra Spotify (kun lokalt, kræver en udviklerapp).")
    ap.add_argument("--check", action="store_true", help="vis kun, hvad der ville ske – skriv intet i songs.xlsx")
    ap.add_argument("--apply-names", action="store_true",
                    help="ret også kunstnernavne til Spotifys stavemåde (titler rettes aldrig automatisk)")
    ap.add_argument("--ids", help="kun disse kort, fx '0003-0040, 0101'")
    ap.add_argument("--refresh", action="store_true", help="spørg Spotify igen i stedet for at bruge cachen")
    ap.add_argument("--no-search", action="store_true", help="søg ikke efter andre udgivelser af sangen")
    ap.add_argument("--market", help="landekode, fx DK (standard: config.json)")
    ap.add_argument("--config", help="sti til config.json (standard: projektets)")
    return ap


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    cfg = core.load_config(args.config)
    result = run(cfg, args)
    print_result(result, args.check, args.apply_names)
    return 0


if __name__ == "__main__":
    core.cli(main)
