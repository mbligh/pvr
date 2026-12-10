import unittest
from unittest.mock import MagicMock
from schedulers.rugby.rugbypass_profiles import parse_profile, rebuild_teams

URL = "https://www.rugbypass.com/players/micke-gunter-1/"
CLUB = "https://www.rugbypass.com/teams/leicester-tigers-women/"
PLAYER = {"_id": "women:micke gunter", "name": "Micke Gunter",
          "rugbypass_url": URL, "club_source_url": CLUB,
          "club": "Leicester Tigers Women"}
HTML = f'''<link rel="canonical" href="{URL}">
<h1>Micke Gunter</h1>
<img alt="Sophie De Goede" data-src="https://eu-cdn.rugbypass.com/webp-images/images/players/head/7219.png.webp?maxw=36">
<div class="head-shot-mobile"><img alt="Micke Gunter" data-src="https://eu-cdn.rugbypass.com/webp-images/images/players/head/12611.png.webp?maxw=300&amp;v=1796767223"></div>
<a aria-label="Other Team" href="https://www.rugbypass.com/teams/other/">Navigation</a>
<div class="player-teams"><h2>Micke Gunter Teams</h2><div class="teams-list">
<a aria-label="South Africa Women" href="https://www.rugbypass.com/teams/south-africa-women/">
<img data-src="https://eu-cdn.rugbypass.com/webp-images/images/team-images/logos/png/1013.png.webp?maxw=72">
</a>
<a aria-label="Leicester Tigers Women" href="{CLUB}">
<img data-src="https://eu-cdn.rugbypass.com/webp-images/images/team-images/logos/png/100030396.png.webp?maxw=72">
</a></div></div>'''


class ProfileTests(unittest.TestCase):
    def test_profile(self):
        fields = parse_profile(HTML, PLAYER)
        self.assertEqual(fields["international"], "South Africa Women")
        self.assertEqual(fields["teams"], ["South Africa Women", "Leicester Tigers Women"])
        self.assertEqual(fields["photo_url"], "https://eu-cdn.rugbypass.com/webp-images/images/players/head/12611.png.webp")
        self.assertEqual(fields["team_affiliations"][1]["type"], "club")
        self.assertEqual(fields["team_affiliations"][0]["logo_url"], "https://eu-cdn.rugbypass.com/webp-images/images/team-images/logos/png/1013.png.webp")
        self.assertTrue(fields["rugbypass_verified"])

    def test_identity_mismatch(self):
        with self.assertRaises(ValueError):
            parse_profile(HTML, dict(PLAYER, name="Other Player"))
        with self.assertRaises(ValueError):
            parse_profile(HTML, dict(PLAYER, rugbypass_url=URL.replace("-1/", "/")))

    def test_reviewed_alias_is_url_bound(self):
        player = dict(PLAYER, name="Different Display Name",
                      rugbypass_reviewed_identity={"url": URL, "name": "Micke Gunter"})
        self.assertTrue(parse_profile(HTML, player)["rugbypass_verified"])
        player["rugbypass_reviewed_identity"]["url"] = URL.replace("-1/", "/")
        with self.assertRaisesRegex(ValueError, "name mismatch"):
            parse_profile(HTML, player)

    def test_multiple_national_teams_not_guessed(self):
        html = HTML.replace("</a></div></div>", '</a><a aria-label="England Women" href="https://www.rugbypass.com/teams/england-women/"></a></div></div>')
        self.assertNotIn("international", parse_profile(html, PLAYER))

    def test_reverse_index(self):
        db = MagicMock()
        db.players.find.return_value = [dict(PLAYER, **parse_profile(HTML, PLAYER))]
        self.assertEqual(rebuild_teams(db), 2)
        calls = db.teams.update_one.call_args_list
        self.assertEqual({call.args[0]["_id"] for call in calls},
                         {"south-africa-women", "leicester-tigers-women"})
        for call in calls:
            self.assertEqual(call.args[1]["$set"]["players"], [PLAYER["_id"]])
            self.assertTrue(call.kwargs["upsert"])


    def test_normalized_name(self):
        from schedulers.rugby.rugbypass_profiles import name_key
        self.assertEqual(name_key("Énoch Opoku-Gyamfi"), name_key("Enoch Opoku Gyamfi"))
        self.assertEqual(name_key("O’Connor"), name_key("O'Connor"))

    def test_verified_profile_alias(self):
        player = dict(PLAYER, name="Different Display Name",
                      rugbypass_verified=True, rugbypass_id="237707")
        fields = parse_profile(HTML, player)
        self.assertIn("photo_url", fields)
        self.assertEqual(fields["international"], "South Africa Women")
        with self.assertRaisesRegex(ValueError, "canonical URL mismatch"):
            parse_profile(HTML, dict(player, rugbypass_url=URL.replace("-1/", "/")))
        with self.assertRaisesRegex(ValueError, "name mismatch"):
            parse_profile(HTML, dict(player, rugbypass_verified=False))




class ProfileFallbackTests(unittest.TestCase):
    def test_numbered_url_recovery(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        from schedulers.rugby.rugbypass_profiles import fetch_player_fields
        original = URL.replace("-1/", "/")
        player = dict(PLAYER, rugbypass_url=original, rugbypass_verified=True)
        missing = HTTPError(original, 404, "Not Found", {}, None)
        with patch("schedulers.rugby.rugbypass_profiles.fetch_profile",
                   side_effect=[missing, HTML]) as fetch, patch("schedulers.rugby.rugbypass_profiles.time.sleep") as sleep:
            self.assertEqual(fetch_player_fields(player, 10)["rugbypass_url"], URL)
            self.assertEqual(fetch.call_count, 2)
            sleep.assert_called_once_with(10)

    def test_reject_wrong_identity(self):
        from unittest.mock import patch
        from urllib.error import HTTPError
        from schedulers.rugby.rugbypass_profiles import fetch_player_fields
        original = URL.replace("-1/", "/")
        player = dict(PLAYER, rugbypass_url=original, rugbypass_verified=True)
        missing = HTTPError(original, 404, "Not Found", {}, None)
        with patch("schedulers.rugby.rugbypass_profiles.fetch_profile",
                   side_effect=[missing, HTML.replace("Micke Gunter", "Other Player"), missing]), patch("schedulers.rugby.rugbypass_profiles.time.sleep"):
            with self.assertRaisesRegex(ValueError, "Profile name mismatch"):
                fetch_player_fields(player, 10)



    def test_punctuation_candidates(self):
        from schedulers.rugby.rugbypass_profiles import candidate_urls
        player = {"name": "Alyssa D'Inca", "rugbypass_url":
                  "https://www.rugbypass.com/players/alyssa-dinca/"}
        self.assertIn("https://www.rugbypass.com/players/alyssa-d-inca/",
                      candidate_urls(player))
        self.assertEqual(len(candidate_urls(player)), 5)

    def test_retry_classification(self):
        from urllib.error import HTTPError
        from schedulers.rugby.rugbypass_profiles import retry_days, ProfileDiscoveryError
        self.assertEqual(retry_days(HTTPError(URL, 404, "missing", {}, None)), 90)
        self.assertEqual(retry_days(ProfileDiscoveryError("identity")), 30)
        self.assertEqual(retry_days(OSError("network")), 7)


if __name__ == "__main__":
    unittest.main()
