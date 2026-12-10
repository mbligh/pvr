import re
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from urllib.parse import urlencode

from dashboard.player_edit import edit_path, find_player, player_update, render_editor
from dashboard.web import make_handler
from dashboard.match import render_match

PLAYER = {"_id": "women:abbie walker", "name": "Abbie Walker",
          "rugbypass_url": "https://www.rugbypass.com/players/abbie-walker/",
          "rugbypass_verified": False, "source_ids": ["pwr_lineups:188761"]}
URL = "/player/women/abbie-walker/edit"
FORM = {"name": ["Abbie Walker"], "rugbypass_url": ["https://www.rugbypass.com/players/abi-walker/"],
        "profile_name": ["Abi Walker"], "rugbypass_verified": ["1"], "club": ["Gloucester-Hartpury"]}


class EditorTests(unittest.TestCase):
    def test_slug(self):
        self.assertEqual(edit_path(PLAYER["_id"]), URL)
        self.assertNotEqual(edit_path("women:abby-dow"), edit_path("women:abby dow"))
        self.assertNotEqual(edit_path("men:abbie walker"), URL)

    def test_update(self):
        update = player_update(PLAYER, FORM)
        self.assertEqual(update["$set"]["rugbypass_reviewed_identity"]["name"], "Abi Walker")
        self.assertNotIn("_id", update["$set"])
        self.assertNotIn("source_ids", update["$set"])
        self.assertIn("rugbypass_url", update["$set"]["manual_fields"])
        self.assertIn("profile_retry_at", update["$unset"])

    def test_invalid_external_url(self):
        with self.assertRaises(ValueError):
            player_update(PLAYER, dict(FORM, rugbypass_url=["https://example.com/players/abi-walker/"]))

    def test_escape(self):
        self.assertIn("&lt;script&gt;", render_editor(dict(PLAYER, name="<script>"), "token"))

    def test_match_link(self):
        page = render_match("fixture", {}, {"home": [dict(PLAYER, shirt_number=1, edit_url=URL)]})
        self.assertIn('data-player-edit="' + URL + '"', page)
        self.assertIn(PLAYER["rugbypass_url"], page)

    def test_squad_respects_manual_lock(self):
        from schedulers.rugby.rugbypass_players import enrich
        db = MagicMock()
        db.players.find_one.return_value = dict(PLAYER, club="Manual club",
                                                manual_fields=["club"], manual_revision=2)
        enrich(db, [{"name": PLAYER["name"], "club": "Automatic club",
                     "club_source_url": "https://www.rugbypass.com/teams/example/",
                     "rugbypass_url": PLAYER["rugbypass_url"], "rugbypass_id": "123"}],
               apply=True)
        query, update = db.players.update_one.call_args.args
        self.assertEqual(query["manual_revision"], 2)
        self.assertNotIn("club", update["$set"])
        self.assertNotIn("club_source_url", update["$set"])

    def test_http(self):
        db = MagicMock()
        db.players.find_one.return_value = dict(PLAYER)
        db.players.update_one.return_value.matched_count = 1
        data = SimpleNamespace(database=db)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(data))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(method, form=None, **headers):
            conn = HTTPConnection("127.0.0.1", server.server_port)
            try:
                conn.request(method, URL, urlencode(form, doseq=True) if form else None,
                             {"Content-Type": "application/x-www-form-urlencoded", **headers})
                response = conn.getresponse()
                return response.status, response.read().decode()
            finally:
                conn.close()
        status, page = request("GET")
        self.assertEqual(status, 200)
        token = re.search(r'name="token" value="([^"]+)"', page)[1]
        self.assertEqual(request("POST", dict(FORM, action="save", token="invalid"))[0], 403)
        self.assertEqual(request("POST", dict(FORM, action="save", token=token),
                                 Origin="https://evil.example")[0], 403)
        self.assertEqual(request("POST", dict(FORM, action="save", token=token),
                                 Origin="null", **{"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(request("POST", dict(FORM, action="save", token="invalid"),
                                 Origin="null", **{"Sec-Fetch-Site": "same-origin"})[0], 403)
        self.assertEqual(request("POST", dict(FORM, action="save", token=token),
                                 Origin="null")[0], 403)
        db.players.update_one.assert_not_called()
        self.assertEqual(request("POST", dict(FORM, action="save", token=token),
                                 Origin="null", **{"Sec-Fetch-Site": "same-origin"})[0], 200)
        self.assertEqual(request("POST", dict(FORM, action="save", token=token))[0], 200)
        self.assertEqual(db.players.update_one.call_args.args[0]["_id"], PLAYER["_id"])
        self.assertEqual(request("POST", {"action": "reset", "token": token})[0], 200)
        with patch("dashboard.web.refresh_player", return_value=0) as refresh:
            self.assertEqual(request("POST", {"action": "refresh", "token": token})[0], 200)
            self.assertEqual(refresh.call_args.args[1].player, PLAYER["_id"])


if __name__ == "__main__":
    unittest.main()
