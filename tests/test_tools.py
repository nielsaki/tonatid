"""Tests af Python-værktøjerne. Kører i midlertidige mapper – rører aldrig jeres rigtige filer.

    python3 -m unittest discover -s tests -v

Al testdata er syntetisk og markeret TEST.
"""
from __future__ import annotations

import json
import math
import re
import shutil
import sys
import tempfile
import unicodedata
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import core  # noqa: E402
import generate_json  # noqa: E402
import make_test_data  # noqa: E402
import openpyxl  # noqa: E402

try:
    import generate_cards  # noqa: E402
    HAVE_PDF = True
except SystemExit:  # pragma: no cover
    HAVE_PDF = False

try:
    import cv2  # noqa: E402
    import pymupdf  # noqa: E402
    HAVE_DECODER = True
except ImportError:  # pragma: no cover
    HAVE_DECODER = False

SP = "https://open.spotify.com/track/TESTaaaaaaaaaaaaaaaaaa"   # 22 tegn efter /track/
YT = "https://www.youtube.com/watch?v=TESTbbbbbbb"


def sp(n: int) -> str:
    return f"https://open.spotify.com/track/TEST{n:018d}"


def yt(n: int) -> str:
    return f"https://www.youtube.com/watch?v=TEST{n:07d}"


class Workspace:
    """En midlertidig projektmappe med egen config.json."""

    def __init__(self, permanent_url: str = ""):
        self.dir = Path(tempfile.mkdtemp(prefix="tonatid-test-"))
        data = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        data["website"]["permanent_url"] = permanent_url
        for key, value in data["fonts"].items():
            if not key.startswith("_"):
                data["fonts"][key] = str(ROOT / value)
        data["paths"] = {
            "songs_xlsx": "songs.xlsx", "id_registry": "data/id_registry.json",
            "printed_registry": "data/printed.json", "snapshot": "data/snapshot.local.json",
            "site_dir": "site", "print_dir": "print", "reports_dir": "reports", "backups_dir": "data/backups",
        }
        self.config_path = self.dir / "config.json"
        self.config_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.cfg = core.load_config(self.config_path)
        self.xlsx = self.cfg.path("songs_xlsx")

    def cleanup(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, rows: list[dict]) -> None:
        """Skriver rækker til songs.xlsx (opretter skabelonen første gang)."""
        if not self.xlsx.exists():
            core.create_template(self.xlsx)
        wb = openpyxl.load_workbook(self.xlsx)
        ws = core.songs_sheet(wb)
        cols = core.header_columns(ws)
        for r in range(2, ws.max_row + 1):
            for c in cols.values():
                ws.cell(row=r, column=c).value = None
        for r, row in enumerate(rows, start=2):
            for name, value in row.items():
                ws.cell(row=r, column=cols[name], value=value)
        wb.save(self.xlsx)

    def rows(self) -> list[dict]:
        wb = openpyxl.load_workbook(self.xlsx)
        ws = core.songs_sheet(wb)
        cols = core.header_columns(ws)
        out = []
        for r in range(2, ws.max_row + 1):
            row = {name: ws.cell(row=r, column=c).value for name, c in cols.items()}
            if any(v not in (None, "") for v in row.values()):
                row["_id_format"] = ws.cell(row=r, column=cols["id"]).number_format
                out.append(row)
        return out

    def registry(self) -> core.IdRegistry:
        return core.IdRegistry(self.cfg.path("id_registry"), self.cfg.digits)

    def assign(self) -> core.AssignResult:
        return core.assign_ids(self.cfg, self.registry())

    def validate(self) -> core.Validation:
        return core.load_and_validate(self.cfg)


def song(n: int, **kw) -> dict:
    row = {"artist": f"TEST Listafólk {n}", "title": f"Testsangur {n}", "year": 1960 + n,
           "spotify": sp(n), "youtube": None}
    row.update(kw)
    return row


