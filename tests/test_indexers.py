"""Offline tests for BBC/YouTube discovery and the common JSONL ingest contract."""
import importlib.machinery
import io
import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load(path, name):
    return importlib.machinery.SourceFileLoader(name, str(ROOT / path)).load_module()


bbc = load("indexers/bbc", "pvr_index_bbc")
youtube = load("indexers/youtube", "pvr_index_youtube")
ingest = load("index_releases", "pvr_release_ingest")


class BBCIndexTests(unittest.TestCase):
    def example(self):
        return {"type": "episode", "id": "m0034hxp",
                "live": False, "status": "available",
                "title": "Premiership Women's Rugby",
                "subtitle": "2026/27: Loughborough Lightning v Trailfinders",
                "release_date": "20 Nov 2026",
                "tleo_id": "m001mnb5"}

    def test_release_fields_and_identity(self):
        item = bbc.convert_episode(self.example(), "m001mnb5")
        self.assertEqual(item["source"], "bbc")
        self.assertEqual(item["id"], "m0034hxp")
        self.assertEqual(item["uri"], "bbc:m0034hxp")
        self.assertEqual(item["published"], "2026-11-20")
        self.assertIn("Loughborough", item["title"])

    def test_discover_deduplicates_and_filters(self):
        urls = []
        def fake(url):
            urls.append(url)
            return {"programme_episodes": {"count": 1, "elements": [
                self.example(), dict(self.example())]}}
        result = bbc.discover("m001mnb5", search="lightning", fetch=fake)
        self.assertEqual(len(result), 1)
        self.assertEqual(len(urls), 1)
        self.assertIn("page=1", urls[0])
        self.assertIn("mixin=live", urls[0])
        self.assertEqual(bbc.discover("m001mnb5", search="no match", fetch=fake), [])

    def test_only_explicitly_nonlive_available_episodes(self):
        for value in (True, None, 0, "false"):
            with self.subTest(live=value):
                self.assertIsNone(bbc.convert_episode(dict(self.example(), live=value), "m001mnb5"))
        for value in ("unavailable", "upcoming", None):
            with self.subTest(status=value):
                self.assertIsNone(bbc.convert_episode(dict(self.example(), status=value), "m001mnb5"))
        for field in ("live", "status"):
            episode = self.example()
            del episode[field]
            with self.subTest(missing=field):
                self.assertIsNone(bbc.convert_episode(episode, "m001mnb5"))

    def test_live_episode_is_reconsidered_when_available_on_demand(self):
        episode = dict(self.example(), id="l0059713", type="episode_large", live=True)
        completed = self.example()

        def fake(url):
            return {"programme_episodes": {"count": 2, "elements": [episode, completed]}}

        self.assertEqual([r["id"] for r in bbc.discover("m001mnb5", fetch=fake)],
                         ["m0034hxp"])
        episode["live"] = False
        self.assertEqual({r["id"] for r in bbc.discover("m001mnb5", fetch=fake)},
                         {"m0034hxp", "l0059713"})

    def test_invalid_response_rejected(self):
        with self.assertRaises(ValueError):
            bbc.discover("m001mnb5", fetch=lambda _: {"something_else": []})
        self.assertIsNone(bbc.convert_episode({"id": "bad", "title": "Invalid"}, "m001mnb5"))


