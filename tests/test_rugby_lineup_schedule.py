"""Kickoff-aligned refreshes, including legacy complete documents."""
import datetime as dt
import unittest
from unittest.mock import MagicMock, patch

from schedulers.rugby import lineup_cli, lineup_schedule as policy
from schedulers.rugby import prem_lineups, pwr_lineups, world_rugby_lineups

START = dt.datetime(2026, 12, 12, 14, 30, tzinfo=dt.timezone.utc)
HOUR = dt.timedelta(hours=1)
DAY = dt.timedelta(days=1)
EPS = [
    (prem_lineups, "prem_lineups", {"series_id": prem_lineups.SERIES,
         "_id": "prem-episode", "external_ids": {"prem": "123"}}),
    (pwr_lineups, "pwr_lineups", {"series_id": pwr_lineups.SERIES,
         "_id": "Rugby_Womens_PWR:pwr-123@mbligh.github.io"}),
    (world_rugby_lineups, "world_rugby_lineups", {"series_id": "Rugby_Mens_Intl",
         "_id": "Rugby_Mens_Intl:world-rugby-11111111-1111-4111-8111-111111111111@mbligh.github.io"}),
]


class ScheduleTests(unittest.TestCase):
    def test_milestones_all_providers(self):
        cases = [
            (-5 * HOUR, -3 * HOUR, False),
            (-5 * HOUR, -2 * HOUR, True),
            (-HOUR, -dt.timedelta(seconds=1), False),
            (-HOUR, dt.timedelta(), True),
            (dt.timedelta(minutes=5), 23 * HOUR, False),
            (dt.timedelta(minutes=5), DAY, True),
            (DAY + HOUR, 7 * DAY - HOUR, False),
            (DAY + HOUR, 7 * DAY, True),
            (7 * DAY, 30 * DAY, False),
            (-HOUR, 30 * DAY, True),  # catch up if a final refresh was missed
        ]
        for adapter, collection, ep in EPS:
            db = MagicMock()
            ep = dict(ep, scheduled=START.replace(tzinfo=None), season=2026)
            db.episodes.find.return_value = [ep]
            for last, elapsed, expected in cases:
                with self.subTest(provider=collection, last=last, elapsed=elapsed):
                    getattr(db, collection).find.return_value = [{
                        "_id": ep["_id"], "status": "complete",
                        "checked_at": (START + last).replace(tzinfo=None),
                    }]
                    self.assertEqual(bool(adapter.candidates(db, now=START + elapsed)),
                                     expected)
                    self.assertEqual(getattr(db, collection).find.call_args.args[1]["checked_at"], 1)

    def test_incomplete_aligned_to_kickoff(self):
        ep = {"scheduled": START}
        checked = START - HOUR
        self.assertEqual(policy.next_incomplete_check(ep, checked), START)
        previous = {"status": "partial", "checked_at": checked,
                    "next_check_at": START + 2 * HOUR}
        self.assertFalse(policy.is_due(ep, previous, checked))
        self.assertTrue(policy.is_due(ep, previous, START))

    def test_failed_complete_refresh_retries_without_advancing_check(self):
        ep = {"scheduled": START}
        previous = {"status": "complete", "checked_at": START - HOUR,
                    "next_check_at": START + 3 * HOUR}
        self.assertFalse(policy.is_due(ep, previous, START + HOUR))
        self.assertTrue(policy.is_due(ep, previous, START + 3 * HOUR))

    def test_complete_smaller_valid_sheet_can_replace_announcement(self):
        for adapter, collection, ep in EPS:
            with self.subTest(provider=collection):
                db = MagicMock()
                coll = getattr(db, collection)
                coll.find_one.return_value = {"status": "complete",
                                              "home": [{}] * 23, "away": [{}] * 23}
                record = {"_id": ep["_id"], "status": "complete", "checked_at": START,
                          "home": [{"id": 123}] * 22, "away": [{}] * 23}
                self.assertTrue(adapter.upsert(db, record))
                update = coll.update_one.call_args.args[1]
                self.assertEqual(update["$set"]["home"], [{"id": 123}] * 22)
                self.assertIn("next_check_at", update["$unset"])

    def test_kickoff_only_filters_and_queries(self):
        ep = dict(EPS[1][2], scheduled=START)
        upcoming = dict(ep, _id="Rugby_Womens_PWR:pwr-456@mbligh.github.io",
                        scheduled=START + HOUR)
        historical = dict(ep, _id="Rugby_Womens_PWR:pwr-789@mbligh.github.io",
                          scheduled=START - DAY)
        with patch.object(pwr_lineups, "candidates", return_value=[upcoming, historical, ep]) as mocked:
            chosen = lineup_cli.select_candidates(MagicMock(), provider="pwr",
                now=START, kickoff_only=True)
            self.assertEqual([r["episode"] for r in chosen], [ep])
            self.assertTrue(mocked.call_args.kwargs["kickoff_only"])
        db = MagicMock()
        db.episodes.find.return_value = []
        pwr_lineups.candidates(db, now=START, kickoff_only=True)
        self.assertEqual(db.episodes.find.call_args.args[0]["scheduled"],
                         {"$gt": START - 3 * HOUR, "$lte": START})

    def test_normal_run_prioritizes_kickoff_over_future(self):
        ep = dict(EPS[1][2], scheduled=START)
        future = dict(ep, _id="Rugby_Womens_PWR:pwr-456@mbligh.github.io",
                      scheduled=START + DAY)
        with patch.object(pwr_lineups, "candidates", return_value=[future, ep]):
            chosen = lineup_cli.select_candidates(MagicMock(), provider="pwr",
                                                  now=START, limit=1)
            self.assertEqual(chosen[0]["episode"], ep)

    def test_date_only_does_not_trigger_exact_kickoff_job(self):
        ep = {"scheduled_date": "2026-12-12"}
        self.assertFalse(policy.near_kickoff(ep, START))
        self.assertTrue(policy.is_due(ep, {"status": "complete",
                         "checked_at": START - DAY}, START))
