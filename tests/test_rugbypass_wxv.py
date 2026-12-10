import unittest
from unittest.mock import MagicMock
from schedulers.rugby.rugbypass_players import COMPETITIONS, WXV_TEAMS, enrich


class WXVEnrichmentTests(unittest.TestCase):
    def test_wxv_config(self):
        self.assertEqual(len(WXV_TEAMS), 13)
        self.assertEqual(COMPETITIONS["wxv"], (WXV_TEAMS, "Rugby_Womens_WXV"))

    def test_wxv_preserves_club(self):
        db = MagicMock()
        db.players.find_one.return_value = {
            "_id": "women:test player", "club": "Test Club",
            "club_source_url": "https://www.rugbypass.com/teams/test-club/",
        }
        row = {"name": "Test Player", "rugbypass_id": "123",
               "rugbypass_url": "https://www.rugbypass.com/players/test-player/",
               "club": "Canada Women",
               "club_source_url": "https://www.rugbypass.com/teams/canada-women/"}
        result = enrich(db, [row], apply=True, series=COMPETITIONS["wxv"][1])
        self.assertEqual(result, {"matched": 1, "conflicts": 0, "changed": 1})
        db.players.find_one.assert_called_once_with({"_id": "women:test player"})
        key, update = db.players.update_one.call_args.args
        self.assertEqual(key, {"_id": "women:test player", "manual_revision": None})
        self.assertEqual(update["$set"]["international"], "Canada Women")
        self.assertEqual(update["$set"]["international_source_url"], row["club_source_url"])
        self.assertTrue(update["$set"]["rugbypass_verified"])
        self.assertNotIn("club", update["$set"])
        self.assertNotIn("club_source_url", update["$set"])

    def test_preview_does_not_write(self):
        db = MagicMock()
        db.players.find_one.return_value = {"_id": "women:test player"}
        row = {"name": "Test Player", "rugbypass_id": "123",
               "rugbypass_url": "https://www.rugbypass.com/players/test-player/",
               "club": "Canada Women",
               "club_source_url": "https://www.rugbypass.com/teams/canada-women/"}
        enrich(db, [row], series="Rugby_Womens_WXV")
        db.players.update_one.assert_not_called()

