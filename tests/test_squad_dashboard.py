import datetime as dt
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

from dashboard.match import load_match, render_match, render_player
from dashboard.squad import load_squad, render_squad, squad_links, PWR, PREM
from dashboard.web import make_handler

TZ = ZoneInfo("America/New_York")
PATH = "/squad/Rugby_Womens_PWR/saracens-women"
OFFICIAL = "https://www.thepwr.com/clubs/saracens-women/players/"
PHOTO = "https://www.thepwr.com/api/clubs/saracens-women/players/ellie/image?seasonId=202601&size=highres"
BIO = "https://www.rugbypass.com/players/ellie/"

def official_roster():
    return {
        "_id": "saracens-women", "name": "Saracens", "active": True,
        "checked_at": dt.datetime(2026, 12, 20),
        "source_url": "https://www.thepwr.com/clubs/saracens-women",
        "players": [
            {"name": "Ellie", "player_id": "women:ellie", "position": "wing",
             "profile_url": OFFICIAL + "ellie?seasonId=202601", "photo_url": PHOTO},
            {"name": "New Player", "player_id": "women:new player", "position": "wing",
             "profile_url": OFFICIAL + "new-player?seasonId=202601", "photo_url": PHOTO},
            {"name": "Ambiguous Player", "position": "hooker",
             "profile_url": OFFICIAL + "ambiguous?seasonId=202601"},
        ],
    }


def database():
    db = MagicMock()
    db.__getitem__.side_effect = lambda key: getattr(db, key)
    db.pwr_squads.find_one.return_value = official_roster()
    db.pwr_squads.find.return_value = [{"_id": "saracens-women", "name": "Saracens"},
                                       {"_id": "gloucester-hartpury", "name": "Gloucester Hartpury"},
                                       {"_id": "new-club", "name": "New Club"}]
    db.players.find.return_value = [
        {"_id": "women:ellie", "name": "Ellie", "rugbypass_url": BIO,
         "rugbypass_verified": True, "international": "England Women",
         "photo_url": "https://example.org/portrait.jpg"},
        {"_id": "women:new player", "name": "New Player",
         "rugbypass_url": "https://www.rugbypass.com/players/guessed/"},
    ]
    return db


