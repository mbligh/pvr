"""Offline upgrade policy, replacement and failure recovery."""
import pathlib
import tempfile
import unittest
from unittest.mock import MagicMock

from filing.upgrade import compare_and_upgrade, plan_upgrade, recovery_paths
from orchestration.acquire import incoming_path, validate_release, SOURCE_ORDER


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        self.sports = self.root / "sports"
        self.incoming = self.root / "incoming"
        self.incoming.mkdir()
        self.target = self.sports / "Rugby_Mens_6N/Season_2026/Rugby_Mens_6N-s2026e301-England_v_Ireland.mkv"
        self.target.parent.mkdir(parents=True)
        self.nfo = self.target.with_suffix(".nfo")
        self.nfo.write_text("existing sidecar")
        self.episode = {"_id": "fixture", "series_id": "Rugby_Mens_6N",
                        "season": 2026, "episode": 301,
                        "nfo_path": str(self.nfo.relative_to(self.sports)),
                        "nfo": "<episodedetails><showtitle>Rugby Mens 6N</showtitle><season>2026</season><episode>301</episode></episodedetails>"}
        self.release = {"_id": "rugby24:england-ireland", "source": "rugby24"}
        self.source = incoming_path(self.incoming, self.release)
        self.old = self.record(self.target, b"original media", 25)
        self.new = self.record(self.source, b"new", 50, self.release["_id"])
        self.db = MagicMock()
        self.db.episodes.find_one.return_value = self.episode
        self.db.files.find.return_value = [self.old, self.new]
        self.db.files.update_one.return_value.matched_count = 1
        self.db.files.replace_one.return_value.matched_count = 1
        self.db.jobs.update_one.return_value.matched_count = 1

    def record(self, path, data, fps, uri=None):
        path.write_bytes(data)
        st = path.stat()
        return {"_id": "slagg:" + str(path), "path": str(path), "host": "slagg",
                "episode_id": "fixture", "release_uri": uri,
                "size_bytes": st.st_size, "mtime_ns": st.st_mtime_ns,
                "media": {"duration_seconds": 7200, "video": {"height": 1080, "fps": fps}}}

    def plan(self, records=None, recent=None, budget=3, **kwargs):
        return plan_upgrade({"episode_id": "fixture"}, self.target, self.nfo,
                            [self.old, self.new] if records is None else records,
                            [self.release], recent or set(), self.incoming, budget,
                            validate_release=validate_release, incoming_path=incoming_path,
                            source_order=SOURCE_ORDER, **kwargs)

    def execute(self, row=None):
        return compare_and_upgrade(self.db, row or self.plan(), hostname="slagg",
                                   sports_root=self.sports, incoming_root=self.incoming,
                                   probe=lambda *a, **kw: self.new["media"])

    def repair_candidate(self, audio_tracks=1):
        self.old["release_uri"] = self.release["_id"]
        self.old["media"]["video"]["fps"] = 50
        row = self.plan(recent={self.release["_id"]}, redownload=True, sources=("rugby24",))
        self.assertEqual(row["action"], "redownload")
        self.assertEqual(row["downloads"][0]["source_uri"], self.release["_id"])
        self.assertEqual(row["candidate_file_ids"], [])
        self.source = pathlib.Path(row["downloads"][0]["incoming"])
        self.new = self.record(self.source, b"new", 25, self.release["_id"])
        self.new["media"]["audio_tracks"] = audio_tracks
        self.db.files.find.return_value = [self.old, self.new]
        return row

    def test_redownload_replaces_same_release_despite_lower_quality(self):
        row = self.repair_candidate()
        self.assertEqual(self.plan()["action"], "skip")  # never automatically promote
        self.assertEqual(self.execute(row)["status"], "redownloaded")
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(self.nfo.read_text(), "existing sidecar")
        self.assertFalse(self.source.exists())
        self.assertFalse(any(p.exists() for p in recovery_paths(self.target)))

    def test_redownload_without_audio_leaves_original(self):
        row = self.repair_candidate(audio_tracks=0)
        with self.assertRaisesRegex(ValueError, "audio track"):
            self.execute(row)
        self.assertEqual(self.target.read_bytes(), b"original media")
        self.db.files.replace_one.assert_not_called()

    def test_redownload_rejects_changed_incumbent(self):
        row = self.repair_candidate()
        self.old = self.record(self.target, b"changed original", 50, self.release["_id"])
        self.db.files.find.return_value = [self.old, self.new]
        with self.assertRaisesRegex(ValueError, "changed since"):
            self.execute(row)
        self.assertEqual(self.target.read_bytes(), b"changed original")

    def test_unseen_release_planned_once_and_cooldown_respected(self):
        self.source.unlink()
        result = self.plan([self.old])
        self.assertEqual(result["action"], "upgrade")
        self.assertEqual(result["downloads"][0]["source_uri"], self.release["_id"])
        self.assertEqual(self.plan([self.old], recent={self.release["_id"]})["action"], "skip")
        self.assertEqual(self.plan([self.old], budget=1)["action"], "skip")

    def test_higher_fps_wins_even_if_smaller(self):
        self.assertEqual(self.execute()["status"], "upgraded")
        self.assertEqual(self.target.read_bytes(), b"new")
        self.assertEqual(self.nfo.read_text(), "existing sidecar")
        self.assertFalse(self.source.exists())
        self.assertFalse(any(p.exists() for p in recovery_paths(self.target)))
        new = self.db.files.replace_one.call_args.args[1]
        self.assertEqual(new["release_uri"], self.release["_id"])
        self.assertEqual(new["media"]["video"]["fps"], 50)

    def test_fractional_high_fps_can_upgrade_low_fps(self):
        self.new["media"]["video"]["fps"] = 49.95
        self.assertEqual(self.execute()["status"], "upgraded")

    def test_48_and_50_are_same_tier_so_larger_recording_wins(self):
        self.old["media"]["video"]["fps"] = 48
        self.assertEqual(self.execute()["status"], "not_better")
        self.assertEqual(self.target.read_bytes(), b"original media")

    def test_inferior_candidate_keeps_original_and_is_not_reconsidered(self):
        self.new["media"]["video"]["fps"] = 25
        self.assertEqual(self.execute()["status"], "not_better")
        self.assertEqual(self.target.read_bytes(), b"original media")
        self.assertTrue(self.source.exists())
        self.db.files.replace_one.assert_not_called()
        self.new["upgrade_compared_at"] = True
        self.assertEqual(self.plan()["reason"], "no_uncompared_upgrade")

    def test_bbc_replaces_youtube_regardless_of_quality(self):
        self.old["release_uri"] = "youtube:-zIjgkPOIFs"
        self.old["media"]["video"]["fps"] = 58
        self.new["release_uri"] = "bbc:l0059713"
        self.new["media"]["video"].update(height=720, fps=25)
        # A fresh verified local copy can be compared even if the same BBC
        # release was downloaded/replaced under the old policy.
        self.old["upgrade_seen_uris"] = [self.old["release_uri"], self.new["release_uri"]]
        self.assertEqual(self.plan()["candidate_file_ids"], [self.new["_id"]])
        self.assertEqual(self.execute()["status"], "upgraded")
        self.assertEqual(self.db.files.replace_one.call_args.args[1]["release_uri"],
                         "bbc:l0059713")

    def test_youtube_never_replaces_eligible_bbc(self):
        self.old["release_uri"] = "bbc:l0059713"
        self.new["release_uri"] = "youtube:-zIjgkPOIFs"
        self.assertEqual(self.execute()["status"], "not_better")
        self.assertEqual(self.target.read_bytes(), b"original media")

    def test_ineligible_bbc_does_not_block_youtube(self):
        self.old["release_uri"] = "bbc:l0059713"
        self.old["media"]["duration_seconds"] = 1000
        self.new["release_uri"] = "youtube:-zIjgkPOIFs"
        self.assertEqual(self.execute()["status"], "upgraded")

    def test_failed_atlas_commit_retains_both_copies(self):
        self.db.files.replace_one.side_effect = RuntimeError("Atlas unavailable")
        with self.assertRaises(RuntimeError):
            self.execute()
        backup, stage = recovery_paths(self.target)
        self.assertEqual(backup.read_bytes(), b"original media")
        self.assertEqual(self.source.read_bytes(), b"new")
        self.assertEqual(self.plan()["reason"], "upgrade_requires_reconciliation")

    def test_f1_commentary_upgrade_uses_short_session_threshold(self):
        self.episode.update(series_id="Formula_1", season=2026, episode=301,
                            duration=1800,
                            nfo="<episodedetails><showtitle>Formula 1</showtitle><season>2026</season><episode>301</episode></episodedetails>")
        self.target = self.sports / "Formula_1/Season_2026/Formula_1-s2026e301-Qualifying.mkv"
        self.target.parent.mkdir(parents=True)
        self.nfo = self.target.with_suffix(".nfo")
        self.nfo.write_text(self.episode["nfo"])
        self.episode["nfo_path"] = str(self.nfo.relative_to(self.sports))
        self.old = self.record(self.target, b"original media", 50, "reddit-teletz:old12345")
        self.new = self.record(self.source, b"new", 25, "reddit-teletz:new12345")
        for r in (self.old, self.new):
            r["media"]["duration_seconds"] = 1800
        self.db.files.find.return_value = [self.old, self.new]
        self.db.releases.find.return_value = [
            {"_id": self.old["release_uri"], "metadata": {"commentary": "f1tv"}},
            {"_id": self.new["release_uri"], "metadata": {"commentary": "sky"}}]
        row = {"episode_id": "fixture", "destination": str(self.target),
               "incumbent_file_id": self.old["_id"],
               "candidate_file_ids": [self.new["_id"]], "downloads": []}
        self.assertEqual(self.execute(row)["status"], "upgraded")
        self.assertEqual(self.target.read_bytes(), b"new")

    def test_unverified_target_cannot_be_replaced(self):
        self.target.write_bytes(b"changed")
        self.assertEqual(self.plan()["reason"], "unverified_incumbent")


if __name__ == "__main__":
    unittest.main()