class YouTubeIndexTests(unittest.TestCase):
    def test_archived_stream_and_upcoming_excluded(self):
        replay = {"id": "bdxiq73pR-I",
                  "title": "LIVE JAECOO PWR Loughborough Lightning vs Trailfinders Women",
                  "live_status": "was_live", "duration": 7920}
        pending = {"id": "aaaaaaaaaaa", "title": "Upcoming match",
                   "live_status": "is_upcoming"}
        def fake(command, **kwargs):
            self.assertNotIn("--flat-playlist", command)
            self.assertIn("--skip-download", command)
            self.assertIn("--dump-json", command)
            self.assertIn("--playlist-end", command)
            return subprocess.CompletedProcess(command, 0,
                stdout=json.dumps(replay) + "\n" + json.dumps(pending) + "\n",
                stderr="")
        releases = youtube.discover(search="Lightning", execute=fake)
        self.assertEqual(len(releases), 1)
        self.assertEqual(releases[0]["uri"], "youtube:bdxiq73pR-I")
        self.assertEqual(releases[0]["duration"], 7920)
        self.assertTrue(releases[0]["available"])
        self.assertNotIn("available", youtube.convert_video({
            "id": "bdxiq73pR-I", "title": "Unclassified"}))


    def test_default_pwr_sources_deduplicate_and_resolve_only_playlist_extras(self):
        streamed = {"id": "bdxiq73pR-I",
                    "title": "Loughborough Lightning vs Trailfinders Women",
                    "live_status": "was_live", "release_date": "20261120"}
        replay = {"id": "OWCDRBoSqmY",
                  "title": "LIVE Premiership Women's Rugby | Saracens vs Trailfinders Women",
                  "live_status": "not_live", "upload_date": "20260609",
                  "duration": 6190}
        pending = {"id": "aaaaaaaaaaa", "title": "Upcoming match",
                   "live_status": "is_upcoming"}
        urls = []

        def fake(command, **kwargs):
            url = command[-1]
            urls.append(url)
            if url == youtube.DEFAULT_URL:
                self.assertIn("--flat-playlist", command)
                rows = [streamed]
            elif url == youtube.FULL_MATCH_PLAYLIST:
                self.assertIn("--flat-playlist", command)
                rows = [streamed, replay, pending]
            elif url.endswith(streamed["id"]):
                self.assertNotIn("--flat-playlist", command)
                rows = [streamed]
            elif url == "https://www.youtube.com/watch?v=OWCDRBoSqmY":
                self.assertNotIn("--flat-playlist", command)
                rows = [replay]
            else:
                self.fail("Unexpected metadata request: " + url)
            return subprocess.CompletedProcess(
                command, 0, stdout="".join(json.dumps(r) + "\n" for r in rows),
                stderr="")

        rows = youtube.discover_pwr(execute=fake)
        self.assertEqual([r["id"] for r in rows],
                         ["bdxiq73pR-I", "OWCDRBoSqmY"])
        self.assertEqual(rows[1]["published"], "2026-06-09")
        self.assertEqual(rows[1]["duration"], 6190)
        self.assertEqual(urls, [
            youtube.DEFAULT_URL, youtube.FULL_MATCH_PLAYLIST,
            "https://www.youtube.com/watch?v=bdxiq73pR-I",
            "https://www.youtube.com/watch?v=OWCDRBoSqmY"])

        urls.clear()
        flat = youtube.discover_pwr(flat=True, execute=fake)
        self.assertEqual([r["id"] for r in flat],
                         ["bdxiq73pR-I", "OWCDRBoSqmY"])
        self.assertEqual(urls, [youtube.DEFAULT_URL, youtube.FULL_MATCH_PLAYLIST])

    def test_original_livestream_date_preferred_over_upload(self):
        import datetime as dt
        original = dt.datetime(2026, 11, 20, 19, 30, tzinfo=dt.timezone.utc)
        video = {"id": "bdxiq73pR-I", "title": "Loughborough vs Trailfinders",
                 "live_status": "was_live",
                 "release_timestamp": int(original.timestamp()),
                 "timestamp": int(original.timestamp()) + 86400,
                 "upload_date": "20261121"}
        release = youtube.convert_video(video)
        self.assertEqual(release["published"], "2026-11-20T19:30:00+00:00")
        self.assertEqual(release["metadata"]["date_basis"], "release_timestamp")
        self.assertEqual(release["metadata"]["upload_date"], "20261121")
        self.assertEqual(release["metadata"]["timestamp"], video["timestamp"])

    def test_release_and_upload_date_fallback(self):
        template = {"id": "bdxiq73pR-I", "title": "An old PWR match"}
        for field, value, expected in [
            ("release_date", "20251120", "2025-11-20"),
            ("timestamp", 1763668800, "2025-11-20T20:00:00+00:00"),
            ("upload_date", "20251121", "2025-11-21"),
        ]:
            with self.subTest(field=field):
                item = youtube.convert_video(dict(template, **{field: value}))
                self.assertEqual(item["published"], expected)
                self.assertEqual(item["metadata"]["date_basis"], field)
        self.assertNotIn("published", youtube.convert_video(
            dict(template, upload_date="not a date")))
        self.assertNotIn("published", youtube.convert_video(dict(
            template, upload_date="20259999", timestamp=-1)))

    def test_fast_listing_explicit_and_does_not_invent_dates(self):
        video = {"id": "bdxiq73pR-I", "title": "A PWR match",
                 "live_status": "was_live"}
        def fake(command, **kwargs):
            self.assertIn("--flat-playlist", command)
            self.assertIn("--skip-download", command)
            return subprocess.CompletedProcess(command, 0, json.dumps(video), "")
        records = youtube.discover(flat=True, execute=fake)
        self.assertEqual(len(records), 1)
        self.assertNotIn("published", records[0])

    def test_complete_metadata_discovery_filters_finished_videos(self):
        import datetime as dt
        original = dt.datetime(2026, 11, 20, 19, 30, tzinfo=dt.timezone.utc)
        done = {"id": "bdxiq73pR-I", "title": "Loughborough vs Trailfinders",
                "release_timestamp": int(original.timestamp()),
                "live_status": "was_live"}
        ongoing = {"id": "aaaaaaaaaaa", "title": "Other match",
                   "live_status": "post_live"}
        def fake(command, **kwargs):
            self.assertNotIn("--flat-playlist", command)
            return subprocess.CompletedProcess(
                command, 0, json.dumps(done) + "\n" + json.dumps(ongoing), "")
        releases = youtube.discover(execute=fake)
        self.assertEqual([r["id"] for r in releases], ["bdxiq73pR-I"])
        self.assertEqual(releases[0]["published"], "2026-11-20T19:30:00+00:00")

    def test_scheduled_upcoming_livestreams_are_skipped_without_losing_replays(self):
        replay = {"id": "bdxiq73pR-I", "title": "Loughborough vs Trailfinders",
                  "live_status": "was_live", "release_date": "20261120"}
        upcoming_errors = (
            "ERROR: [youtube] WgK6oZbpfhs: This live event will begin in 36 hours.\n"
            "ERROR: [youtube] u4rvkGzMriw: This live event will begin in 34 hours.\n"
            "ERROR: [youtube] Mo0ULtfqqts: This live event will begin in 11 hours.\n"
        )
        def fake(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, json.dumps(replay) + "\n",
                                               upcoming_errors)
        records = youtube.discover(execute=fake)
        self.assertEqual([r["uri"] for r in records], ["youtube:bdxiq73pR-I"])
        self.assertEqual(records[0]["published"], "2026-11-20")

    def test_upcoming_errors_only_can_produce_empty_catalogue(self):
        error = "ERROR: [youtube] WgK6oZbpfhs: This live event will begin in 36 hours.\n"
        def fake(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, "", error)
        self.assertEqual(youtube.discover(execute=fake), [])

    def test_mixed_upcoming_and_unexpected_failures_abort(self):
        replay = json.dumps({"id": "bdxiq73pR-I", "title": "Match"})
        for errors in [
            "ERROR: [youtube] WgK6oZbpfhs: This live event will begin in 36 hours.\n"
            "ERROR: [youtube] xxxxxxxxxxx: Video unavailable\n",
            "ERROR: [youtube] xxxxxxxxxxx: Sign in to confirm you are not a bot\n",
            "ERROR: playlist request failed\n",
            "",
        ]:
            with self.subTest(errors=errors):
                def fake(command, **kwargs):
                    return subprocess.CompletedProcess(command, 1, replay + "\n", errors)
                with self.assertRaises(RuntimeError):
                    youtube.discover(execute=fake)

    def test_failures_do_not_emit_partial_data(self):
        def fake(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, stdout="", stderr="failed")
        with self.assertRaises(RuntimeError):
            youtube.discover(execute=fake)
        self.assertIsNone(youtube.convert_video({
            "id": "aaaaaaaaaaa", "title": "Live", "live_status": "is_live"}))


class ReleaseImporterTests(unittest.TestCase):
    def test_validate_pvr_releases_and_source_id(self):
        item = {"source": "bbc", "id": "m0034hxp",
                "uri": "bbc:m0034hxp", "title": "A match"}
        self.assertEqual(ingest.validate(item), item)
        for data in [dict(item, uri="youtube:m0034hxp"),
                     dict(item, id="bad:identifier"),
                     dict(item, title=""),
                     dict(item, available="yes")]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                ingest.validate(data)

    def test_record_input_atomic_and_operational_fields_excluded(self):
        first = {"source": "youtube", "id": "bdxiq73pR-I",
                 "uri": "youtube:bdxiq73pR-I", "title": "PWR match",
                 "episode_id": "untrusted", "download_status": "success"}
        records = ingest.read_records(io.StringIO(json.dumps(first) + "\n"))
        self.assertEqual(set(records), {"youtube:bdxiq73pR-I"})
        self.assertNotIn("episode_id", records[first["uri"]])
        self.assertNotIn("download_status", records[first["uri"]])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            ingest.read_records(io.StringIO(
                json.dumps(first) + "\n" + json.dumps(first) + "\n"))


if __name__ == "__main__":
    unittest.main()
