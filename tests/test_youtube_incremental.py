"""Offline regression tests for incremental YouTube metadata discovery."""
import datetime as dt
import io
import json
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from test_indexers import youtube
from test_refresh_releases import CLI
from orchestration import polling

NOW = dt.datetime(2026, 12, 12, tzinfo=dt.timezone.utc)
BLOCKED = "u4rvkGzMriw"
OLD = "AAAAAAAAAAA"
NEW = "BBBBBBBBBBB"
PENDING = "CCCCCCCCCCC"
ARCHIVE = "DDDDDDDDDDD"
COPYRIGHT = "Video unavailable. It was blocked due to the claimed content by SME."


def video(video_id, title="PWR full match", **kwargs):
    return dict({"id": video_id, "title": title, "live_status": "was_live",
                 "release_date": "20261122", "upload_date": "20261122",
                 "duration": 8000}, **kwargs)


def existing(video_id, **kwargs):
    return dict(youtube.convert_video(video(video_id)), **kwargs)


class FakeYt:
    def __init__(self, streams=(), playlist=(), archive=(), details=None, errors=None):
        self.listings = {youtube.DEFAULT_URL: streams, youtube.FULL_MATCH_PLAYLIST: playlist,
                         youtube.WOMENS_6N_URL: archive}
        self.details = details or {}
        self.errors = errors or {}
        self.calls = []

    def __call__(self, command, **kwargs):
        url = command[-1]
        self.calls.append(url)
        assert "--skip-download" in command
        if url in self.listings:
            assert "--flat-playlist" in command
            rows = self.listings[url]
            error = ""
        else:
            assert "--flat-playlist" not in command
            video_id = url.split("=")[-1]
            rows = self.details.get(video_id, [])
            error = self.errors.get(video_id, "")
        return subprocess.CompletedProcess(command, int(bool(error)),
                                           "\n".join(map(json.dumps, rows)), error)

    @property
    def extracted(self):
        return [url.split("=")[-1] for url in self.calls if "watch?v=" in url]


class IncrementalTests(unittest.TestCase):
    def test_one_batch_lookup_and_dedup_across_all_catalogues(self):
        archive = video(ARCHIVE, "Scotland v England Women's Six Nations 2026")
        old = existing(OLD, episode_id="existing", file_state="downloaded")
        stored_archive = youtube.convert_video(archive)
        yt = FakeYt(streams=[video(OLD), video(NEW)], playlist=[video(NEW), video(OLD)],
                    archive=[archive], details={NEW: [video(NEW)]})
        lookup = MagicMock(return_value={OLD: old, ARCHIVE: stored_archive})
        changes = {}
        rows = youtube.discover_all(execute=yt, lookup=lookup, changes=changes, now=NOW)
        lookup.assert_called_once_with(sorted([OLD, NEW, ARCHIVE]))
        self.assertEqual(yt.extracted, [NEW])
        self.assertEqual({r["id"] for r in rows}, {OLD, NEW, ARCHIVE})
        self.assertEqual(changes["cached"], {OLD, ARCHIVE})
        self.assertEqual(changes["archive_labels"], {ARCHIVE})
        self.assertNotIn("episode_id", rows[0])
        self.assertNotIn("catalogue", stored_archive["metadata"])

    def test_incomplete_metadata_and_force(self):
        for stored, force in ((existing(OLD, duration=None), False),
                              (existing(OLD, published=None), False),
                              (existing(OLD), True)):
            with self.subTest(stored=stored, force=force):
                yt = FakeYt(streams=[video(OLD)], details={OLD: [video(OLD)]})
                out = youtube.discover_pwr(execute=yt, lookup=lambda _: {OLD: stored},
                                           force=force, now=NOW)
                self.assertEqual(yt.extracted, [OLD])
                self.assertEqual(out[0]["duration"], 8000)

    def test_confirmed_block_does_not_abort_new_video_and_cooldown_expires(self):
        yt = FakeYt(streams=[video(BLOCKED), video(NEW)],
                    playlist=[video(BLOCKED)], details={NEW: [video(NEW)]},
                    errors={BLOCKED: f"ERROR: [youtube] {BLOCKED}: {COPYRIGHT}"})
        changes = {}
        rows = youtube.discover_pwr(execute=yt, changes=changes, now=NOW)
        self.assertEqual([r["id"] for r in rows], [NEW])
        status = changes["unavailable"][BLOCKED]
        self.assertEqual(status["reason"], "copyright")
        self.assertEqual(status["retry_not_before"], NOW + dt.timedelta(days=7))
        stored = existing(BLOCKED, available=False, youtube_metadata_check=status)
        for when, force, expected in ((NOW + dt.timedelta(days=6), False, []),
                                      (NOW + dt.timedelta(days=7), False, [BLOCKED]),
                                      (NOW, True, [BLOCKED])):
            with self.subTest(when=when, force=force):
                yt = FakeYt(streams=[video(BLOCKED)], details={BLOCKED: [video(BLOCKED)]})
                changes = {}
                rows = youtube.discover_pwr(execute=yt, lookup=lambda _: {BLOCKED: stored},
                                           changes=changes, now=when, force=force)
                self.assertEqual(yt.extracted, expected)
                self.assertEqual([r["id"] for r in rows], expected)
                self.assertEqual(changes["checked"], set(expected))

    def test_upcoming_not_cached_and_can_be_discovered_next_run(self):
        yt = FakeYt(streams=[video(PENDING, live_status="is_upcoming"), video(NEW)],
                    errors={NEW: f"ERROR: [youtube] {NEW}: This live event will begin in 2 hours."})
        changes = {}
        self.assertEqual(youtube.discover_pwr(execute=yt, changes=changes, now=NOW), [])
        self.assertEqual(yt.extracted, [NEW])
        self.assertEqual(changes["unavailable"], {})
        yt = FakeYt(streams=[video(PENDING), video(NEW)],
                    details={PENDING: [video(PENDING)], NEW: [video(NEW)]})
        self.assertEqual(len(youtube.discover_pwr(execute=yt, now=NOW)), 2)

    def test_precise_errors_and_mixed_systemic_error(self):
        for message, reason in [(COPYRIGHT, "copyright"),
                                ("Private video. Sign in if you've been granted access to this video", "private"),
                                ("Video unavailable. This video has been removed by the uploader", "deleted"),
                                ("Video unavailable. The uploader has not made this video available in your country", "geo")]:
            error = f"ERROR: [youtube] {BLOCKED}: {message}"
            self.assertEqual(youtube.skipped_errors(error), {BLOCKED: reason})
            upcoming = f"ERROR: [youtube] {PENDING}: This live event will begin in 1 hour."
            self.assertEqual(youtube.skipped_errors(error + "\n" + upcoming),
                             {BLOCKED: reason, PENDING: "upcoming"})
            for failure, code in [
                ("Sign in to confirm you’re not a bot", "youtube_bot_detection"),
                ("HTTP Error 429: Too Many Requests", "youtube_rate_limited"),
                ("Connection timed out", "youtube_network"),
                ("Video unavailable", "youtube_extraction_failed"),
            ]:
                mixed = error + f"\nERROR: [youtube] {NEW}: {failure}"
                self.assertIsNone(youtube.skipped_errors(mixed))
                for rc in (0, 1):
                    stderr = io.StringIO()
                    with patch("sys.stderr", stderr), self.assertRaises(RuntimeError):
                        youtube.discover(execute=lambda cmd, **kw:
                            subprocess.CompletedProcess(cmd, rc, "", mixed))
                    self.assertEqual(polling.youtube_failure_reason(stderr.getvalue()), code)
        self.assertEqual(polling.youtube_failure_reason("YouTube failure: secret URL"),
                         "youtube_extraction_failed")

    def test_systemic_failure_does_not_stage_partial_cache(self):
        yt = FakeYt(streams=[video(BLOCKED), video(NEW)],
                    errors={BLOCKED: f"ERROR: [youtube] {BLOCKED}: {COPYRIGHT}",
                            NEW: f"ERROR: [youtube] {NEW}: HTTP Error 429"})
        changes = {}
        with self.assertRaises(RuntimeError):
            youtube.discover_pwr(execute=yt, changes=changes, now=NOW)
        self.assertEqual(changes, {})


