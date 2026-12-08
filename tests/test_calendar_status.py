import unittest
from unittest.mock import MagicMock
from schedulers.calendar_status import track_fetch


class CalendarStatusTests(unittest.TestCase):
    def test_success_and_failure_use_same_run_token(self):
        db = MagicMock()
        update = db.calendar_poll_state.update_one
        self.assertEqual(track_fetch(db, "Formula_1", lambda: [1, 2], len), [1, 2])
        start, finish = update.call_args_list
        self.assertTrue(start.args[1]["$set"]["running"])
        self.assertEqual(finish.args[0]["run_id"], start.args[1]["$set"]["run_id"])
        self.assertEqual(finish.args[1]["$set"]["fixtures"], 2)
        self.assertEqual(finish.args[1]["$set"]["failures"], 0)
        self.assertFalse(finish.args[1]["$set"]["running"])
        update.reset_mock()
        def fail():
            raise ValueError("private URL")
        with self.assertRaises(ValueError):
            track_fetch(db, "Formula_1", fail, len)
        finish = update.call_args
        self.assertEqual(finish.args[1]["$inc"]["failures"], 1)
        self.assertEqual(finish.args[1]["$set"]["reason"], "calendar_fetch_failed")
        self.assertNotIn("private", str(update.call_args_list))

    def test_untracked_fetch(self):
        self.assertEqual(track_fetch(None, "Formula_1", lambda: [1], len), [1])
