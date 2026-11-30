"""Offline archive indexing, strict season matching and release linking."""
import datetime as dt
import importlib.machinery
import io
import json
from pathlib import Path
from types import SimpleNamespace
import unittest

from matchers import womens_sixnations as matcher
from test_match_releases import FakeDB, matcher_cli

ROOT = Path(__file__).resolve().parents[1]
youtube = importlib.machinery.SourceFileLoader(
    "pvr_archive_youtube", str(ROOT / "indexers/youtube")).load_module()
TITLE = "Scotland v England - Women's Six Nations Rugby 2026"
RELEASE = {"_id": "youtube:qZMizppsJTw", "source": "youtube",
           "title": TITLE, "available": True, "duration": 6500,
           "metadata": {"catalogue": matcher.CATALOGUE, "upload_date": "20260419"}}


def fixture(year, series=matcher.SERIES_ID, **changes):
    return dict({"_id": f"{series}:{year}", "series_id": series, "season": year,
                 "episode": 201, "home": "Scotland", "away": "England",
                 "scheduled_date": f"{year}-04-18"}, **changes)


class ArchiveTests(unittest.TestCase):
    def test_title_year_and_order_are_mandatory(self):
        episodes = [fixture(2025), fixture(2026), fixture(2027),
                    fixture(2026, "Rugby_Mens_6N")]
        result = matcher.match_release(RELEASE, episodes)
        self.assertEqual(result["episode_id"], fixture(2026)["_id"])
        self.assertEqual(result["date_basis"], "title_season")
        self.assertEqual(matcher.match_release(RELEASE, [fixture(2025)])["status"],
                         "no_fixture")
        self.assertEqual(matcher.match_release(RELEASE, [fixture(2026, home="England",
                         away="Scotland")])["status"], "no_fixture")
        self.assertEqual(matcher.match_release(RELEASE, [fixture(2026),
                         fixture(2026, _id="duplicate")])["status"], "ambiguous")

    def test_old_and_unverified_uploads_and_nonmatches_are_rejected(self):
        for row in (dict(RELEASE, title=TITLE.replace("2026", "2025")),
                    dict(RELEASE, title=TITLE.replace(" 2026", "")),
                    dict(RELEASE, title=TITLE + " Highlights"),
                    dict(RELEASE, duration=300),
                    dict(RELEASE, available=False),
                    dict(RELEASE, metadata={"catalogue": matcher.CATALOGUE}),
                    dict(RELEASE, metadata=dict(RELEASE["metadata"], upload_date="20251231"))):
            with self.subTest(row=row):
                self.assertNotEqual(matcher.match_release(row, [fixture(2026)])["status"],
                                    "candidate")

    def test_archive_discovery_cutoff_and_filter(self):
        calls = []
        def video(id_, title, uploaded=None):
            row = {"id": id_, "title": title, "live_status": "not_live", "duration": 6500}
            if uploaded:
                row["upload_date"] = uploaded
            return row
        current = video("qZMizppsJTw", TITLE, "20260419")
        old = video("AAAAAAAAAAA", TITLE.replace("2026", "2025"), "20251231")
        other = video("BBBBBBBBBBB", "Women's World Cup 2026", "20260419")
        def execute(command, **kwargs):
            url = command[-1]
            calls.append(url)
            rows = ([current, old, other] if url == youtube.WOMENS_6N_URL
                    else [current] if url.endswith(current["id"]) else [old])
            return SimpleNamespace(returncode=0, stderr="",
                                   stdout="\n".join(json.dumps(r) for r in rows))
        rows = youtube.discover_womens_6n(execute=execute)
        self.assertEqual([r["id"] for r in rows], [current["id"]])
        self.assertTrue(matcher.is_archive(rows[0]))
        self.assertEqual(len(calls), 3)

    def test_existing_linker_writes_exact_season_and_preserves_provenance(self):
        db = FakeDB([fixture(2026), fixture(2025)], [RELEASE])
        report = matcher_cli.run(db, source="youtube", apply=True,
                                 stream=io.StringIO(), summary_stream=io.StringIO())
        self.assertEqual(report["linked"], 1)
        stored = db.releases.documents[0]
        self.assertEqual(stored["episode_id"], fixture(2026)["_id"])
        self.assertEqual(stored["match_method"], matcher.METHOD)
        self.assertEqual(stored["match_details"]["upload_date"], "2026-04-19")
