"""Tests for the single-release downloader, safety and Atlas job bookkeeping."""
import datetime as dt
import importlib.machinery
import io
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

from downloaders import bbc, youtube

ROOT = pathlib.Path(__file__).resolve().parents[1]
CLI = importlib.machinery.SourceFileLoader(
    "pvr_download_release", str(ROOT / "download_release")
).load_module()

URI = "youtube:8CFBWPSG3vc"
EP_ID = "Rugby_Womens_PWR:pwr-289127@mbligh.github.io"
RELEASE = {
    "_id": URI, "source": "youtube", "id": "8CFBWPSG3vc",
    "title": "Trailfinders Women vs Exeter Chiefs",
    "available": True, "episode_id": EP_ID,
    "metadata": {"live_status": "was_live"},
}
EPISODE = {
    "_id": EP_ID, "series_id": "Rugby_Womens_PWR",
    "season": 2025, "episode": 102,
}
MEDIA = {
    "duration_seconds": 7300.25,
    "video": {"height": 1080, "fps": 50.0, "codec": "h264"},
    "audio_tracks": 1, "audio_streams": [{"codec": "aac", "profile": "LC", "channels": 2, "sample_rate": "48000", "default": True}],
}


class YoutubeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = pathlib.Path(self.tmp.name)
        self.destination = self.directory / "match.mkv"

    def execute(self, command, **kwargs):
        self.assertIn("--no-playlist", command)
        self.assertIn("--remux-video", command)
        self.assertIn("--merge-output-format", command)
        # Crucial: leave -f and -S to the system's yt-dlp-sabr config.
        self.assertNotIn("--format", command)
        self.assertNotIn("-f", command)
        self.assertNotIn("--format-sort", command)
        self.assertNotIn("-S", command)
        self.assertNotIn("--no-config", command)
        self.assertEqual(command[-1],
                         "https://www.youtube.com/watch?v=8CFBWPSG3vc")
        out = command[command.index("--output") + 1]
        staged = pathlib.Path(out.replace("%(ext)s", "mkv"))
        staged.write_bytes(b"valid fake media from a known video")
        return subprocess.CompletedProcess(command, 0, "", "")

    def probe(self, path, *, binary):
        self.assertEqual(binary, "ffprobe")
        self.assertEqual(path.read_bytes(),
                         b"valid fake media from a known video")
        return MEDIA

    def test_valid_download_is_atomic_and_staging_is_removed(self):
        result = youtube.download(
            URI, self.destination, execute=self.execute, probe=self.probe
        )
        self.assertEqual(result, MEDIA)
        self.assertEqual(self.destination.read_bytes(),
                         b"valid fake media from a known video")
        self.assertEqual(list(self.directory.iterdir()), [self.destination])

    def test_redownload_ignores_download_archive(self):
        def execute(command, **kwargs):
            self.assertIn("--no-download-archive", command)
            return self.execute(command, **kwargs)
        youtube.download(URI, self.destination, execute=execute,
                         probe=self.probe, ignore_archive=True)

    def test_refuses_existing_destination(self):
        self.destination.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            youtube.download(URI, self.destination, execute=self.execute,
                             probe=self.probe)
        self.assertEqual(self.destination.read_bytes(), b"original")

    def test_collision_during_download_cannot_overwrite(self):
        def racing_download(command, **kwargs):
            result = self.execute(command, **kwargs)
            self.destination.write_bytes(b"competitor")
            return result
        with self.assertRaises(FileExistsError):
            youtube.download(URI, self.destination, execute=racing_download,
                             probe=self.probe)
        self.assertEqual(self.destination.read_bytes(), b"competitor")
        self.assertEqual(list(self.directory.iterdir()), [self.destination])

    def test_unverified_media_cannot_be_published(self):
        def reject(path, *, binary):
            raise ValueError("No video stream")
        with self.assertRaisesRegex(ValueError, "No video stream"):
            youtube.download(URI, self.destination, execute=self.execute,
                             probe=reject)
        self.assertFalse(self.destination.exists())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_downloader_failure_cleans_staging(self):
        def fail(command, **kwargs):
            return subprocess.CompletedProcess(command, 1, "", "downloader error")
        with self.assertRaisesRegex(RuntimeError, "yt-dlp failed"):
            youtube.download(URI, self.destination, execute=fail)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_invalid_id_and_destination_are_rejected(self):
        self.assertEqual(youtube.youtube_id(URI), "8CFBWPSG3vc")
        for value in ("youtube:../../blah", "bbc:m0034hxp",
                      "youtube:8CFBWPSG3vc?foobar", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                youtube.youtube_id(value)
        with self.assertRaisesRegex(ValueError, "absolute"):
            youtube.download(URI, "relative.mkv")
        with self.assertRaisesRegex(ValueError, "absolute"):
            youtube.download(URI, self.directory / "match.mp4")
        with self.assertRaisesRegex(ValueError, "does not exist"):
            youtube.download(URI, self.directory / "missing" / "match.mkv")


class AtlasDownloaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.destination = pathlib.Path(self.tmp.name) / "test.mkv"
        self.db = MagicMock()
        free = patch.object(CLI.shutil, "disk_usage", return_value=SimpleNamespace(free=100 * 1024**3))
        free.start()
        self.addCleanup(free.stop)
        self.db.releases.find_one.return_value = dict(RELEASE)
        self.db.episodes.find_one.return_value = dict(EPISODE)
        self.db.files.find.return_value = []
        self.db.files.find_one.return_value = None
        self.db.files.update_one.return_value.upserted_id = "id"
        self.db.jobs.update_one.return_value.modified_count = 1

    def run_cli(self, **kwargs):
        return CLI.run(
            self.db, URI, self.destination, hostname="slagg",
            output=io.StringIO(), **kwargs
        )

    def test_low_disk_space_records_failure_without_starting_tool(self):
        downloader = MagicMock()
        with patch.object(CLI.shutil, "disk_usage", return_value=SimpleNamespace(free=0)), \
                patch.dict("os.environ", {"PVR_MIN_FREE_GIB": "10"}):
            with self.assertRaisesRegex(OSError, "No space left on device"):
                self.run_cli(apply=True, downloader=downloader)
        downloader.assert_not_called()
        job = self.db.jobs.update_one.call_args.args[1]["$set"]
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error_reason"], "no_space_left_on_device")

    def test_preview_is_read_only(self):
        plan = self.run_cli()
        self.assertEqual(plan["status"], "ready")
        self.assertEqual(plan["episode"], 102)
        self.db.jobs.insert_one.assert_not_called()
        self.db.files.update_one.assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_already_owned_episode_is_skipped(self):
        other = self.destination.parent / "other.mkv"
        other.write_bytes(b"already acquired")
        self.db.files.find.return_value = [{
            "path": str(other), "episode_id": EP_ID,
            "size_bytes": other.stat().st_size
        }]
        self.assertEqual(self.run_cli()["status"], "already_owned")
        self.assertEqual(self.run_cli(apply=True)["status"], "already_owned")
        self.db.jobs.insert_one.assert_not_called()
        # Explicit alternate recording should not be blocked.
        self.assertEqual(
            self.run_cli(allow_existing_episode=True)["status"], "ready"
        )

    def test_stale_inventory_entry_does_not_block(self):
        self.db.files.find.return_value = [{
            "path": str(self.destination.parent / "missing.mkv"),
            "size_bytes": 12345
        }]
        self.assertEqual(self.run_cli()["status"], "ready")

    def test_existing_destination_is_never_overwritten(self):
        self.destination.write_bytes(b"existing, unknown")
        plan = self.run_cli()
        self.assertEqual(plan["status"], "destination_exists")
        self.assertEqual(self.run_cli(apply=True)["status"], "destination_exists")
        self.assertEqual(self.destination.read_bytes(), b"existing, unknown")
        self.db.jobs.insert_one.assert_not_called()

    def test_reject_unauthorized_and_unlinked_releases(self):
        for altered in (
            dict(RELEASE, episode_id=None),
            dict(RELEASE, available=False),
            dict(RELEASE, metadata={"live_status": "is_upcoming"}),
        ):
            self.db.releases.find_one.return_value = altered
            with self.assertRaises(ValueError):
                self.run_cli()
        self.db.releases.find_one.return_value = dict(RELEASE)
        self.db.episodes.find_one.return_value = dict(EPISODE, season=2024)
        with self.assertRaisesRegex(ValueError, "2025"):
            self.run_cli()

    def test_youtube_downloads_linked_womens_six_nations_episode(self):
        series = "Rugby_Womens_6N"
        episode_id = series + ":sixnations-w6n-2026-france-england"
        self.db.releases.find_one.return_value = dict(
            RELEASE, episode_id=episode_id, title="France vs England")
        self.db.episodes.find_one.return_value = dict(
            EPISODE, _id=episode_id, series_id=series, season=2026, episode=503)
        def save(uri, destination, **kwargs):
            self.assertEqual(uri, URI)
            pathlib.Path(destination).write_bytes(b"full match")
            return MEDIA
        self.assertEqual(self.run_cli()["status"], "ready")
        result = self.run_cli(apply=True, downloader=save)
        self.assertEqual(result["status"], "downloaded")
        registered = self.db.files.update_one.call_args.args[1]["$set"]
        self.assertEqual(registered["series_id"], series)
        self.assertEqual(registered["episode_id"], episode_id)
        self.assertEqual(registered["season"], 2026)
        self.assertEqual(registered["episode"], 503)

    def test_youtube_rejects_unsupported_series(self):
        for series in ("Rugby_Mens_6N", "Rugby_Womens_Intl", "Formula_1"):
            with self.subTest(series=series):
                self.db.episodes.find_one.return_value = dict(
                    EPISODE, series_id=series, season=2026)
                with self.assertRaisesRegex(ValueError, "Only matched"):
                    self.run_cli()

    def test_download_start_is_announced_before_adapter_runs(self):
        import contextlib
        notice = io.StringIO()
        def save(uri, destination, **kwargs):
            self.assertIn("Download started: youtube", notice.getvalue())
            self.assertIn("s2025e102", notice.getvalue())
            self.db.jobs.insert_one.assert_called_once()
            pathlib.Path(destination).write_bytes(b"downloaded video")
            return MEDIA
        with contextlib.redirect_stderr(notice):
            self.run_cli()
            self.assertEqual(notice.getvalue(), "")
            self.run_cli(apply=True, downloader=save)
            self.assertEqual(len(notice.getvalue().splitlines()), 1)
            self.run_cli(apply=True)
            self.assertEqual(len(notice.getvalue().splitlines()), 1)

    def test_redownload_passes_archive_override_to_adapter(self):
        def save(uri, destination, **kwargs):
            self.assertTrue(kwargs["ignore_archive"])
            pathlib.Path(destination).write_bytes(b"downloaded video")
            return MEDIA
        result = self.run_cli(apply=True, downloader=save, redownload=True,
                              allow_existing_episode=True)
        self.assertEqual(result["status"], "downloaded")

    def test_apply_records_file_and_successful_job(self):
        def save(uri, destination, **kwargs):
            self.assertEqual(uri, URI)
            pathlib.Path(destination).write_bytes(b"downloaded video")
            return MEDIA
        summary = self.run_cli(apply=True, downloader=save)
        self.assertEqual(summary["status"], "downloaded")
        self.assertEqual(summary["file_id"], "slagg:" + str(self.destination))
        self.assertEqual(self.db.jobs.insert_one.call_count, 1)
        self.assertEqual(self.db.jobs.update_one.call_count, 1)
        self.assertEqual(
            self.db.jobs.update_one.call_args.args[1]["$set"]["status"],
            "succeeded")
        file_upsert = self.db.files.update_one.call_args
        self.assertEqual(file_upsert.args[1]["$set"]["episode_id"], EP_ID)
        self.assertEqual(file_upsert.args[1]["$set"]["release_uri"], URI)
        self.assertEqual(file_upsert.args[1]["$set"]["media"], MEDIA)
        self.assertEqual(file_upsert.kwargs["upsert"], True)
        self.assertTrue(self.destination.exists())

    def test_bbc_and_rugbypass_adapter_dispatch_and_provenance(self):
        for uri, source, option, kw_name in [
                ("bbc:m0034hxp", "bbc", "bbc_downloader", "get_iplayer"),
                ("rugbypass:1048390", "rugbypass", "rugbypass_downloader",
                 "rugbypass")]:
            with self.subTest(source=source):
                self.destination.unlink(missing_ok=True)
                self.db.releases.find_one.return_value = dict(
                    RELEASE, _id=uri, source=source,
                    id=uri.split(":", 1)[1])
                observed = []
                def adapter(received_uri, destination, **kwargs):
                    self.assertEqual(received_uri, uri)
                    self.assertIn(kw_name, kwargs)
                    pathlib.Path(destination).write_bytes(b"full video")
                    observed.append(kwargs)
                    return MEDIA
                result = CLI.run(
                    self.db, uri, self.destination, hostname="slagg",
                    output=io.StringIO(), apply=True, **{option: adapter})
                self.assertEqual(result["status"], "downloaded")
                self.assertEqual(result["adapter"], source)
                self.assertEqual(observed[0]["ffprobe"], "ffprobe")
                self.assertEqual(self.db.jobs.insert_one.call_args.args[0]["adapter"],
                                 source)
                self.assertEqual(self.db.files.update_one.call_args.args[1]
                                 ["$set"]["release_uri"], uri)

    def test_bbc_failure_records_bounded_redacted_tool_diagnostics(self):
        uri = "bbc:m0034hxp"
        self.db.releases.find_one.return_value = dict(
            RELEASE, _id=uri, source="bbc", id="m0034hxp")

        def execute(command, **kwargs):
            return subprocess.CompletedProcess(
                command, 1, "x" * 17000 + "\nINFO: no media streams",
                "ERROR: metadata failed at https://example.org/video?pid=m0034hxp&sig=private&access_token=private\n"
                "INFO: https://www.bbc.co.uk/iplayer/episode/m0034hxp\n"
                "INFO: https://user:private@example.org/path?format=hd\n"
                "Authorization: Bearer hidden\nERROR: HTTP 403")

        def adapter(uri, destination, **kwargs):
            return bbc.download(uri, destination, execute=execute, **kwargs)

        with self.assertRaisesRegex(RuntimeError, "http 403"):
            CLI.run(self.db, uri, self.destination, hostname="slagg",
                    output=io.StringIO(), apply=True, bbc_downloader=adapter)
        job = self.db.jobs.update_one.call_args.args[1]["$set"]
        self.assertEqual(job["error_reason"], "http_403")
        diagnostic = job["tool_diagnostics"]
        self.assertIn("--pid m0034hxp", diagnostic["command"])
        self.assertEqual(diagnostic["returncode"], 1)
        self.assertIn("ERROR: HTTP 403", diagnostic["stderr"])
        self.assertIn("INFO: no media streams", diagnostic["stdout"])
        self.assertIn("truncated", diagnostic["stdout"])
        self.assertIn("https://www.bbc.co.uk/iplayer/episode/m0034hxp", diagnostic["stderr"])
        self.assertIn("https://example.org/video?pid=m0034hxp&sig=[redacted]&access_token=[redacted]",
                      diagnostic["stderr"])
        self.assertIn("https://[redacted]@example.org/path?format=hd", diagnostic["stderr"])
        self.assertNotIn("private", str(diagnostic))
        self.assertNotIn("hidden", str(diagnostic))
        self.assertFalse(self.destination.exists())

    def test_rugbypass_accepts_linked_numbered_international_series(self):
        for series in ("Rugby_Mens_Intl", "Rugby_Womens_Intl", "Rugby_Mens_Nations"):
            with self.subTest(series=series):
                self.db.releases.find_one.return_value = dict(
                    RELEASE, _id="rugbypass:1051364", source="rugbypass",
                    id="1051364", episode_id=f"{series}:fixture")
                self.db.episodes.find_one.return_value = dict(
                    EPISODE, _id=f"{series}:fixture",
                    series_id=series, season=2026, episode=501)
                result = CLI.plan(self.db, "rugbypass:1051364",
                                  self.destination, hostname="slagg")
                self.assertEqual(result["status"], "ready")
                self.assertEqual(result["series_id"], series)
                self.db.releases.find_one.return_value = dict(
                    RELEASE, _id="bbc:m0034hxp", source="bbc",
                    id="m0034hxp", episode_id=f"{series}:fixture")
                with self.assertRaisesRegex(ValueError, "Only matched"):
                    CLI.plan(self.db, "bbc:m0034hxp",
                             self.destination, hostname="slagg")
        # Unknown series cannot be used as a way around the PWR restriction.
        self.db.releases.find_one.return_value = dict(
            RELEASE, _id="rugbypass:1051364", source="rugbypass",
            id="1051364", episode_id="Rugby_Mens_Nations:fixture")
        self.db.episodes.find_one.return_value["series_id"] = "not-approved"
        with self.assertRaisesRegex(ValueError, "Only matched"):
            CLI.plan(self.db, "rugbypass:1051364",
                     self.destination, hostname="slagg")

    def test_failed_download_creates_failed_job_but_no_file(self):
        def fail(uri, destination, **kwargs):
            raise RuntimeError("source unavailable")
        with self.assertRaisesRegex(RuntimeError, "source unavailable"):
            self.run_cli(apply=True, downloader=fail)
        self.assertEqual(self.db.jobs.update_one.call_args.args[1]["$set"]["status"],
                         "failed")
        self.db.files.update_one.assert_not_called()
        self.assertFalse(self.destination.exists())

    def test_failed_db_registration_preserves_published_file(self):
        self.db.files.update_one.side_effect = RuntimeError("Atlas unavailable")
        def save(uri, destination, **kwargs):
            pathlib.Path(destination).write_bytes(b"successfully downloaded")
            return MEDIA
        with self.assertRaisesRegex(RuntimeError, "Atlas unavailable"):
            self.run_cli(apply=True, downloader=save)
        self.assertTrue(self.destination.exists())
        self.assertEqual(self.db.jobs.update_one.call_args.args[1]["$set"]["status"],
                         "failed")


if __name__ == "__main__":
    unittest.main()