class BaseCase(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()

    def tearDown(self):
        self.ws.cleanup()


# ---------------------------------------------------------------------------

class TemplateTests(BaseCase):
    def test_template_has_columns_a_to_l(self):
        core.create_template(self.ws.xlsx)
        ws = core.songs_sheet(openpyxl.load_workbook(self.ws.xlsx))
        self.assertEqual([c.value for c in ws[1]][:12], core.FIELDS)
        self.assertEqual(ws.column_dimensions["A"].number_format, "@")

    def test_template_never_overwrites(self):
        self.ws.write([song(1)])
        with self.assertRaises(core.ToolError):
            core.create_template(self.ws.xlsx)
        self.assertEqual(len(self.ws.rows()), 1)


class IdTests(BaseCase):
    def test_assigns_ids_as_text_with_leading_zeros(self):
        self.ws.write([song(1), song(2), song(3)])
        result = self.ws.assign()
        self.assertEqual([a[1] for a in result.assigned], ["0001", "0002", "0003"])
        rows = self.ws.rows()
        self.assertEqual([r["id"] for r in rows], ["0001", "0002", "0003"])
        self.assertTrue(all(isinstance(r["id"], str) and r["_id_format"] == "@" for r in rows))
        self.assertEqual(self.ws.registry().last_issued, 3)
        self.assertTrue(result.backup and result.backup.exists())

    def test_second_run_changes_nothing(self):
        self.ws.write([song(1), song(2)])
        self.ws.assign()
        result = self.ws.assign()
        self.assertEqual(result.assigned, [])
        self.assertFalse(result.saved)

    def test_ids_are_permanent_after_sorting(self):
        self.ws.write([song(1, title="C TEST"), song(2, title="A TEST"), song(3, title="B TEST")])
        self.ws.assign()
        before = {r["title"]: r["id"] for r in self.ws.rows()}
        # "Sortér" efter titel (hele rækker flyttes, som når man sorterer i Excel) og tilføj en ny sang
        rows = sorted(self.ws.rows(), key=lambda r: r["title"])
        for r in rows:
            r.pop("_id_format")
        rows.insert(1, song(4, title="D TEST"))
        self.ws.write(rows)
        result = self.ws.assign()
        after = {r["title"]: r["id"] for r in self.ws.rows()}
        for title, card_id in before.items():
            self.assertEqual(after[title], card_id)
        self.assertEqual(result.assigned[0][1], "0004")
        self.assertEqual(after["D TEST"], "0004")

    def test_deleted_ids_are_never_reused(self):
        self.ws.write([song(1), song(2), song(3)])
        self.ws.assign()
        rows = [r for r in self.ws.rows() if r["id"] != "0003"]  # slet den nyeste sang
        for r in rows:
            r.pop("_id_format")
        rows.append(song(9))
        self.ws.write(rows)
        result = self.ws.assign()
        self.assertEqual(result.assigned[0][1], "0004")
        self.assertIn("0003", result.retired)
        self.assertIn("0003", self.ws.registry().retired)

    def test_reuse_protection_survives_even_if_all_rows_deleted(self):
        self.ws.write([song(1), song(2)])
        self.ws.assign()
        self.ws.write([song(5)])  # alle gamle rækker slettet
        result = self.ws.assign()
        self.assertEqual(result.assigned[0][1], "0003")

    def test_numeric_id_is_rewritten_as_text(self):
        self.ws.write([song(1, id=7), song(2)])
        result = self.ws.assign()
        rows = self.ws.rows()
        self.assertEqual(rows[0]["id"], "0007")
        self.assertEqual(result.converted, [(2, "0007")])
        self.assertEqual(rows[1]["id"], "0008")

    def test_duplicate_ids_stop_assignment_and_validation(self):
        self.ws.write([song(1, id="0005"), song(2, id="0005"), song(3)])
        with self.assertRaises(core.ToolError):
            self.ws.assign()
        val = self.ws.validate()
        self.assertFalse(val.ok)
        self.assertTrue(any("0005" in f for f in val.fatal))

    def test_invalid_id_is_fatal(self):
        self.ws.write([song(1, id="A12")])
        with self.assertRaises(core.ToolError):
            self.ws.assign()

    def test_incomplete_songs_get_ids_too(self):
        self.ws.write([song(1), {"artist": "TEST Halvgjørd", "title": "Testsangur uden år"}])
        result = self.ws.assign()
        self.assertEqual(len(result.assigned), 2)
        val = self.ws.validate()
        self.assertEqual(len(val.complete), 1)
        self.assertEqual(val.incomplete[0].id, "0002")

    def test_rows_without_artist_and_title_get_no_id(self):
        self.ws.write([{"notes": "TEST kun en note"}, song(1)])
        result = self.ws.assign()
        self.assertEqual(result.skipped_rows, [2])
        self.assertEqual(result.assigned[0][1], "0001")

    def test_open_excel_file_blocks_writing(self):
        self.ws.write([song(1)])
        core.lock_file(self.ws.xlsx).write_text("x")
        with self.assertRaises(core.ToolError):
            self.ws.assign()


class ValidationTests(BaseCase):
    def errors_for(self, **kw) -> core.Song:
        raw = core.RawRow(2, {**{f: None for f in core.FIELDS}, "id": "0001", **kw})
        return core.parse_song(raw, self.ws.cfg)

    def test_complete_song(self):
        s = self.errors_for(artist="TEST A", title="TEST T", year=1985, spotify=SP)
        self.assertTrue(s.complete, s.errors)

    def test_missing_fields(self):
        s = self.errors_for(year=1985, spotify=SP)
        self.assertIn("mangler kunstner", s.errors)
        self.assertIn("mangler titel", s.errors)
        s = self.errors_for(artist="TEST A", title="TEST T", spotify=SP)
        self.assertIn("mangler årstal", s.errors)
        s = self.errors_for(artist="TEST A", title="TEST T", year=1985)
        self.assertIn("mangler musiklink", s.errors)

    def test_invalid_years(self):
        for bad in (1800, 3000, "19x5", "85", 1985.5, True):
            s = self.errors_for(artist="TEST A", title="TEST T", year=bad, spotify=SP)
            self.assertFalse(s.complete, bad)
            self.assertTrue(any("årstal" in e for e in s.errors), (bad, s.errors))
        for good in (1985, "1985", 1985.0, " 1985 "):
            s = self.errors_for(artist="TEST A", title="TEST T", year=good, spotify=SP)
            self.assertEqual(s.year, 1985)

    def test_bad_link_is_dropped_but_other_link_keeps_song_complete(self):
        s = self.errors_for(artist="TEST A", title="TEST T", year=1985,
                            spotify="https://open.spotify.com/album/TESTaaaaaaaaaaaaaaaaaa", youtube=YT)
        self.assertTrue(s.complete)
        self.assertIsNone(s.spotify)
        self.assertTrue(any("album" in w for w in s.warnings))

    def test_only_bad_link_makes_song_incomplete(self):
        s = self.errors_for(artist="TEST A", title="TEST T", year=1985, spotify="ikke et link")
        self.assertIn("intet gyldigt musiklink", s.errors)

    def test_require_verified(self):
        self.ws.cfg.data["validation"]["require_verified"] = True
        s = self.errors_for(artist="TEST A", title="TEST T", year=1985, spotify=SP)
        self.assertFalse(s.complete)
        s = self.errors_for(artist="TEST A", title="TEST T", year=1985, spotify=SP, verified="ja")
        self.assertTrue(s.complete)

    def test_duplicates_and_spelling_variants(self):
        self.ws.write([
            song(1, artist="TEST Ðánjal", title="Testsangur um havið"),
            song(2, artist="TEST Danjal", title="Testsangur um havid"),       # accenter/ð
            song(3, artist="TEST Ðánjal", title="Testsangur um havið"),       # præcis dublet
            song(4, artist="TEST Ðánjal", title="Testsangur um havið (live)"),  # parentes
            song(5, artist="TEST Ðánjal", title="Vísa 1"),
            song(6, artist="TEST Ðánjal", title="Vísa 2"),                    # forskellige numre
            song(7, artist="TEST Bólkur", title="Testsangur um havið"),       # anden kunstner
            song(8, artist="TEST Danjall", title="Ein heilt annar testsangur"),  # stavevariant af navnet
        ])
        val = core.validate(core.load_rows(self.ws.xlsx), self.ws.cfg)
        pairs = {(d.a.row, d.b.row, d.kind) for d in val.duplicates}
        self.assertIn((2, 4, "dublet"), pairs)
        self.assertTrue(any({a, b} == {2, 3} for a, b, _ in pairs))
        self.assertTrue(any({a, b} == {2, 5} for a, b, _ in pairs))
        self.assertFalse(any({a, b} == {6, 7} for a, b, _ in pairs))
        self.assertFalse(any(8 in (a, b) for a, b, _ in pairs))
        self.assertTrue(val.similar_artists)

    def test_same_link_twice_is_warned(self):
        self.ws.write([song(1, spotify=SP), song(2, spotify=SP + "?si=abc")])
        self.ws.assign()
        val = self.ws.validate()
        self.assertTrue(all(any("samme Spotify-link" in w for w in s.warnings) for s in val.songs))

    def test_hyperlink_cells_are_read(self):
        self.ws.write([song(1, spotify=None)])
        wb = openpyxl.load_workbook(self.ws.xlsx)
        ws = core.songs_sheet(wb)
        cell = ws.cell(row=2, column=core.header_columns(ws)["spotify"])
        cell.value = "Spotify"
        cell.hyperlink = SP
        wb.save(self.ws.xlsx)
        s = core.parse_song(core.load_rows(self.ws.xlsx)[0], self.ws.cfg)
        self.assertEqual(s.spotify, SP)

    def test_snapshot_warns_when_rows_are_mixed_up(self):
        self.ws.write([song(1, artist="TEST Alfa", title="Testsangur fyrsti"),
                       song(2, artist="TEST Beta", title="Ein heilt annar titul")])
        self.ws.assign()
        snap = core.Snapshot(self.ws.cfg.path("snapshot"))
        snap.update_build(self.ws.validate().songs)
        snap.save()
        rows = self.ws.rows()
        rows[0]["artist"], rows[1]["artist"] = rows[1]["artist"], rows[0]["artist"]  # kun én kolonne sorteret
        rows[0]["title"], rows[1]["title"] = rows[1]["title"], rows[0]["title"]
        for r in rows:
            r.pop("_id_format")
        self.ws.write(rows)
        val = self.ws.validate()
        self.assertTrue(any("blandet" in n for n in val.notices), val.notices)


class UrlTests(unittest.TestCase):
    def test_spotify_variants(self):
        tid = "TESTaaaaaaaaaaaaaaaaa1"
        want = f"https://open.spotify.com/track/{tid}"
        for raw in (f"https://open.spotify.com/track/{tid}?si=abc123", f"open.spotify.com/track/{tid}",
                    f"https://open.spotify.com/intl-de/track/{tid}", f"spotify:track:{tid}",
                    f"  http://open.spotify.com/track/{tid}  "):
            self.assertEqual(core.normalize_spotify(raw), (want, None), raw)
        for raw in ("https://open.spotify.com/album/TESTaaaaaaaaaaaaaaaaa1", "https://spotify.link/abc",
                    "https://open.spotify.com.evil.example/track/TESTaaaaaaaaaaaaaaaaa1",
                    "https://open.spotify.com/track/kort", "javascript:alert(1)"):
            url, error = core.normalize_spotify(raw)
            self.assertIsNone(url, raw)
            self.assertTrue(error)

    def test_youtube_variants(self):
        vid = "TESTbbbbbb1"
        cases = {
            f"https://www.youtube.com/watch?v={vid}&list=PL123": f"https://www.youtube.com/watch?v={vid}",
            f"https://youtu.be/{vid}?si=x": f"https://www.youtube.com/watch?v={vid}",
            f"https://m.youtube.com/watch?v={vid}&t=42s": f"https://www.youtube.com/watch?v={vid}&t=42s",
            f"https://www.youtube.com/shorts/{vid}": f"https://www.youtube.com/watch?v={vid}",
            f"https://music.youtube.com/watch?v={vid}": f"https://music.youtube.com/watch?v={vid}",
            f"youtube.com/watch?v={vid}": f"https://www.youtube.com/watch?v={vid}",
        }
        for raw, want in cases.items():
            self.assertEqual(core.normalize_youtube(raw), (want, None), raw)
        for raw in ("https://www.youtube.com/playlist?list=PL123", "https://vimeo.com/123",
                    "https://www.youtube.com.evil.example/watch?v=TESTbbbbbb1", "https://youtu.be/kort"):
            self.assertIsNone(core.normalize_youtube(raw)[0], raw)

    def test_permanent_url_rules(self):
        self.assertTrue(core.permanent_url_problems(""))
        self.assertTrue(core.permanent_url_problems("http://tonatid.fo/"))
        self.assertTrue(core.permanent_url_problems("https://example.com/"))
        self.assertTrue(core.permanent_url_problems("https://localhost/"))
        self.assertTrue(core.permanent_url_problems("https://192.168.1.20/"))
        self.assertTrue(core.permanent_url_problems("https://brugernavn.github.io/tonatid/"))
        self.assertEqual(core.permanent_url_problems("https://tonatid.fo/"), [])
        self.assertEqual(core.permanent_url_problems("https://nogen.github.io/tonatid"), [])

    def test_card_url(self):
        self.assertEqual(core.card_url("https://nogen.github.io/tonatid", "0235"),
                         "https://nogen.github.io/tonatid/?id=0235")
        self.assertEqual(core.card_url("https://tonatid.fo/index.html", "0001"), "https://tonatid.fo/?id=0001")

    def test_id_selection(self):
        self.assertEqual(core.parse_id_selection("0001, 3-5 0010", 4), ["0001", "0003", "0004", "0005", "0010"])
        with self.assertRaises(core.ToolError):
            core.parse_id_selection("5-2", 4)
        with self.assertRaises(core.ToolError):
            core.parse_id_selection("abc", 4)


class JsonTests(BaseCase):
    def test_faroese_letters_nfc_and_json(self):
        nfd_artist = unicodedata.normalize("NFD", "TEST Ðóra á Ørindi")
        self.ws.write([song(1, artist=nfd_artist, title="Testsangur um ævi og ýlir"),
                       song(2, year=None), song(3, spotify=None, youtube=yt(3))])
        self.assertEqual(generate_json.main(["--config", str(self.ws.config_path)]), 0)
        public = (self.ws.cfg.path("site_dir") / "data" / "songs.json").read_text(encoding="utf-8")
        data = json.loads(public)
        self.assertEqual(sorted(data), ["0001", "0003"])          # 0002 er ufuldstændig
        self.assertEqual(data["0001"], {"spotify": sp(1), "youtube": None})
        self.assertEqual(data["0003"], {"spotify": None, "youtube": yt(3)})
        self.assertNotIn("Testsangur", public)                     # svarene er ikke offentlige
        full = json.loads((self.ws.cfg.path("reports_dir") / "songs_full.json").read_text(encoding="utf-8"))
        self.assertEqual(full["0001"]["artist"], "TEST Ðóra á Ørindi")
        self.assertEqual(unicodedata.normalize("NFC", full["0001"]["artist"]), full["0001"]["artist"])
        raw = (self.ws.cfg.path("reports_dir") / "songs_full.json").read_text(encoding="utf-8")
        self.assertIn("ævi og ýlir", raw)                          # rå UTF-8, ikke \\u-escapes
        self.assertIn("window.TONATID_CONFIG", (self.ws.cfg.path("site_dir") / "site-config.js").read_text())

    def test_public_fields_can_include_answers(self):
        self.ws.cfg.data["website"]["public_fields"] = ["artist", "title", "year", "spotify", "youtube"]
        self.ws.write([song(1, artist="TEST Æ")])
        self.ws.assign()
        text = core.site_json_text(self.ws.validate().songs, self.ws.cfg["website"]["public_fields"])
        self.assertEqual(json.loads(text)["0001"]["artist"], "TEST Æ")
        self.assertEqual(json.loads(text)["0001"]["year"], 1961)

    # Samme testvektor som i tests/app.test.mjs – så Python og browseren koder ens.
    ANSWER_VECTOR = ("0042", 1987, "TEST Ðóra á Ørindi", "Sangur um ævi",
                     "Uh5ktks7Rv6slfnnLVsOEXKndpAMp96YbF6snr9738/yCNurTAS8w3rAeUUZVZ80")

    def test_answer_encoding_matches_browser_vector(self):
        card_id, year, artist, title, encoded = self.ANSWER_VECTOR
        self.assertEqual(core.encode_answer(card_id, year, artist, title), encoded)
        self.assertEqual(core.decode_answer(card_id, encoded), [year, artist, title])
        self.assertNotEqual(core.encode_answer("0043", year, artist, title), encoded)

    def test_answers_file_is_coded_and_only_has_complete_songs(self):
        self.ws.write([song(1, artist="TEST Ðóra á Ørindi", title="Testsangur um ævi"),
                       song(2, year=None), song(3, spotify=None, youtube=yt(3))])
        self.assertEqual(generate_json.main(["--config", str(self.ws.config_path)]), 0)
        site = self.ws.cfg.path("site_dir")
        raw = (site / "data" / "answers.json").read_text(encoding="utf-8")
        answers = json.loads(raw)
        self.assertEqual(sorted(answers), ["0001", "0003"])          # 0002 er ufuldstændig
        for plain in ("TEST", "Testsangur", "Ðóra", "1961"):
            self.assertNotIn(plain, raw)                              # ikke læseligt ved et kig
        self.assertEqual(core.decode_answer("0001", answers["0001"]),
                         [1961, "TEST Ðóra á Ørindi", "Testsangur um ævi"])
        site_config = (site / "site-config.js").read_text(encoding="utf-8")
        self.assertIn('"playWithoutCards": true', site_config)
        self.assertIn('"answersUrl": "data/answers.json"', site_config)

    def test_play_without_cards_off_removes_answers(self):
        self.ws.write([song(1)])
        self.ws.assign()
        site = self.ws.cfg.path("site_dir")
        core.write_site_files(self.ws.validate(), self.ws.cfg)
        self.assertTrue((site / "data" / "answers.json").exists())
        self.ws.cfg.data["website"]["play_without_cards"] = False
        changed = core.write_site_files(self.ws.validate(), self.ws.cfg)
        self.assertTrue(changed["answers.json"])
        self.assertFalse((site / "data" / "answers.json").exists())
        self.assertIn('"playWithoutCards": false', (site / "site-config.js").read_text(encoding="utf-8"))

    def test_statistics(self):
        self.ws.write([song(1, year=1965, verified="ja"), song(2, year=1972, youtube=yt(2)),
                       song(3, year=1975, spotify=None), song(4, year=2021)])
        self.ws.assign()
        val = self.ws.validate()
        stats = core.statistics(val, self.ws.cfg)
        self.assertEqual((stats["total"], stats["complete"], stats["incomplete"]), (4, 3, 1))
        self.assertEqual(stats["decades"][1970], {"all": 2, "complete": 1})
        self.assertEqual((stats["spotify"], stats["youtube"], stats["verified"]), (3, 1, 1))
        dist = {d["label"]: d["complete"] for d in stats["distribution"]}
        self.assertEqual(dist["Før 1970"], 1)
        self.assertEqual(dist["2020–2026"], 1)
        report = core.report_markdown(val, stats, self.ws.cfg)
        self.assertIn("Ufuldstændige sange", report)


@unittest.skipUnless(HAVE_PDF, "reportlab/qrcode ikke installeret")
class CardTests(BaseCase):
    def card_args(self, **kw):
        base = dict(ids=None, new=False, all=False, test_sheet=False, test_cards=False, url=None,
                    mark_printed=False, out=None)
        base.update(kw)
        return SimpleNamespace(**base)

    def make(self, count=14, permanent=""):
        self.ws.cleanup()
        self.ws = Workspace(permanent_url=permanent)
        self.ws.write([song(n, artist=f"TEST Listafólk {n} ð", youtube=yt(n)) for n in range(1, count + 1)])
        self.ws.assign()
        return self.ws.validate()

    @staticmethod
    def page_count(path: Path) -> int:
        return len(re.findall(rb"/Type /Page[^s]", path.read_bytes()))

    def test_production_refused_without_permanent_url(self):
        val = self.make(3)
        with self.assertRaises(core.ToolError):
            generate_cards.make_cards(self.ws.cfg, val, self.card_args(all=True))

    def test_test_cards_without_permanent_url(self):
        val = self.make(14)
        path = generate_cards.make_cards(self.ws.cfg, val, self.card_args(test_cards=True, url="http://10.0.0.5:8000/"))
        self.assertTrue(path.name.startswith("TEST-"))
        self.assertEqual(self.page_count(path), 4)                 # 14 kort → 2 ark → 4 sider
        data = path.read_bytes()
        self.assertIn(b"/FontFile2", data)                          # indlejrede TrueType-skrifttyper
        with self.assertRaises(core.ToolError):                     # testkort kan ikke markeres som printet
            generate_cards.make_cards(self.ws.cfg, val, self.card_args(test_cards=True, mark_printed=True))

    def test_single_range_and_new_cards(self):
        val = self.make(14, permanent="https://nogen.github.io/tonatid/")
        one = generate_cards.make_cards(self.ws.cfg, val, self.card_args(ids="0005"))
        self.assertEqual(self.page_count(one), 2)
        rng = generate_cards.make_cards(self.ws.cfg, val, self.card_args(ids="0001-0013", mark_printed=True))
        self.assertEqual(self.page_count(rng), 4)
        printed = core.PrintedRegister(self.ws.cfg.path("printed_registry"))
        self.assertTrue(printed.is_printed("0013"))
        self.assertFalse(printed.is_printed("0014"))
        songs, _, _ = generate_cards.select_songs(val, self.card_args(new=True), self.ws.cfg)
        self.assertEqual([s.id for s in songs], ["0014"])

    def test_layout_12_per_a4_and_mirroring(self):
        ctx = generate_cards.Context.create(self.ws.cfg)
        L = ctx.layout
        self.assertEqual((L.cols, L.rows), (3, 4))
        for col in range(L.cols):
            for row in range(L.rows):
                fx, fy = L.front_xy(col, row)
                bx, by = L.back_xy(col, row)
                self.assertAlmostEqual(fx + L.size + bx, L.page_w, places=6)  # spejlet om lodret akse
                self.assertAlmostEqual(fy, by, places=6)
        L.duplex = "short-edge"
        for col in range(L.cols):
            for row in range(L.rows):
                fx, fy = L.front_xy(col, row)
                bx, by = L.back_xy(col, row)
                self.assertAlmostEqual(fx, bx, places=6)
                self.assertAlmostEqual(fy + L.size + by, L.page_h, places=6)

    def test_card_size_is_configurable(self):
        self.ws.cfg.data["card"]["size_mm"] = 50
        self.ws.cfg.data["card"]["qr_size_mm"] = 30
        L = generate_cards.compute_layout(self.ws.cfg)
        self.assertGreater(L.per_sheet, 12)
        self.ws.cfg.data["print"]["columns"] = 9
        with self.assertRaises(core.ToolError):
            generate_cards.compute_layout(self.ws.cfg)

    def test_qr_matrix(self):
        matrix, version = generate_cards.qr_matrix("https://nogen.github.io/tonatid/?id=0235",
                                                   generate_cards.ERROR_CORRECT_Q)
        self.assertEqual(len(matrix), 17 + 4 * version)
        self.assertTrue(matrix[0][0] and matrix[6][6])            # positionsmarkør øverst til venstre

    def test_test_sheet(self):
        ctx_cfg = self.ws.cfg
        args = self.card_args(test_sheet=True, url="http://10.0.0.5:8000/",
                              out=str(self.ws.dir / "testark.pdf"))
        path = generate_cards.make_cards(ctx_cfg, core.Validation(songs=[]), args)
        self.assertEqual(self.page_count(path), 4)

    @unittest.skipUnless(HAVE_DECODER, "pymupdf/opencv ikke installeret (requirements-dev.txt)")
    def test_qr_codes_decode_to_card_urls(self):
        val = self.make(12, permanent="https://nogen.github.io/tonatid/")
        path = generate_cards.make_cards(self.ws.cfg, val, self.card_args(all=True))
        page = pymupdf.open(path)[0]
        dpi = 200
        pix = page.get_pixmap(dpi=dpi)
        import numpy as np
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)[:, :, :3]
        L = generate_cards.Context.create(self.ws.cfg).layout
        to_px = dpi / 72.0
        detector = cv2.QRCodeDetector()
        found = set()
        for row in range(L.rows):  # aflæs ét kort ad gangen
            for col in range(L.cols):
                x, y = L.front_xy(col, row)
                left, top = int(x * to_px), int((L.page_h - y - L.size) * to_px)
                side = int(L.size * to_px)
                crop = np.ascontiguousarray(img[top:top + side, left:left + side])
                text, _, _ = detector.detectAndDecode(crop)
                found.add(text)
        expected = {f"https://nogen.github.io/tonatid/?id={i:04d}" for i in range(1, 13)}
        self.assertEqual(found, expected)


