import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from dashboard.match import render_match
from dashboard.player_edit import portrait_url, player_update
from schedulers.rugby.pwr_photos import photo_url, candidates, run, valid_image

URL = "https://www.thepwr.com/api/clubs/leicester-tigers-women/players/ali-coleman/image?seasonId=202601&size=highres"
PLAYER = {"_id": "women:ali coleman", "name": "Ali Coleman", "source_ids": ["pwr_lineups:258603"]}


class PWRPhotoTests(unittest.TestCase):
    def db(self):
        db = MagicMock()
        db.episodes.find.return_value = [{"_id": "fixture", "home": "Leicester Tigers",
                                         "away": "Gloucester Hartpury", "season": 2026}]
        db.pwr_lineups.find.return_value = [{"_id": "fixture", "home": [
            {"id": 258603, "name": "Ali Coleman"}]}]
        db.metadata_state.find_one.return_value = None
        db.players.find.return_value.sort.return_value = [PLAYER]
        return db

    def test_url_and_evidence(self):
        self.assertEqual(photo_url("Leicester Tigers Women", "Ali Coleman", 2026), URL)
        self.assertEqual(candidates(self.db())[PLAYER["_id"]], [(2026, URL, "pwr_lineups:258603")])
        self.assertIsNone(photo_url("Unknown", "Ali Coleman", 2026))
        self.assertIn("/gloucester-hartpury/", photo_url("Gloucester-Hartpury Women RFC", "A", 2025))

    def test_image_validation(self):
        with patch("schedulers.rugby.pwr_photos.urlopen") as fetch:
            response = fetch.return_value.__enter__.return_value
            response.geturl.return_value = URL
            response.headers.get_content_type.return_value = "image/jpeg"
            response.read.return_value = b"\xff\xd8\xff"
            self.assertTrue(valid_image(URL))
            response.read.return_value = b"<html>"
            self.assertFalse(valid_image(URL))

    def test_fill_only_missing(self):
        db = self.db()
        with patch("schedulers.rugby.pwr_photos.valid_image", return_value=True):
            run(db, SimpleNamespace(player=None, force=False, apply=True, limit=1, delay=10))
        query, update = db.players.update_one.call_args.args
        self.assertEqual(query["photo_url"], {"$in": [None, ""]})
        self.assertEqual(query["manual_fields"], {"$ne": "photo_url"})
        self.assertEqual(update["$set"]["photo_url"], URL)
        self.assertEqual(update["$set"]["photo_source"], "pwr")

    def test_cooldown(self):
        db = self.db()
        with patch("schedulers.rugby.pwr_photos.valid_image",
                   side_effect=HTTPError(URL, 429, "slow", {}, None)):
            self.assertEqual(run(db, SimpleNamespace(player=None, force=False, apply=True,
                                                     limit=1, delay=10)), 1)
        db.players.update_one.assert_not_called()
        db.metadata_state.update_one.assert_called_once()

    def test_dashboard_and_editor(self):
        self.assertEqual(portrait_url(URL), URL)
        for external in ("https://example.org/headshot?size=large&v=2", "http://example.org/photo.png"):
            self.assertEqual(portrait_url(external), external)
            update = player_update(PLAYER, {"name": ["Ali Coleman"], "photo_url": [external]})
            self.assertEqual(update["$set"]["photo_url"], external)
            self.assertIn("photo_url", update["$set"]["manual_fields"])
            page = render_match("fixture", {}, {"home": [dict(PLAYER, shirt_number=1, photo_url=external)]})
            self.assertIn('src="' + external.replace("&", "&amp;") + '"', page)
        for invalid in ("javascript:alert(1)", "data:image/png;base64,AAAA", "file:///tmp/photo.png",
                        "//example.org/photo.png", "https://", "https://user@example.org/a",
                        "https://example.org:bad/a", "https://example.org/a b"):
            self.assertIsNone(portrait_url(invalid))
            with self.assertRaises(ValueError):
                player_update(PLAYER, {"name": ["Ali Coleman"], "photo_url": [invalid]})
        page = render_match("fixture", {}, {"home": [dict(PLAYER, shirt_number=1, photo_url=URL)]})
        self.assertIn("seasonId=202601&amp;size=highres", page)
        update = player_update(PLAYER, {"name": ["Ali Coleman"], "photo_url": [URL]})
        self.assertEqual(update["$set"]["photo_url"], URL)
        self.assertIn("photo_url", update["$set"]["manual_fields"])


if __name__ == "__main__":
    unittest.main()
