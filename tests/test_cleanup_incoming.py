"""Cleanup refuses unverified files and preserves better and active candidates."""
import datetime as dt
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import MagicMock

from downloaders.staged import run_checked
from orchestration.cleanup import reclaim
from orchestration.locks import episode_lock


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.incoming = root / "incoming"
        self.incoming.mkdir()
        self.sports = root / "sports"
        self.episode = {"_id": "test", "series_id": "Rugby_Womens_PWR",
                        "season": 2026, "episode": 101,
                        "nfo_path": "Rugby_Womens_PWR/Season_2026/Rugby_Womens_PWR-s2026e101-Test.nfo"}
        self.nfo = self.sports / self.episode["nfo_path"]
        self.nfo.parent.mkdir(parents=True)
        self.nfo.write_text("<episodedetails/>")
        self.target = self.nfo.with_suffix(".mkv")
        self.target.write_bytes(b"x" * 100)
        self.candidate = self.incoming / "pvr-candidate.mkv"
        self.candidate.write_bytes(b"x" * 50)
        self.db = MagicMock()
        def row(path, uri):
            st = path.stat()
            return {"_id": "slagg:" + str(path), "host": "slagg",
                    "episode_id": "test", "series_id": "Rugby_Womens_PWR",
                    "path": str(path), "release_uri": uri, "size_bytes": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                    "media": {"duration_seconds": 7200, "video": {"fps": 50, "height": 1080}}}
        self.installed = row(self.target, "bbc:m0034hxp")
        self.other = row(self.candidate, "youtube:12345678901")
        self.db.files.find.return_value = [self.other]
        self.db.files.find_one.side_effect = lambda q: (
            self.other if q["_id"] == self.other["_id"] else self.installed)
        self.db.episodes.find_one.return_value = self.episode
        self.db.jobs.find_one.return_value = None
        self.stream = io.StringIO()

    def cleanup(self, apply=False):
        return reclaim(self.db, sports_root=self.sports, incoming_root=self.incoming,
                       hostname="slagg", apply=apply, stream=self.stream)

    def test_preview_then_remove_only_redundant(self):
        self.assertEqual(self.cleanup()["files"], 1)
        self.assertTrue(self.candidate.exists())
        self.db.files.update_one.assert_not_called()
        self.assertEqual(self.cleanup(True)["bytes"], 50)
        self.assertFalse(self.candidate.exists())
        self.assertTrue(self.target.exists())
        self.db.files.update_one.assert_called_once()

    def test_missing_canonical_or_changed_candidate_is_not_removed(self):
        self.target.unlink()
        self.assertEqual(self.cleanup(True)["files"], 0)
        self.assertTrue(self.candidate.exists())

    def test_better_candidate_is_not_removed(self):
        self.installed["release_uri"] = "rugbypass:123"
        self.installed["media"]["video"]["fps"] = 25
        self.assertEqual(self.cleanup(True)["files"], 0)
        self.assertTrue(self.candidate.exists())

    def test_bbc_preference_controls_cleanup_in_both_directions(self):
        self.installed["release_uri"] = "youtube:12345678901"
        self.other["release_uri"] = "bbc:l0059713"
        self.other["media"]["video"]["fps"] = 25
        self.assertEqual(self.cleanup(True)["files"], 0)
        self.assertTrue(self.candidate.exists())
        self.installed["release_uri"] = "bbc:l0059713"
        self.other["release_uri"] = "youtube:12345678901"
        self.installed["media"]["video"]["fps"] = 25
        self.other["media"]["video"]["fps"] = 50
        self.assertEqual(self.cleanup(True)["files"], 1)
        self.assertFalse(self.candidate.exists())

    def test_active_episode_and_reconciliation_are_protected(self):
        with episode_lock(self.incoming, "test"):
            self.assertEqual(self.cleanup(True)["files"], 0)
        self.db.jobs.find_one.return_value = {"status": "running"}
        self.assertEqual(self.cleanup(True)["files"], 0)
        self.assertTrue(self.candidate.exists())

    def test_old_staging_only(self):
        old = self.incoming / ".pvr-download-abcdefgh"
        old.mkdir()
        t = dt.datetime.now(dt.timezone.utc).timestamp() - 8 * 86400
        os.utime(old, (t, t))
        partial = self.incoming / ".pvr-transfernow-keep"
        partial.mkdir()
        self.assertEqual(self.cleanup(True)["staging"], 1)
        self.assertFalse(old.exists())
        self.assertTrue(partial.exists())

    def test_staged_failure_keeps_safe_category_not_private_output(self):
        import subprocess
        def execute(*args, **kwargs):
            return subprocess.CompletedProcess([], 1, "No space left on device https://private/token", "")
        with self.assertRaisesRegex(RuntimeError, "No space left on device|no space left on device") as result:
            run_checked(["get_iplayer"], execute=execute)
        self.assertNotIn("private", str(result.exception))


if __name__ == "__main__":
    unittest.main()
