"""Seasonal WXV empty feeds must not discard existing calendars."""
import datetime as dt
import unittest
from unittest.mock import patch
from schedulers.rugby.world_rugby import fetch_world_rugby
from schedulers.rugby.filter import merge
from icalendar import Calendar, Event

class WXVOffseasonTests(unittest.TestCase):
    def test_seasonal_empty_preserves_history(self):
        now = dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc)
        payload = {"pageInfo": {"numPages": 1}, "content": [
            {"sport": "MRU", "competition": "Men's Internationals", "matchId": 1}]}
        with patch("schedulers.rugby.world_rugby.request_page", return_value=payload):
            source = fetch_world_rugby("wxv", now)
            self.assertEqual(source.walk("VEVENT"), [])
            with self.assertRaises(ValueError):
                fetch_world_rugby("womens-intl", now)
        previous = Calendar()
        event = Event()
        event.add("uid", "world-rugby-123@mbligh.github.io")
        event.add("summary", "France Women vs England Women")
        event.add("dtstart", dt.datetime(2026, 10, 31, tzinfo=dt.timezone.utc))
        previous.add_component(event)
        result = merge(source, previous, now, dt.timezone.utc, "WXV")
        self.assertEqual(len(result.walk("VEVENT")), 1)
        self.assertEqual(str(result.walk("VEVENT")[0]["UID"]), str(event["UID"]))

    def test_entire_feed_empty_still_fails(self):
        with patch("schedulers.rugby.world_rugby.request_page", return_value={
                "pageInfo": {"numPages": 0}, "content": []}):
            with self.assertRaises(ValueError):
                fetch_world_rugby("wxv", dt.datetime(2026, 12, 8, tzinfo=dt.timezone.utc))
