import json
import unittest
from unittest.mock import Mock

from schedulers.rugby import pwr_squads as squads


def directory():
    return "".join(f'<h2 class="club-list--club__name"><a href="/clubs/club-{n}">Club {n}</a></h2>'
                   for n in range(9))


def roster(club="club-0", count=20):
    html = ['<div class="squad-member" title="Ignore"></div>', '<div id="players">']
    nodes = []
    for n in range(count):
        href = f'/clubs/{club}/players/player-{n}?seasonId=202601'
        photo = f'/api/clubs/{club}/players/player-{n}/image?seasonId=202601&amp;size=highres'
        html.append(f'<div class="squad-member" title="Player {n}"><a href="{href}">'
                    f'<img class="player-image" src="{photo}"><div class="player-info">'
                    '<p>wing</p></div></a></div>')
        nodes.append(["$", "div", str(1000 + n), {"className": "squad-member",
                     "children": ["$", "$L20", None, {"href": href}]}])
    data = '14:' + json.dumps(nodes) + '\n'
    return ''.join(html) + '</div><script>self.__next_f.push(' + json.dumps([1, data], separators=(",", ":")) + ')</script>'


class PWRSquadTests(unittest.TestCase):
    def test_directory_discovery(self):
        html = directory() + '<a href="/clubs/irrelevant">Navigation</a>'
        self.assertEqual(len(squads.parse_directory(html)), 9)
        with self.assertRaises(ValueError):
            squads.parse_directory('<a href="/clubs/club-0">Club</a>')

    def test_players_and_ids(self):
        players = squads.parse_squad(roster(), 'club-0')
        self.assertEqual(len(players), 20)
        self.assertEqual(players[0]['id'], 1000)
        self.assertEqual(players[0]['name'], 'Player 0')
        self.assertEqual(players[0]['position'], 'wing')
        self.assertEqual(players[0]['season_id'], 202601)
        self.assertTrue(players[0]['photo_url'].endswith('&size=highres'))

    def test_optional_embedded_ids(self):
        players = squads.parse_squad(roster().split('<script>')[0], 'club-0')
        self.assertNotIn('id', players[0])

    def test_incomplete_duplicate_wrong_club(self):
        for html in (roster(count=2), roster('club-1'),
                     roster().replace('player-1?', 'player-0?')):
            with self.subTest(html=html[:100]), self.assertRaises(ValueError):
                squads.parse_squad(html, 'club-0')

    def test_full_discovery_and_pacing(self):
        def fetch(url):
            return directory() if url == squads.DIRECTORY else roster(url.split('/')[-1])
        sleep = Mock()
        records = squads.download_squads(fetch_page=fetch, sleep=sleep)
        self.assertEqual(len(records), 9)
        self.assertEqual(sleep.call_count, 9)

    def test_reuse_id_and_preserve_conflicting_player(self):
        records = [{"players": [
            {"name": "Changed name", "id": 12},
            {"name": "New Player", "id": 20},
            {"name": "Namesake", "id": 25},
            {"name": "New Player", "id": 30},
            {"name": "New spelling", "id": 20}]}]
        existing = [{"_id": "women:old name", "source_ids": ["pwr_lineups:12"]},
                    {"_id": "women:namesake", "source_ids": ["pwr_lineups:24"]}]
        plan, conflicts = squads.catalogue_plan(records, existing)
        self.assertEqual(conflicts, 2)
        self.assertEqual(set(plan), {"women:old name", "women:new player"})
        self.assertEqual(records[0]["players"][0]["player_id"], "women:old name")
        self.assertNotIn("player_id", records[0]["players"][2])
        self.assertEqual(records[0]["players"][4]["player_id"], "women:new player")

    def test_save_preserves_player_fields(self):
        db = Mock()
        records = [{"_id": "club-0", "players": [{"name": "Player", "id": 123}]}]
        plan, _ = squads.catalogue_plan(records, [])
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
        squads.save(db, records, plan, now)
        operation = db.players.bulk_write.call_args.args[0][0]
        self.assertEqual(operation._filter, {"_id": "women:player"})
        self.assertEqual(set(operation._doc), {"$setOnInsert", "$addToSet"})
        self.assertTrue(operation._upsert)
        self.assertTrue(db.pwr_squads.update_one.call_args.kwargs["upsert"])
        self.assertEqual(db.pwr_squads.update_many.call_args.args[0], {"_id": {"$nin": ["club-0"]}})


if __name__ == "__main__":
    unittest.main()
