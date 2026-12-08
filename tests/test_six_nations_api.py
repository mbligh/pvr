"""Regression coverage for the official Six Nations JSON fixture feed."""
import copy
import json
import pathlib
import unittest
from schedulers.rugby.mens_six_nations import convert_api_fixtures

DATA = json.loads((pathlib.Path(__file__).parent / "fixtures" / "six_nations_api.json").read_text())


class SixNationsApiTests(unittest.TestCase):
    def test_all_four_seasons(self):
        for competition, comp_id in (("m6n", 1055), ("w6n", 1106)):
            for year in (2026, 2027):
                with self.subTest(competition=competition, year=year):
                    data = DATA[f"{comp_id}-{year}"]
                    cal = convert_api_fixtures(data, year=year, competition=competition)
                    events = cal.walk("VEVENT")
                    self.assertEqual(len(events), 15)
                    self.assertEqual(len({str(e["UID"]) for e in events}), 15)
                    self.assertTrue(all(e.decoded("DTSTART").year == year for e in events))
                    self.assertNotIn(b"score", cal.to_ical().lower())

    def test_incomplete_wrong_season_and_pagination_rejected(self):
        for change in ("missing", "wrong", "pagination"):
            data = copy.deepcopy(DATA["1055-2026"])
            if change == "missing":
                data["data"].pop()
            elif change == "wrong":
                data["data"][0]["seasonId"] = 202700
            else:
                data["pagination"]["_next"] = "next"
            with self.assertRaises(ValueError):
                convert_api_fixtures(data, year=2026, competition="m6n")
