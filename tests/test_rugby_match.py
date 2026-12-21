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

    def test_commentary_check_diagnostics(self):
        import datetime as dt
        event = {"crew_icdb": {"status": "source_error",
                               "checked_at": dt.datetime(2026, 12, 12, 8, 40)}}
        page = render_match("id", event, {})
        self.assertIn("ICDb sitemap could not be retrieved or parsed.", page)
        self.assertIn("2026-12-12 03:40 EST", page)
        self.assertIn("Commentary not available", page)
        self.assertIn("ICDb check not recorded.", render_match("id", {}, {}))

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

    def test_player_profile_metadata(self):
        db = MagicMock()
        event = {"_id": "canonical", "home": "Leicester", "away": "Sale"}
        db.episodes.find.return_value.limit.return_value = [event]
        db["pwr_lineups"].find_one.return_value = {
            "home": [{"shirt_number": 1, "name": "Micke Gunter", "captain": True},
                     {"shirt_number": 2, "name": "Unknown Player"}], "away": []}
        photo = "https://eu-cdn.rugbypass.com/webp-images/images/players/head/12611.png.webp"
        bio = "https://www.rugbypass.com/players/micke-gunter-1/"
        db["players"].find.return_value = [
            {"_id": "women:micke gunter", "rugbypass_url": bio,
             "photo_url": photo, "international": "South Africa Women"}]
        identifier = "Rugby_Womens_PWR-s2026e304"
        event, lineup = load_match(db, identifier)
        db["players"].find.assert_called_once_with(
            {"_id": {"$in": ["women:micke gunter", "women:unknown player"]}},
            {"name": 1, "rugbypass_url": 1, "photo_url": 1, "international": 1})
        page = render_match(identifier, event, lineup)
        self.assertIn(f'src="{photo}"', page)
        self.assertIn('width="72" height="72"', page)
        self.assertIn(f'href="{bio}"', page)
        self.assertIn('Micke Gunter</a> (c)', page)
        self.assertIn('https://eu-cdn.rugbypass.com/images/flags/South-Africa.png', page)
        self.assertIn('alt="South Africa Women" title="South Africa Women"', page)
        self.assertIn('<span class="player-photo"></span>', page)
        self.assertEqual(page.count('<span class="player-photo">'), 2)
        self.assertEqual(page.count('<img '), 2)

    def test_untrusted_player_metadata(self):
        page = render_match("id", {}, {"home": [
            {"shirt_number": 1, "name": "A", "photo_url": "javascript:alert(1)",
             "international": "<script>bad</script>"}]})
        self.assertNotIn("javascript:alert(1)", page)
        self.assertIn('<span class="player-photo"></span>', page)
        self.assertIn("&lt;script&gt;bad&lt;/script&gt;", page)

    def test_flag_filenames(self):
        from dashboard.match import international_flag
        for label, filename in (("USA Women", "United-States"), ("United States", "United-States"), ("New Zealand Women", "New-Zealand"), ("England Women", "England")):
            with self.subTest(label=label):
                self.assertIn(f"/images/flags/{filename}.png", international_flag(label))

    def test_rugby_flag_aliases(self):
        from dashboard.match import international_flag
        for country in ("England", "Scotland", "Wales", "Ireland"):
            for suffix in ("", " Rugby", " Women", " Rugby Women", " Women Rugby"):
                label = country + suffix
                with self.subTest(label=label):
                    result = international_flag(label)
                    self.assertIn(f"/images/flags/{country}.png", result)
                    self.assertIn(f'title="{label}"', result)

    def test_centered_team_sheet(self):
        page = render_match("id", {"home": "Home", "away": "Away"},
                            {"home": [{"shirt_number": 1, "name": "Home Player"}],
                             "away": [{"shirt_number": 1, "name": "Away Player"}]})
        self.assertIn('<th>Home</th><th class="team-middle">No.</th><th>Away</th>', page)
        import re
        self.assertEqual(re.findall(r'<th class="team-middle">([^<]+)</th>|<td class="team-middle">([^<]+)</td>', page),
                         [("No.", ""), ("Forwards", "")]
                         + [("", str(n)) for n in range(1, 9)]
                         + [("Backs", "")] + [("", str(n)) for n in range(9, 16)]
                         + [("Replacements", "")] + [("", str(n)) for n in range(16, 24)])
        self.assertNotIn("Starting XV", page)
        self.assertIn('</div></td><td class="team-middle">1</td><td><div', page)
