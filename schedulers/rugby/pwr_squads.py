"""Import official PWR club squads independently of match-day team sheets."""
import argparse
import datetime as dt
import json
import os
import re
import time
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, parse_qs
from urllib.request import Request, urlopen

from . import lineup_traffic
from .players import bio_url, player_key
from .pwr_lineups import SERIES

ROOT = "https://www.thepwr.com"
DIRECTORY = ROOT + "/clubs"
STATE = "rugby_pwr_squads"
UTC = dt.timezone.utc
CLUB_PATH = re.compile(r"/clubs/([a-z0-9-]+)")
PLAYER_PATH = re.compile(r"/clubs/([a-z0-9-]+)/players/([a-z0-9-]+)")
MIN_CLUBS = 8
MIN_PLAYERS = 15
MAX_BYTES = 8_000_000


def clean(value):
    return " ".join(value.split())


def official_url(value):
    url = urljoin(ROOT, value or "")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "www.thepwr.com" or parsed.fragment:
        raise ValueError("Unexpected PWR URL")
    return url


class DirectoryParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.heading = False
        self.link = None
        self.name = []
        self.clubs = {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "h2" and "club-list--club__name" in (a.get("class") or "").split():
            self.heading = True
        if self.heading and tag == "a":
            self.link = official_url(a.get("href"))
            self.name = []

    def handle_data(self, value):
        if self.link:
            self.name.append(value)

    def handle_endtag(self, tag):
        if tag == "a" and self.link:
            match = CLUB_PATH.fullmatch(urlsplit(self.link).path)
            name = clean("".join(self.name))
            if not match or not name or urlsplit(self.link).query:
                raise ValueError("Invalid club directory entry")
            self.clubs[match.group(1)] = name
            self.link = None
        if tag == "h2":
            self.heading = False


def parse_directory(html):
    parser = DirectoryParser()
    parser.feed(html)
    if not MIN_CLUBS <= len(parser.clubs) <= 30:
        raise ValueError(f"Unexpected number of clubs: {len(parser.clubs)}")
    return parser.clubs


class SquadParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.roster = None
        self.card = None
        self.row = None
        self.position = None
        self.players = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "div":
            self.depth += 1
            if a.get("id") == "players":
                self.roster = self.depth
            if self.roster is not None and "squad-member" in classes:
                self.card = self.depth
                self.row = {"name": clean(a.get("title") or "")}
        if self.card is None:
            return
        if tag == "a":
            self.row["profile_url"] = official_url(a.get("href"))
        elif tag == "img" and "player-image" in classes:
            self.row["photo_url"] = official_url(a.get("src"))
        elif tag == "p":
            self.position = []

    def handle_data(self, value):
        if self.position is not None:
            self.position.append(value)

    def handle_endtag(self, tag):
        if tag == "p" and self.position is not None:
            self.row["position"] = clean("".join(self.position))
            self.position = None
        if tag == "div":
            if self.card == self.depth:
                self.players.append(self.row)
                self.card = self.row = self.position = None
            if self.roster == self.depth:
                self.roster = None
            self.depth -= 1


def provider_ids(html):
    """Optional numeric Oval IDs from the site's server-rendered React data.

    The HTML cards remain the source of roster membership. Only join IDs by
    exact profile URL; a change to the embedded data format need not break it.
    """
    chunks = re.findall(r'self\.__next_f\.push\((\[1,"(?:[^"\\]|\\.)*"\])\)', html)
    payload = "".join(json.loads(chunk)[1] for chunk in chunks)
    found = {}

    def walk(node):
        if isinstance(node, list):
            if (len(node) == 4 and node[:2] == ["$", "div"]
                    and isinstance(node[2], str) and node[2].isdecimal()
                    and isinstance(node[3], dict)
                    and node[3].get("className") == "squad-member"):
                child = node[3].get("children")
                if (isinstance(child, list) and len(child) == 4
                        and isinstance(child[3], dict)):
                    href = child[3].get("href")
                    if isinstance(href, str):
                        url = urljoin(ROOT, href)
                        pid = int(node[2])
                        if url in found and found[url] != pid:
                            raise ValueError("Conflicting numeric PWR IDs")
                        found[url] = pid
            for child in node:
                walk(child)
        elif isinstance(node, dict):
            for child in node.values():
                walk(child)

    for line in payload.splitlines():
        _, _, value = line.partition(":")
        if value.startswith(("[", "{")):
            try:
                node = json.loads(value)
            except json.JSONDecodeError:
                continue
            walk(node)
    return found


def parse_squad(html, slug):
    parser = SquadParser()
    parser.feed(html)
    ids = provider_ids(html)
    seen, seasons = set(), set()
    for row in parser.players:
        url = urlsplit(row.get("profile_url", ""))
        match = PLAYER_PATH.fullmatch(url.path)
        season = parse_qs(url.query).get("seasonId", [])
        if (not match or match.group(1) != slug or not row["name"]
                or len(season) != 1 or not re.fullmatch(r"20\d{2}01", season[0])
                or row["profile_url"] in seen):
            raise ValueError(f"Invalid or duplicate player card for {slug}")
        seen.add(row["profile_url"])
        seasons.add(season[0])
        row["season_id"] = int(season[0])
        if row["profile_url"] in ids:
            row["id"] = ids[row["profile_url"]]
        photo = row.get("photo_url")
        if photo:
            image = urlsplit(photo)
            if image.path != "/api" + url.path + "/image" or parse_qs(image.query).get("seasonId") != season:
                # The source sometimes uses a placeholder instead of a photo.
                row.pop("photo_url")
    if len(seen) < MIN_PLAYERS or len(seasons) != 1 or parser.card is not None:
        raise ValueError(f"Incomplete squad for {slug}: {len(seen)} player cards")
    return parser.players


def fetch(url):
    request = Request(official_url(url), headers={
        "User-Agent": "pvr-squads/1.0", "Accept": "text/html"})
    with urlopen(request, timeout=30) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected PWR redirect")
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("Oversized PWR response")
    return data.decode("utf-8")


def download_squads(*, delay=3, fetch_page=fetch, sleep=time.sleep):
    clubs = parse_directory(fetch_page(DIRECTORY))
    squads = []
    for slug, name in sorted(clubs.items()):
        sleep(delay)
        url = DIRECTORY + "/" + slug
        players = parse_squad(fetch_page(url), slug)
        squads.append({"_id": slug, "name": name, "series_id": SERIES,
                       "source": "thepwr.com", "source_url": url, "players": players})
    return squads


def catalogue_plan(squads, existing):
    """Resolve provider IDs before name keys, never merge contradictory IDs."""
    by_key = {p["_id"]: dict(p) for p in existing}
    by_id = {}
    for p in existing:
        for sid in p.get("source_ids") or []:
            if sid.startswith("pwr_lineups:"):
                by_id.setdefault(sid, set()).add(p["_id"])
    updates = {}
    conflicts = 0
    for squad in squads:
        for row in squad["players"]:
            row.pop("player_id", None)
            key = player_key(SERIES, row)
            sid = "pwr_lineups:" + str(row["id"]) if "id" in row else None
            known = by_id.get(sid, set())
            if len(known) == 1:
                key = next(iter(known))
            old = by_key.get(key, {})
            old_ids = {x for x in old.get("source_ids") or [] if x.startswith("pwr_lineups:")}
            if (not key or len(known) > 1 or (sid and old_ids and sid not in old_ids)
                    or (key in updates and sid and updates[key]["source_id"] not in (None, sid))):
                conflicts += 1
                continue
            row["player_id"] = key
            if sid:
                by_id.setdefault(sid, set()).add(key)
                by_key.setdefault(key, {})["source_ids"] = sorted(old_ids | {sid})
            updates[key] = {"source_id": sid or updates.get(key, {}).get("source_id"),
                            "insert": {"name": row["name"], "rugbypass_url": bio_url(row["name"]),
                                       "rugbypass_verified": False}}
    return updates, conflicts


def save(db, squads, updates, now):
    from pymongo import UpdateOne
    operations = []
    for key, row in updates.items():
        update = {"$setOnInsert": row["insert"]}
        if row["source_id"]:
            update["$addToSet"] = {"source_ids": row["source_id"]}
        operations.append(UpdateOne({"_id": key}, update, upsert=True))
    if operations:
        db.players.bulk_write(operations, ordered=False)
    for squad in squads:
        db.pwr_squads.update_one({"_id": squad["_id"]},
            {"$set": {k: v for k, v in squad.items() if k != "_id"} |
                     {"active": True, "checked_at": now},
             "$setOnInsert": {"created_at": now}}, upsert=True)
    db.pwr_squads.update_many({"_id": {"$nin": [s["_id"] for s in squads]}},
                              {"$set": {"active": False}})
    db.metadata_state.update_one({"_id": STATE}, {"$set": {"last_success_at": now}}, upsert=True)


def run(db, args):
    now = dt.datetime.now(UTC)
    state = db.metadata_state.find_one({"_id": STATE}) or {}
    until = lineup_traffic.cooldown(db, "pwr", now)
    if until:
        print("PWR provider cooldown until " + until.isoformat())
        return 0
    previous = lineup_traffic.utc(state.get("last_success_at"))
    if previous and not args.force and now - previous < dt.timedelta(days=7):
        print("PWR squads current; last successful refresh " + previous.isoformat())
        return 0
    try:
        squads = download_squads(delay=args.delay)
    except (OSError, ValueError) as exc:
        http = lineup_traffic.http_error(exc)
        if args.apply and http is not None and http.code in lineup_traffic.THROTTLE_SECONDS:
            seconds = max(lineup_traffic.THROTTLE_SECONDS[http.code],
                          lineup_traffic.retry_after_seconds(
                              http.headers.get("Retry-After") if http.headers else None, now))
            lineup_traffic.save_cooldown(db, "pwr", http.code, now,
                                        now + dt.timedelta(seconds=min(seconds, 365 * 86400)))
        print(f"PWR squad refresh failed: {exc}")
        return 1
    existing = list(db.players.find({"_id": {"$regex": "^women:"}}, {"source_ids": 1}))
    updates, conflicts = catalogue_plan(squads, existing)
    if args.apply:
        save(db, squads, updates, now)
    print(json.dumps({"clubs": {s["name"]: len(s["players"]) for s in squads},
                      "players": len(updates), "identity_conflicts": conflicts,
                      "preview": not args.apply}, ensure_ascii=False))
    return 0


def main():
    from orchestration.polling import database_connection
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true", help="Ignore seven-day freshness, not provider cooldown")
    parser.add_argument("--delay", type=float, default=3, help="Seconds between requests (minimum 3)")
    parser.add_argument("--database", default=os.getenv("MONGODB_DATABASE", "pvr"))
    args = parser.parse_args()
    if not 3 <= args.delay <= 600:
        parser.error("--delay must be 3–600 seconds")
    with database_connection(args.database) as client:
        return run(client[args.database], args)