class DemoDataTests(BaseCase):
    def test_synthetic_data_is_clearly_marked(self):
        path = self.ws.dir / "demo.xlsx"
        make_test_data.create(path, count=30)
        rows = core.load_rows(path)
        self.assertEqual(len(rows), 30)
        self.assertTrue(all(str(r.values["artist"]).startswith("TEST") for r in rows))
        self.assertTrue(all("SYNTETISK" in r.values["notes"] for r in rows))
        with self.assertRaises(core.ToolError):
            make_test_data.create(path)  # overskriver aldrig

    def test_real_songs_come_first_with_their_own_ids(self):
        real = core.Song(row=2, id="0001", artist="TEST Rigtig", title="TEST Ein sangur", year=2010,
                         spotify=SP, verified=True)
        path = self.ws.dir / "demo.xlsx"
        make_test_data.create(path, count=10, real_rows=make_test_data.real_rows_from([real]))
        cfg = self.ws.cfg.with_paths(songs_xlsx=path, id_registry=self.ws.dir / "demo-reg.json",
                                     backups_dir=self.ws.dir / "demo-backups")
        result = core.assign_ids(cfg, core.IdRegistry(cfg.path("id_registry"), cfg.digits))
        self.assertEqual(result.assigned[0][1], "0002")             # syntetiske efter de rigtige
        songs = core.validate(core.load_rows(path), cfg).songs
        self.assertEqual((songs[0].id, songs[0].artist, songs[0].spotify), ("0001", "TEST Rigtig", SP))
        self.assertTrue(songs[0].verified)
        self.assertIn("RIGTIG", songs[0].notes)

    def test_real_song_without_year_only_allowed_in_demo(self):
        self.ws.write([song(1), song(2, year=None)])
        self.ws.assign()
        self.assertEqual([s.id for s in self.ws.validate().incomplete], ["0002"])   # rigtig build: ufuldstændig
        self.ws.cfg.allow_missing_year = {"0002"}
        val = self.ws.validate()
        self.assertEqual([s.id for s in val.complete], ["0001", "0002"])
        self.assertIsNone(val.complete[1].year)
        if HAVE_PDF:
            args = SimpleNamespace(ids=None, new=False, all=False, test_sheet=False, test_cards=True,
                                   url="http://10.0.0.5:8000/", mark_printed=False, out=None)
            path = generate_cards.make_cards(self.ws.cfg, val, args)
            self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()
