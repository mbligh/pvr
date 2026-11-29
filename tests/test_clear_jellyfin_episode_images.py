"""Offline safety checks for the Jellyfin artwork cleanup CLI."""
import importlib.machinery
import io
import pathlib
import unittest
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError

ROOT = pathlib.Path(__file__).resolve().parents[1]
cli = importlib.machinery.SourceFileLoader(
    "clear_jellyfin_episode_images", str(ROOT / "clear_jellyfin_episode_images")
).load_module()
LIBRARY = "a" * 32
OTHER = "b" * 32
E1 = "c" * 32
E2 = "d" * 32


class AuthenticationTests(unittest.TestCase):
    def test_current_authorization_header(self):
        api = cli.Jellyfin("http://127.0.0.1:8096", "test-token")
        api.opener = Mock()
        response = MagicMock()
        response.__enter__.return_value.read.return_value = b"[]"
        api.opener.open.return_value = response
        self.assertEqual(api.request("/Library/VirtualFolders"), [])
        req = api.opener.open.call_args.args[0]
        self.assertEqual(req.get_header("Authorization"), 'MediaBrowser Token="test-token"')
        self.assertIsNone(req.get_header("X-emby-token"))

    def test_http_error_identifies_endpoint_without_token(self):
        api = cli.Jellyfin("http://127.0.0.1:8096", "secret-token")
        api.opener = Mock()
        api.opener.open.side_effect = HTTPError(
            "http://127.0.0.1:8096/Library/VirtualFolders", 401, "Unauthorized", {}, None)
        with self.assertRaisesRegex(ValueError, "GET /Library/VirtualFolders: HTTP 401"):
            api.request("/Library/VirtualFolders")


class CleanupTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.folders = [{"Name": "Sports", "ItemId": LIBRARY},
                        {"Name": "YouTube", "ItemId": OTHER}]
        self.items = [{"Id": E1, "Type": "Episode", "Name": "Match 1"},
                      {"Id": E2, "Type": "Episode", "Name": "Match 2"}]
        self.calls = []
        self.api.request.side_effect = self.request

    def request(self, path, *, method="GET", params=None):
        self.calls.append((method, path, params))
        if method == "DELETE":
            return None
        if path == "/Library/VirtualFolders":
            return self.folders
        if path == "/Items":
            self.assertEqual(params["ParentId"], LIBRARY)
            self.assertEqual(params["IncludeItemTypes"], "Episode")
            self.assertEqual(params["Recursive"], "true")
            start = params["StartIndex"]
            # Deliberately paginate even though the requested limit is larger.
            return {"Items": self.items[start:start + 1], "TotalRecordCount": len(self.items)}
        if path == f"/Items/{E1}/Images":
            return [{"ImageType": "Primary"}, {"ImageType": "Thumb"},
                    {"ImageType": "Backdrop"}]
        if path == f"/Items/{E2}/Images":
            return []
        self.fail(f"Unexpected request: {path}")

    def deletes(self):
        return [path for method, path, _ in self.calls if method == "DELETE"]

    def test_preview_paginates_and_never_deletes(self):
        out = io.StringIO()
        cli.run(self.api, "Sports", stream=out)
        self.assertIn("2 episodes, 2 images", out.getvalue())
        self.assertEqual(self.deletes(), [])

    def test_apply_removes_only_episode_primary_and_thumb(self):
        cli.run(self.api, "Sports", apply=True, stream=io.StringIO())
        self.assertEqual(self.deletes(), [f"/Items/{E1}/Images/Primary",
                                         f"/Items/{E1}/Images/Thumb"])
        self.assertEqual(self.calls[-3][1], f"/Items/{E2}/Images")

    def test_unknown_or_ambiguous_library_fails_closed(self):
        for name in ("sport", "Missing"):
            with self.assertRaises(ValueError):
                cli.run(self.api, name, apply=True, stream=io.StringIO())
        self.folders.append({"Name": "Sports", "ItemId": OTHER})
        with self.assertRaises(ValueError):
            cli.run(self.api, "Sports", apply=True, stream=io.StringIO())
        self.assertEqual(self.deletes(), [])

    def test_unexpected_item_type_fails_before_any_deletion(self):
        self.items[1]["Type"] = "Season"
        with self.assertRaises(ValueError):
            cli.run(self.api, "Sports", apply=True, stream=io.StringIO())
        self.assertEqual(self.deletes(), [])

    def test_duplicate_item_fails_before_any_deletion(self):
        self.items[1]["Id"] = E1
        with self.assertRaises(ValueError):
            cli.run(self.api, "Sports", apply=True, stream=io.StringIO())
        self.assertEqual(self.deletes(), [])


if __name__ == "__main__":
    unittest.main()
