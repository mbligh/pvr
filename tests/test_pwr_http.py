import io
import json
import unittest
from unittest.mock import patch

from schedulers.rugby import pwr_http, pwr_lineups, crew


class PwrHttpTests(unittest.TestCase):
    def test_lineup_header(self):
        response = io.BytesIO(json.dumps({"status": 200, "data": {}}).encode())
        with patch.dict("os.environ", {"PWR_CLIENT_KEY": "test-key"}):
            with patch.object(pwr_lineups.urllib.request, "urlopen", return_value=response) as get:
                self.assertEqual(pwr_lineups.fetch(295047), {})
                self.assertEqual(get.call_args.args[0].get_header("X-pwr-key"), "test-key")

    def test_crew_header_only_pwr(self):
        for url, expected in (("https://www.thepwr.com/api/oval/fixtures", "test-key"),
                              ("https://www.world.rugby/match/1", None)):
            with patch.dict("os.environ", {"PWR_CLIENT_KEY": "test-key"}):
                with patch.object(crew, "urlopen", return_value=io.BytesIO(b"{}")) as get:
                    crew.get_bytes(url)
                    self.assertEqual(get.call_args.args[0].get_header("X-pwr-key"), expected)

    def test_reject_other_hosts(self):
        for url in ("http://www.thepwr.com/api", "https://www.thepwr.com.evil.example/api"):
            with self.assertRaises(ValueError):
                pwr_http.pwr_headers(url, "test")