class SquadDashboardTests(unittest.TestCase):
    def test_match_header_links_for_both_teams(self):
        db = database()
        db.episodes.find.return_value.limit.return_value = [
            {"_id": "match", "home": "Saracens", "away": "Gloucester Hartpury"}]
        db.pwr_lineups.find_one.return_value = {"home": [{"shirt_number": 1, "name": "Ellie"}]}
        identifier = "Rugby_Womens_PWR-s2026e503"
        event, lineup = load_match(db, identifier)
        page = render_match(identifier, event, lineup)
        self.assertIn(f'<th><a href="{PATH}">Saracens</a></th>', page)
        self.assertIn('<a href="/squad/Rugby_Womens_PWR/gloucester-hartpury">Gloucester Hartpury</a>', page)
        self.assertIn(f'<h1><a href="{PATH}">Saracens</a>', page)
        self.assertEqual(squad_links(db, PWR, {"home": "New Club", "away": "Unavailable"}),
                         {"home": "/squad/Rugby_Womens_PWR/new-club"})

    def test_official_full_roster_and_batched_metadata(self):
        db = database()
        squad = load_squad(db, PATH)
        db.players.find.assert_called_once()
        self.assertEqual(db.players.find.call_args.args[0],
                         {"_id": {"$in": ["women:ellie", "women:new player"]}})
        page = render_squad(*squad, timezone=TZ)
        self.assertIn("3 players", page)
        self.assertIn("Official current PWR squad", page)
        self.assertIn("<h3>Wing</h3>", page)
        self.assertIn("<h3>Hooker</h3>", page)
        self.assertIn(f'href="{BIO}"', page)
        self.assertIn('data-player-edit="/player/women/ellie/edit"', page)
        self.assertIn('src="https://example.org/portrait.jpg"', page)
        self.assertIn("/images/flags/England.png", page)
        self.assertIn(f'href="{OFFICIAL}new-player?seasonId=202601"', page)
        self.assertIn("image?seasonId=202601&amp;size=highres", page)
        self.assertIn(f'href="{OFFICIAL}ambiguous?seasonId=202601"', page)
        self.assertNotIn("players/guessed/", page)

    def test_position_order_is_standard_rugby_order(self):
        positions = ["full back", "wing", "centre", "fly half", "scrum-half",
                     "number 8", "flanker", "lock", "hooker", "prop", "no. 8",
                     None, "utility"]
        players = [{"name": f"Player {i}", "position": position}
                   for i, position in enumerate(positions)]
        page = render_squad(PWR, {"_id": "saracens-women"}, players, True, timezone=TZ)
        import re
        self.assertEqual(re.findall(r"<h3>(.*?)</h3>", page),
                         ["Prop", "Hooker", "Lock", "Flanker", "No. 8",
                          "Scrum-Half", "Fly-Half", "Centre", "Wing", "Fullback",
                          "Other players", "Utility"])

    def test_manual_photo_clear_and_untrusted_profile(self):
        db = database()
        db.players.find.return_value[0].update(photo_url=None, manual_fields=["photo_url"])
        roster = official_roster()
        roster["players"][2]["profile_url"] = "javascript:alert(1)"
        db.pwr_squads.find_one.return_value = roster
        squad = load_squad(db, PATH)
        self.assertIsNone(squad[2][0]["photo_url"])
        page = render_squad(*squad, timezone=TZ)
        self.assertNotIn("javascript:", page)
        self.assertNotIn("javascript:", render_player({"name": "Bad", "official_profile_url": "javascript:bad"}))

    def test_other_teams_use_catalogue_and_gender(self):
        db = database()
        db.teams.find.return_value = [{"_id": "newcastle"}, {"_id": "gloucester"}]
        self.assertEqual(squad_links(db, PREM, {"home": "Newcastle Red Bulls", "away": "Gloucester Rugby"}),
                         {"home": "/squad/Rugby_Mens_Prem/newcastle", "away": "/squad/Rugby_Mens_Prem/gloucester"})
        db.teams.find.return_value = [{"_id": "new-zealand-women"}]
        self.assertEqual(squad_links(db, "Rugby_Womens_Intl", {"home": "Black Ferns"}),
                         {"home": "/squad/Rugby_Womens_Intl/new-zealand-women"})
        db.teams.find_one.return_value = {"_id": "newcastle", "name": "Newcastle",
                                         "players": ["men:player", "women:wrong"]}
        db.players.find.return_value = [{"_id": "men:player", "name": "Player"}]
        page = render_squad(*load_squad(db, "/squad/Rugby_Mens_Prem/newcastle"), timezone=TZ)
        self.assertIn("may include former players or omit current players", page)
        self.assertIn("1 player", page)
        self.assertEqual(db.players.find.call_args.args[0], {"_id": {"$in": ["men:player"]}})
        self.assertIsNone(load_squad(db, "/squad/Rugby_Mens_Prem/saracens-women"))

    def test_http_squad_and_unknown(self):
        db = database()
        data = SimpleNamespace(database=db, timezone=TZ)
        with ThreadingHTTPServer(("127.0.0.1", 0), make_handler(data)) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def get(path):
                    with self.subTest(path=path):
                        con = HTTPConnection("127.0.0.1", server.server_port, timeout=4)
                        con.request("GET", path)
                        response = con.getresponse()
                        body = response.read().decode()
                        status = response.status
                        con.close()
                        return status, body
                status, page = get(PATH)
                self.assertEqual(status, 200)
                self.assertIn("Saracens", page)
                self.assertEqual(get("/squad/Formula_1/unknown")[0], 404)
                db.pwr_squads.find_one.return_value = None
                self.assertEqual(get(PATH)[0], 404)
            finally:
                server.shutdown()
                thread.join(timeout=4)


if __name__ == "__main__":
    unittest.main()