class PersistenceTests(unittest.TestCase):
    def run_refresh(self, apply, force=False):
        db = MagicMock()
        db.releases.find.return_value = [existing(OLD, episode_id="existing")]
        yt = FakeYt(streams=[video(OLD), video(BLOCKED), video(NEW)],
                    details={OLD: [video(OLD)], NEW: [video(NEW)]},
                    errors={BLOCKED: f"ERROR: [youtube] {BLOCKED}: {COPYRIGHT}"})
        def scan(sources, **kwargs):
            return {"youtube": youtube.discover_pwr(
                execute=yt, lookup=kwargs["youtube_lookup"],
                changes=kwargs["youtube_changes"],
                force=kwargs["youtube_force_metadata"], now=NOW)}
        indexer = CLI.load_file("incremental_ingest", "index_releases")
        indexer.upsert_releases = MagicMock()
        matcher = MagicMock()
        matcher.run.return_value = {}
        with patch.object(CLI, "load_file", side_effect=[indexer, matcher]):
            result = CLI.run(db, sources=("youtube",), youtube_category="pwr",
                             apply=apply, youtube_force_metadata=force,
                             discover=scan, output=io.StringIO())
        return db, yt, indexer, result

    def test_preview_batch_read_only(self):
        db, yt, indexer, result = self.run_refresh(False)
        self.assertEqual(result["total_releases"], 2)
        db.releases.find.assert_called_once()
        self.assertEqual(set(db.releases.find.call_args.args[0]["_id"]["$in"]),
                         {"youtube:" + i for i in (OLD, BLOCKED, NEW)})
        indexer.upsert_releases.assert_not_called()
        db.releases.update_one.assert_not_called()
        db.releases.update_many.assert_not_called()
        db.indexer_poll_state.update_one.assert_not_called()

    def test_apply_preserves_provenance_and_existing_associations(self):
        db, yt, indexer, result = self.run_refresh(True)
        self.assertEqual(yt.extracted, [BLOCKED, NEW])
        self.assertEqual(set(indexer.upsert_releases.call_args.args[1]), {"youtube:" + NEW})
        blocked = db.releases.update_one.call_args.args
        self.assertEqual(blocked[0], {"_id": "youtube:" + BLOCKED})
        self.assertEqual(set(blocked[1]["$set"]), {"available", "youtube_metadata_check"})
        self.assertFalse(blocked[1]["$set"]["available"])
        self.assertNotIn("episode_id", blocked[1]["$setOnInsert"])
        self.assertEqual(db.releases.update_many.call_args_list[0].args[0],
                         {"_id": {"$in": ["youtube:" + OLD]}})
        self.assertEqual(db.indexer_poll_state.update_one.call_args.args[0], {"_id": "youtube"})

    def test_force_refresh_forwarded(self):
        _, yt, _, _ = self.run_refresh(False, force=True)
        self.assertEqual(yt.extracted, [OLD, BLOCKED, NEW])
