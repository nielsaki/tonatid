"""Tests af tools/spotify_lookup.py og tools/import_songs.py.

Spotify erstattes af en falsk server (ingen netværk, ingen rigtige nøgler). Al testdata er
syntetisk og markeret TEST.

    python3 -m unittest discover -s tests -v
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_tools import ROOT, Workspace, sp, yt  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
import core  # noqa: E402
import import_songs  # noqa: E402
import spotify_lookup as sl  # noqa: E402

ENV = {"SPOTIFY_CLIENT_ID": "TEST-id", "SPOTIFY_CLIENT_SECRET": "TEST-secret"}


def tid(n: int) -> str:
    return sp(n).rsplit("/", 1)[1]


def track(n: int, name: str, artists: list[str], album: str, date: str = "1987-05-01",
          album_type: str = "album", playable: bool = True) -> dict:
    return {
        "id": tid(n), "name": name,
        "artists": [{"id": "ART-" + core.fold(a).replace(" ", "-"), "name": a} for a in artists],
        "album": {"id": f"ALB{n}", "name": album, "album_type": album_type, "release_date": date,
                  "release_date_precision": "day", "total_tracks": 10},
        "external_ids": {"isrc": "TEST00000001"}, "is_playable": playable, "popularity": 1,
    }


class FakeSpotify:
    """Svarer som Spotify Web API. `extra` kan kun findes ved søgning (fx det oprindelige album)."""

    def __init__(self, tracks: list[dict], extra: list[dict] | None = None):
        self.tracks = {t["id"]: t for t in tracks}
        self.extra = extra or []
        self.calls: list[tuple[str, str]] = []
        self.forced: list[tuple] = []      # svar, der sendes før de normale (til 429/401-tests)
        self.tokens = 0

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url))
        if url == sl.TOKEN_URL:
            assert headers["Authorization"].startswith("Basic ")
            self.tokens += 1
            return 200, {}, json.dumps({"access_token": f"tok{self.tokens}", "expires_in": 3600}).encode()
        assert headers["Authorization"].startswith("Bearer ")
        if self.forced:
            return self.forced.pop(0)
        parts = urlsplit(url)
        query = parse_qs(parts.query)
        if parts.path.startswith("/v1/tracks/"):
            t = self.tracks.get(parts.path.rsplit("/", 1)[1])
            return (200, {}, json.dumps(t).encode()) if t else (404, {}, b'{"error":{"status":404}}')
        if parts.path == "/v1/search":
            assert int(query["limit"][0]) <= 10, "Spotify tillader højst limit=10 for udviklerapps"
            q = query["q"][0]
            items = [t for t in list(self.tracks.values()) + self.extra
                     if any(f'artist:"{a["name"]}"' in q for a in t["artists"])]
            return 200, {}, json.dumps({"tracks": {"items": items[:10]}}).encode()
        return 400, {}, b'{"error":{"status":400,"message":"bad"}}'

    def api_calls(self) -> int:
        return sum(1 for _, url in self.calls if url != sl.TOKEN_URL)


def args(*argv: str):
    return sl.build_parser().parse_args(list(argv))


class SpotifyBase(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()
        self.sleeps: list[float] = []

    def tearDown(self):
        self.ws.cleanup()

    def songs(self, rows: list[dict]) -> None:
        self.ws.write(rows)
        self.ws.assign()

    def run_lookup(self, fake, *argv: str) -> sl.RunResult:
        with mock.patch.dict(os.environ, ENV):
            return sl.run(self.ws.cfg, args(*argv), transport=fake, sleep=self.sleeps.append)

    def row(self, n: int) -> dict:
        return self.ws.rows()[n]


class YearTests(SpotifyBase):
    def test_fills_empty_year_album_and_source_but_never_verified(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur eitt", "spotify": sp(1)}])
        fake = FakeSpotify([track(1, "Testsangur eitt", ["TEST Kunstnar"], "TEST Fyrsta plátan", "1987-05-01")])
        result = self.run_lookup(fake)
        row = self.row(0)
        self.assertEqual(row["year"], 1987)
        self.assertEqual(row["album"], "TEST Fyrsta plátan")
        self.assertIn("Spotify:", row["source"])
        self.assertIn("ikke verificeret", row["source"])
        self.assertIn(row["verified"], (None, ""))
        self.assertEqual(result.written["year"], 1)
        self.assertTrue(result.backup and result.backup.exists())
        self.assertIn("Husk", result.report.read_text(encoding="utf-8"))

    def test_check_writes_nothing(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur eitt", "spotify": sp(1)}])
        before = self.ws.xlsx.read_bytes()
        fake = FakeSpotify([track(1, "Testsangur eitt", ["TEST Kunstnar"], "TEST Plátan")])
        result = self.run_lookup(fake, "--check")
        self.assertEqual(self.ws.xlsx.read_bytes(), before)
        self.assertEqual(result.findings[0].fill["year"], 1987)

    def test_compilation_link_uses_original_album_found_by_search(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur tvey", "spotify": sp(2)}])
        linked = track(2, "Testsangur tvey", ["TEST Kunstnar"], "TEST Tey bestu", "2009-01-01", "compilation")
        original = track(3, "Testsangur tvey", ["TEST Kunstnar"], "TEST Upprunaliga plátan", "1979-03-01")
        result = self.run_lookup(FakeSpotify([linked], extra=[original]))
        row = self.row(0)
        self.assertEqual(row["year"], 1979)
        self.assertEqual(row["album"], "TEST Upprunaliga plátan")
        self.assertIn("fundet ved søgning", row["source"])
        self.assertEqual(result.findings[0].chosen["id"], tid(3))

    def test_only_compilation_leaves_year_empty_and_explains_in_notes(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur trý", "spotify": sp(4)}])
        linked = track(4, "Testsangur trý", ["TEST Kunstnar"], "TEST Savn 1970-1990", "2012-01-01", "compilation")
        self.run_lookup(FakeSpotify([linked]))
        row = self.row(0)
        self.assertIn(row["year"], (None, ""))
        self.assertIn("Spotify-tjek:", row["notes"])
        self.assertIn("2012 eller før", row["notes"])

    def test_suspicious_album_name_and_versions_are_not_trusted(self):
        for n, (name, album) in enumerate([("Testsangur - Live", "TEST Plátan"),
                                           ("Testsangur - Remastered 2011", "TEST Plátan"),
                                           ("Testsangur", "TEST Greatest Hits"),
                                           ("Testsangur", "TEST Tað besta")], start=10):
            t = track(n, name, ["TEST Kunstnar"], album, "2015-01-01")
            self.assertIsNotNone(sl.doubtful_release(t), name + " / " + album)
        self.assertIsNone(sl.doubtful_release(track(20, "Testsangur - Radio Edit", ["TEST"], "TEST Plátan")))

    def test_existing_year_is_never_overwritten(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur fýra", "year": 1985, "spotify": sp(5),
                     "notes": "mín egna viðmerking"}])
        result = self.run_lookup(FakeSpotify([track(5, "Testsangur fýra", ["TEST Kunstnar"], "TEST P", "1990")]))
        row = self.row(0)
        self.assertEqual(row["year"], 1985)
        self.assertEqual(row["notes"], "mín egna viðmerking")
        self.assertIn("Excel siger 1985, Spotify 1990", result.findings[0].info[0])

    def test_wrong_artist_is_flagged_and_year_not_filled(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur fimm", "spotify": sp(6)}])
        result = self.run_lookup(FakeSpotify([track(6, "Testsangur fimm", ["TEST Heilt annar"], "TEST P")]))
        self.assertIn(self.row(0)["year"], (None, ""))
        self.assertIn("coverversion", result.findings[0].problems[0])
        self.assertIn("Spotify-tjek:", self.row(0)["notes"])

    def test_removed_track_404(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur seks", "spotify": sp(7)}])
        result = self.run_lookup(FakeSpotify([]))
        self.assertIn("findes ikke på Spotify", result.findings[0].problems[0])

    def test_not_playable_in_market(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur sjey", "spotify": sp(8)}])
        result = self.run_lookup(FakeSpotify([track(8, "Testsangur sjey", ["TEST Kunstnar"], "TEST P",
                                                    playable=False)]))
        self.assertIn("kan ikke afspilles i DK", result.findings[0].problems[0])


class NameTests(SpotifyBase):
    def test_artist_case_and_spacing_suggestion(self):
        c = sl.compare_artist("TEST Terji & føstufressar", ["TEST Terji & Føstufressar"])
        self.assertEqual((c.status, c.suggestion), ("match", "TEST Terji & Føstufressar"))
        c = sl.compare_artist("TESTFaroe5", ["TEST Faroe 5"])   # kun mellemrum
        self.assertEqual(c.suggestion, "TEST Faroe 5")

    def test_artist_spelling_suggestion_is_marked_as_possible_typo(self):
        c = sl.compare_artist("TEST Faoe5", ["TEST Faroe5"])
        self.assertEqual((c.status, c.suggestion), ("similar", "TEST Faroe5"))

    def test_keeps_your_accents_when_spotify_drops_them(self):
        c = sl.compare_artist("TEST Guðrið Hansdóttir", ["TEST Gudrid Hansdottir"])
        self.assertEqual((c.status, c.suggestion), ("same", None))

    def test_keeps_your_name_when_spotify_stylises_in_capitals(self):
        self.assertIsNone(sl.compare_artist("TEST Dynamit", ["TEST DYNAMIT"]).suggestion)

    def test_several_artists_and_featured_artists(self):
        c = sl.compare_artist("TEST Byrta, TEST Silvurdrongur", ["TEST Byrta", "TEST Silvurdrongur"])
        self.assertEqual(c.status, "same")
        c = sl.compare_artist("TEST Byrta", ["TEST Byrta", "TEST Silvurdrongur"])
        self.assertEqual(c.status, "same")
        self.assertIn("TEST Silvurdrongur", c.info[0])
        c = sl.compare_artist("TEST kular røtur - TEST Jógvan", ["TEST Kular Røtur", "TEST Jógvan"])
        self.assertEqual(c.suggestion, "TEST Kular Røtur - TEST Jógvan")

    def test_title_case_is_never_changed(self):
        c = sl.compare_title("Testsangur um hav og land", "Testsangur Um Hav Og Land")
        self.assertEqual((c.status, c.suggestion), ("same", None))

    def test_title_missing_accent_and_typo(self):
        c = sl.compare_title("Testsangur um kvodi", "Testsangur um kvøði")
        self.assertEqual((c.status, c.suggestion), ("match", "Testsangur um kvøði"))
        c = sl.compare_title("Testsangur um kvøði", "Testsangur um kvøðið")
        self.assertEqual((c.status, c.suggestion), ("similar", "Testsangur um kvøðið"))
        c = sl.compare_title("Testsangur", "Testsangur - Remastered 2011")
        self.assertEqual(c.status, "same")
        self.assertEqual(sl.compare_title("Testsangur eitt", "Heilt annað lag").status, "different")

    def test_spotify_additions_and_punctuation_are_ignored(self):
        for user, spotify in [("Testsangur 60'ini", "Testsangur 60´ini"),
                              ("Testsangur til allar", "Testsangur til allar - Bonus"),
                              ("Testsangur eru gull", "Testsangur Eru Gull (Duett Við TEST Onnur)"),
                              ("Testsangur um kvøðið", "Testsangur um kvøðið...")]:
            c = sl.compare_title(user, spotify)
            self.assertEqual((c.status, c.suggestion), ("same", None), spotify)

    def test_artist_with_extra_word_is_same_artist(self):
        for user, spotify in [("TEST Chase", "TEST Chase FO"), ("TEST Hallur Joensen", "TEST Hallur")]:
            c = sl.compare_artist(user, [spotify])
            self.assertEqual((c.status, c.suggestion), ("same", None), spotify)
            self.assertIn("kalder kunstneren", c.info[0])

    def test_titles_are_never_changed_even_with_apply_names(self):
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur um kvodi", "spotify": sp(12)}])
        fake = FakeSpotify([track(12, "Testsangur Um Kvøði", ["TEST Kunstnar"], "TEST P")])
        result = self.run_lookup(fake, "--apply-names")
        self.assertEqual(self.row(0)["title"], "Testsangur um kvodi")
        self.assertEqual(result.findings[0].title_hint, ("Testsangur Um Kvøði", "match"))
        self.assertEqual(self.row(0)["year"], 1987)   # en titelhenvisning stopper ikke årstallet

    def test_names_only_changed_with_apply_names(self):
        self.songs([{"artist": "TEST kunstnar", "title": "Testsangur átta", "spotify": sp(9)}])
        fake = FakeSpotify([track(9, "Testsangur átta", ["TEST Kunstnar"], "TEST P")])
        self.run_lookup(fake)
        self.assertEqual(self.row(0)["artist"], "TEST kunstnar")
        self.run_lookup(fake, "--apply-names")
        row = self.row(0)
        self.assertEqual(row["artist"], "TEST Kunstnar")
        self.assertIn("Rettet efter Spotify: kunstner var 'TEST kunstnar'", row["notes"])


class ClientTests(SpotifyBase):
    def setUp(self):
        super().setUp()
        self.songs([{"artist": "TEST Kunstnar", "title": "Testsangur níggju", "spotify": sp(11)}])
        self.fake = FakeSpotify([track(11, "Testsangur níggju", ["TEST Kunstnar"], "TEST P")])

    def test_cache_means_no_new_calls_and_no_credentials(self):
        self.run_lookup(self.fake, "--check")
        self.assertTrue(self.ws.cfg.path("spotify_cache").exists())

        def offline(*_):
            raise AssertionError("Spotify må ikke kaldes, når svaret ligger i cachen")
        with mock.patch.dict(os.environ, {}, clear=True):
            result = sl.run(self.ws.cfg, args("--check"), transport=offline, sleep=self.sleeps.append)
        self.assertEqual(result.findings[0].fill["year"], 1987)

    def test_refresh_asks_again(self):
        self.run_lookup(self.fake, "--check")
        before = self.fake.api_calls()
        self.run_lookup(self.fake, "--check", "--refresh")
        self.assertEqual(self.fake.api_calls(), before * 2)

    def test_429_waits_retry_after_and_retries(self):
        self.fake.forced.append((429, {"retry-after": "3"}, b'{"error":{"status":429}}'))
        result = self.run_lookup(self.fake, "--check")
        self.assertIn(3.0, self.sleeps)
        self.assertEqual(result.findings[0].fill["year"], 1987)

    def test_quota_exceeded_stops_without_retry(self):
        self.fake.forced.append((429, {}, b'{"error":{"status":429,"reason":"QUOTA_EXCEEDED"}}'))
        with self.assertRaises(core.ToolError) as ctx:
            self.run_lookup(self.fake, "--check")
        self.assertIn("QUOTA_EXCEEDED", str(ctx.exception))

    def test_expired_token_is_renewed_once(self):
        self.fake.forced.append((401, {}, b'{"error":{"status":401}}'))
        result = self.run_lookup(self.fake, "--check")
        self.assertEqual(self.fake.tokens, 2)
        self.assertEqual(result.findings[0].fill["year"], 1987)

    def test_403_explains(self):
        self.fake.forced.append((403, {}, b'{"error":{"status":403}}'))
        with self.assertRaises(core.ToolError) as ctx:
            self.run_lookup(self.fake, "--check")
        self.assertIn("Premium", str(ctx.exception))

    def test_missing_credentials_explains_and_makes_no_calls(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(core.ToolError) as ctx:
                sl.run(self.ws.cfg, args("--check"), transport=self.fake, sleep=self.sleeps.append)
        self.assertIn("developer.spotify.com/dashboard", str(ctx.exception))
        self.assertEqual(self.fake.calls, [])

    def test_credentials_file(self):
        self.ws.cfg.path("spotify_credentials").write_text(
            json.dumps({"client_id": "TEST-id", "client_secret": "TEST-secret"}), encoding="utf-8")
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(sl.load_credentials(self.ws.cfg), ("TEST-id", "TEST-secret"))

    def test_secrets_are_ignored_by_git(self):
        for name in ("spotify.local.json", "data/spotify_cache.local.json"):
            self.assertTrue(sl.is_git_ignored(ROOT / name) in (True, None), name)

    def test_https_keeps_certificate_checks_on(self):
        ctx = sl.ssl_context()
        self.assertEqual(ctx.verify_mode, sl.ssl.CERT_REQUIRED)
        self.assertTrue(ctx.check_hostname)
        if any(os.path.exists(b) for b in sl.CA_BUNDLES):
            self.assertTrue(ctx.cert_store_stats()["x509_ca"] or ctx.get_ca_certs())

    def test_set_note_keeps_your_notes(self):
        self.assertEqual(sl.set_note("min note | Spotify-tjek: gammel", "ny"), "min note | Spotify-tjek: ny")
        self.assertEqual(sl.set_note("min note | Spotify-tjek: gammel", ""), "min note")
        self.assertIsNone(sl.set_note(None, ""))


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.ws = Workspace()

    def tearDown(self):
        self.ws.cleanup()

    def test_parse_with_header(self):
        text = ("id\tartist\ttitle\tyear\tspotify\tyoutube\n"
                f"\tTEST Kunstnar\tTestsangur eitt\t\t{sp(1)}?si=TESTabc\t\n"
                f"\tTEST Onnur\tTestsangur tvey\t1999\t\t{yt(2)}\n")
        rows = import_songs.parse_table(text)
        self.assertEqual(rows[0], {"artist": "TEST Kunstnar", "title": "Testsangur eitt",
                                   "spotify": sp(1) + "?si=TESTabc"})
        self.assertEqual(rows[1]["year"], "1999")

    def test_parse_without_header_and_year_on_next_line(self):
        rows = import_songs.parse_table(f"TEST Kunstnar\tTestsangur eitt\t\t{sp(1)}\n2010\n")
        self.assertEqual(rows, [{"artist": "TEST Kunstnar", "title": "Testsangur eitt", "spotify": sp(1),
                                 "year": "2010"}])

    def test_prepare_skips_existing_and_repeated_and_cleans_links(self):
        self.ws.write([{"id": "0001", "artist": "TEST Kunstnar", "title": "Testsangur eitt", "year": 2001,
                        "spotify": sp(1)}])
        existing = self.ws.validate().songs
        rows = [{"artist": "TEST Onnur", "title": "Nýggjur", "spotify": sp(1) + "?si=x"},     # samme link
                {"artist": "test kunstnar", "title": "TESTSANGUR EITT", "youtube": yt(3)},     # samme navn
                {"artist": "TEST Nýggj", "title": "Testsangur tvey", "spotify": sp(4) + "?si=y"},
                {"artist": "TEST Nýggj", "title": "Testsangur tvey", "spotify": sp(4)}]        # to gange
        new, messages = import_songs.prepare(rows, existing, self.ws.cfg)
        self.assertEqual(len(new), 1)
        self.assertEqual(new[0]["spotify"], sp(4))
        self.assertEqual(len(messages), 3)

    def test_append_and_build_gives_ids_after_existing(self):
        self.ws.write([{"artist": "TEST Kunstnar", "title": "Testsangur eitt", "year": 2001, "spotify": sp(1)}])
        self.ws.assign()
        nfd = "TEST Ðúgvú"   # opdelt accent (sådan kan macOS indsætte tekst)
        text = f"artist\ttitle\tspotify\n{nfd}\tTestsangur tvey\t{sp(2)}\n"
        new, _ = import_songs.prepare(import_songs.parse_table(text), self.ws.validate().songs, self.ws.cfg)
        import_songs.append_rows(self.ws.cfg, new)
        self.ws.assign()
        rows = self.ws.rows()
        self.assertEqual([r["id"] for r in rows], ["0001", "0002"])
        self.assertEqual(rows[1]["artist"], "TEST Ðúgvú")   # NFC
        self.assertIn(rows[1]["year"], (None, ""))

    def test_check_writes_nothing(self):
        self.ws.write([{"artist": "TEST Kunstnar", "title": "Testsangur eitt", "year": 2001, "spotify": sp(1)}])
        path = self.ws.dir / "in.tsv"
        path.write_text(f"TEST Nýggj\tTestsangur tvey\t{sp(2)}\n", encoding="utf-8")
        before = self.ws.xlsx.read_bytes()
        with mock.patch("sys.stdout"):
            import_songs.main([str(path), "--check", "--config", str(self.ws.config_path)])
        self.assertEqual(self.ws.xlsx.read_bytes(), before)


class ArtistVariantTests(unittest.TestCase):
    def test_variants_found_in_validation(self):
        ws = Workspace()
        try:
            ws.write([{"artist": "TEST Terji & føstufressar", "title": "Testsangur 1", "year": 2001, "spotify": sp(1)},
                      {"artist": "TEST Terji & Føstufressar", "title": "Testsangur 2", "year": 2002, "spotify": sp(2)},
                      {"artist": "TESTFaroe5", "title": "Testsangur 3", "year": 2003, "spotify": sp(3)},
                      {"artist": "TEST Faroe 5", "title": "Testsangur 4", "year": 2004, "spotify": sp(4)},
                      {"artist": "TEST Heilt annar", "title": "Testsangur 5", "year": 2005, "spotify": sp(5)}])
            variants = ws.validate().artist_variants
            names = sorted(sorted(n for n, _ in v) for v in variants)
            self.assertEqual(names, [["TEST Faroe 5", "TESTFaroe5"],
                                     ["TEST Terji & Føstufressar", "TEST Terji & føstufressar"]])
        finally:
            ws.cleanup()


if __name__ == "__main__":
    unittest.main()
