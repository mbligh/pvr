import unittest
from unittest.mock import MagicMock, patch
from xml.etree import ElementTree as ET

from dashboard.match import load_match, render_match
from schedulers.rugby.match_link import append_match_link


class MatchTests(unittest.TestCase):
    def test_exact_lookup(self):
        db = MagicMock()
        event = {"_id": "canonical", "home": "A", "away": "B"}
        db.episodes.find.return_value.limit.return_value = [event]
        db["pwr_lineups"].find_one.return_value = {"home": []}
        self.assertEqual(load_match(db, "Rugby_Womens_PWR-s2026e301"), (event, {"home": []}))
        self.assertEqual(db.episodes.find.call_args.args[0],
                         {"series_id": "Rugby_Womens_PWR", "season": 2026, "episode": 301})
        db["pwr_lineups"].find_one.assert_called_once()
        self.assertIsNone(load_match(db, "Formula_1-s2026e301"))
        db.episodes.find.return_value.limit.return_value = [event, event]
        self.assertIsNone(load_match(db, "Rugby_Womens_PWR-s2026e301"))

    def test_missing_and_spoiler_free(self):
        page = render_match("Rugby_Womens_PWR-s2026e301",
                            {"home": "<script>", "away": "B", "score": "SECRET"},
                            {"home": [{"shirt_number": 1, "name": "A&B"}], "url": "javascript:bad"})
        self.assertIn("A&amp;B", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertNotIn("SECRET", page)
        self.assertNotIn("javascript:", page)
        self.assertIn("Officials not available", page)
        self.assertIn("Commentary not available", page)
        self.assertIn("Team lineups not available", render_match("id", {}, {}))

    def test_link_xml_and_idempotence(self):
        with patch.dict("os.environ", {"PVR_MATCH_BASE_URL": "http://slagg:8787"}):
            identifier = "Rugby_Womens_PWR-s2026e301"
            plot = append_match_link("Original", identifier)
            self.assertEqual(plot, append_match_link(plot, identifier))
            node = ET.Element("plot")
            node.text = plot
            self.assertEqual(ET.fromstring(ET.tostring(node)).text, plot)
            self.assertIn("http://slagg:8787/match/" + identifier, plot)

    def test_match_kickoff_and_date_only(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        zone = ZoneInfo("America/New_York")
        page = render_match("id", {"scheduled": dt.datetime(2026, 12, 4, 19, 45), "venue": "Ground"}, {}, timezone=zone)
        self.assertIn("id · Fri 04 Dec 2026 · 02:45 PM EST · Ground", page)
        page = render_match("id", {"scheduled_date": "2026-12-04"}, {}, timezone=zone)
        self.assertIn("id · Fri 04 Dec 2026</p>", page)
        self.assertNotIn("12:00 AM", page)
        self.assertIn("id · Ground</p>", render_match("id", {"venue": "Ground"}, {}))
