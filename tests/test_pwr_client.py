import io
import json
import unittest
from unittest.mock import patch
from schedulers.rugby.pwr import fetch_pwr, PUBLIC_CLIENT_KEY


class PWRClientTests(unittest.TestCase):
    def test_public_client_header(self):
        payload = {"data": [{"id": 123, "dateTime": "2026-12-13T13:00:00Z",
                              "homeTeam": {"name": "Leicester Tigers"},
                              "awayTeam": {"name": "Trailfinders Women"}}]}
        with patch.dict("os.environ", {"PWR_CLIENT_KEY": ""}), patch(
                "schedulers.rugby.pwr.urllib.request.urlopen",
                return_value=io.BytesIO(json.dumps(payload).encode())) as request:
            result = fetch_pwr("https://www.thepwr.com/api/oval/fixtures?compId=1095")
        self.assertEqual(request.call_args.args[0].get_header("X-pwr-key"), PUBLIC_CLIENT_KEY)
        self.assertEqual(len(result.walk("VEVENT")), 1)

    def test_wrong_host_rejected(self):
        with self.assertRaises(ValueError):
            fetch_pwr("https://example.org/api/oval/fixtures")
