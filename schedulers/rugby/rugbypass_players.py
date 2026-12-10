"""Enrich known club and international players from RugbyPass squad pages."""
import argparse
import base64
import json
import os
import re
import time
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

from .players import player_key

ROOT = "https://www.rugbypass.com"
PWR_TEAMS = (
    "bristol-bears-women", "exeter-chiefs-women", "gloucester-hartpury-women-rfc",
    "harlequins-women", "leicester-tigers-women", "loughborough-lightning",
    "sale-sharks-women", "saracens-women", "ealing-trailfinders-women",
)
PREM_TEAMS = (
    "bath", "bristol", "exeter-chiefs", "gloucester", "harlequins",
    "leicester", "newcastle", "northampton", "sale", "saracens",
)
NATIONS_TEAMS = ("argentina", "australia", "england", "fiji", "france", "ireland",
                 "italy", "japan", "new-zealand", "scotland", "south-africa", "wales")
WXV_TEAMS = ("australia-women", "canada-women", "england-women", "france-women",
             "ireland-women", "italy-women", "japan-women", "new-zealand-women",
             "scotland-women", "south-africa-women", "spain-women", "usa-women",
             "wales-women")
INTERNATIONAL_SERIES = {"Rugby_Mens_Nations", "Rugby_Womens_WXV"}
COMPETITIONS = {"pwr": (PWR_TEAMS, "Rugby_Womens_PWR"),
                "prem": (PREM_TEAMS, "Rugby_Mens_Prem"),
                "nations": (NATIONS_TEAMS, "Rugby_Mens_Nations"),
                "wxv": (WXV_TEAMS, "Rugby_Womens_WXV")}
TEAM = re.compile(r"https://www\.rugbypass\.com/teams/[a-z0-9-]+/")
BIO = re.compile(r"https://www\.rugbypass\.com/players/[a-z0-9-]+/")


class SquadParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.roster = None
        self.card = None
        self.card_id = None
        self.heading = False
        self.club = []
        self.players = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "h1":
            self.heading = True
        if tag == "div":
            self.depth += 1
            if "team-players-list" in classes:
                self.roster = self.depth
            if self.roster is not None and "player-item" in classes:
                self.card = self.depth
                self.card_id = a.get("data-id")
        if tag == "a" and self.card is not None and "link-box" in classes:
            name = (a.get("aria-label") or "").strip()
            url = urljoin(ROOT, a.get("href") or "")
            if name and BIO.fullmatch(url):
                self.players.append((name, url, self.card_id))

    def handle_endtag(self, tag):
        if tag == "h1":
            self.heading = False
        if tag == "div":
            if self.card == self.depth:
                self.card = None
                self.card_id = None
            if self.roster == self.depth:
                self.roster = None
            self.depth -= 1

    def handle_data(self, data):
        if self.heading:
            self.club.append(data)


def parse_squad(html, url):
    if not TEAM.fullmatch(url):
        raise ValueError("Unexpected team URL")
    parser = SquadParser()
    parser.feed(html)
    club = " ".join("".join(parser.club).split())
    if not club or not parser.players:
        raise ValueError("Missing club heading or squad")
    return [{"name": name, "rugbypass_url": bio, "rugbypass_id": pid,
             "club": club, "club_source_url": url}
            for name, bio, pid in parser.players]


def fetch(url):
    if not TEAM.fullmatch(url):
        raise ValueError("Unexpected team URL")
    with urlopen(Request(url, headers={"User-Agent": "pvr-player-metadata/1.0",
                                       "Accept": "text/html"}), timeout=30) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected team redirect")
        data = response.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError("Oversized team response")
        return data.decode("utf-8")


def har_pages(path, teams=PWR_TEAMS):
    allowed = {ROOT + "/teams/" + slug + "/" for slug in teams}
    for entry in json.loads(Path(path).read_text())["log"]["entries"]:
        url = entry["request"]["url"]
        response = entry["response"]
        content = response["content"]
        if url not in allowed or response["status"] != 200 or not content.get("text"):
            continue
        body = content["text"]
        if content.get("encoding") == "base64":
            body = base64.b64decode(body).decode("utf-8")
        yield url, body


def enrich(db, rows, *, apply=False, series="Rugby_Womens_PWR"):
    grouped = defaultdict(list)
    for row in rows:
        key = player_key(series, row)
        if key:
            grouped[key].append(row)
    matched = conflicts = changed = 0
    for key, candidates in sorted(grouped.items()):
        signatures = {(r["rugbypass_url"], r["club"], r["rugbypass_id"]) for r in candidates}
        if len(signatures) != 1:
            conflicts += 1
            continue
        row = candidates[0]
        old = db.players.find_one({"_id": key})
        if old is None:
            continue
        # A previously confirmed different profile may be a namesake.
        if old.get("rugbypass_verified") and old.get("rugbypass_url") != row["rugbypass_url"]:
            conflicts += 1
            continue
        if old.get("rugbypass_id") and old["rugbypass_id"] != row["rugbypass_id"]:
            conflicts += 1
            continue
        matched += 1
        fields = {k: v for k, v in row.items() if k != "name" and v}
        if series in INTERNATIONAL_SERIES:
            fields["international"] = fields.pop("club")
            fields["international_source_url"] = fields.pop("club_source_url")
        fields["rugbypass_verified"] = True
        locked = set(old.get("manual_fields") or [])
        if "rugbypass_url" in locked and old.get("rugbypass_url") != row["rugbypass_url"]:
            conflicts += 1
            continue
        if "club" in locked:
            locked.add("club_source_url")
        if "international" in locked:
            locked.add("international_source_url")
        fields = {k: v for k, v in fields.items() if k not in locked}
        if all(old.get(k) == v for k, v in fields.items()):
            continue
        changed += 1
        if apply:
            db.players.update_one({"_id": key, "manual_revision": old.get("manual_revision")}, {"$set": fields})
    return {"matched": matched, "conflicts": conflicts, "changed": changed}


def main():
    from orchestration.polling import database_connection
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--har", help="Read saved team HTML from a HAR instead of fetching")
    parser.add_argument("--database", default=os.getenv("MONGODB_DATABASE", "pvr"))
    parser.add_argument("--competition", choices=("all", *COMPETITIONS), default="all")
    args = parser.parse_args()
    selected = tuple(COMPETITIONS) if args.competition == "all" else (args.competition,)
    results = {}
    all_rows = {}
    for competition in selected:
        teams, series = COMPETITIONS[competition]
        rows = []
        if args.har:
            for url, page in har_pages(args.har, teams):
                rows.extend(parse_squad(page, url))
        else:
            for slug in teams:
                if all_rows or rows:
                    time.sleep(3)
                url = ROOT + "/teams/" + slug + "/"
                try:
                    rows.extend(parse_squad(fetch(url), url))
                except (OSError, ValueError) as exc:
                    print(f"{url}: {exc}")
                    return 1
        if not rows and not args.har:
            parser.error(f"No squad data found for {competition}")
        if rows:
            all_rows[competition] = rows
    if not all_rows:
        parser.error("No squad data found")
    with database_connection(args.database) as client:
        for competition, rows in all_rows.items():
            result = enrich(client[args.database], rows, apply=args.apply,
                            series=COMPETITIONS[competition][1])
            results[competition] = dict(result, roster_entries=len(rows))
        if args.apply:
            from .rugbypass_profiles import rebuild_teams
            rebuild_teams(client[args.database])
    print(json.dumps(dict(results=results, preview=not args.apply)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
