"""Fill missing player portraits from official PWR lineup evidence."""
import argparse
from collections import defaultdict
import datetime as dt
import json
import os
import re
import time
import unicodedata
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .players import player_key

ROOT = "https://www.thepwr.com"
STATE = "rugby_pwr_photos"
UTC = dt.timezone.utc
CLUBS = {"leicester-tigers": "leicester-tigers-women",
         "harlequins": "harlequins-women", "bristol-bears": "bristol-bears-women",
         "gloucester-hartpury": "gloucester-hartpury",
         "exeter-chiefs": "exeter-chiefs-women",
         "loughborough-lightning": "loughborough-lightning",
         "saracens": "saracens-women", "trailfinders": "trailfinders-women",
         "sale-sharks": "sale-sharks-women"}
PHOTO = re.compile(r"https://www\.thepwr\.com/api/clubs/[a-z0-9-]+/players/[a-z0-9-]+/image\?seasonId=20[0-9]{2}01&size=highres")


def slug(value):
    value = unicodedata.normalize("NFKD", value.casefold())
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", "-", value).strip("-")


def club_slug(name):
    key = slug(name or "").removesuffix("-women-rfc").removesuffix("-women")
    return CLUBS.get(key)


def photo_url(club, name, season):
    club = club_slug(club)
    name = slug(name)
    if club and name and type(season) is int and 2017 <= season <= 2099:
        return f"{ROOT}/api/clubs/{club}/players/{name}/image?seasonId={season}01&size=highres"


def candidates(db):
    """Join existing lineups to episode team names, newest seasons first."""
    episodes = {p["_id"]: p for p in db.episodes.find(
        {"series_id": "Rugby_Womens_PWR"}, {"home": 1, "away": 1, "season": 1})}
    result = defaultdict(set)
    for row in db.pwr_lineups.find({}, {"home": 1, "away": 1, "home_team": 1,
                                      "away_team": 1, "season": 1}):
        event = episodes.get(row["_id"], {})
        season = row.get("season") or event.get("season")
        for side in ("home", "away"):
            club = row.get(side + "_team") or event.get(side)
            for p in row.get(side) or []:
                key = player_key("Rugby_Womens_PWR", p)
                if not key or p.get("id") is None:
                    continue
                url = photo_url(club, p["name"], season)
                if url:
                    result[key].add((season, url, "pwr_lineups:" + str(p["id"])))
    return {key: sorted(rows, reverse=True) for key, rows in result.items()}


def valid_image(url):
    if not PHOTO.fullmatch(url):
        raise ValueError("Invalid PWR photo URL")
    req = Request(url, headers={"User-Agent": "pvr-player-metadata/1.0", "Accept": "image/*"})
    with urlopen(req, timeout=30) as response:
        if response.geturl() != url:
            return False
        mime = response.headers.get_content_type()
        data = response.read(16)
        return ((mime == "image/png" and data.startswith(b"\x89PNG\r\n\x1a\n"))
                or (mime == "image/jpeg" and data.startswith(b"\xff\xd8\xff"))
                or (mime == "image/webp" and data.startswith(b"RIFF") and data[8:12] == b"WEBP"))


def run(db, args):
    now = dt.datetime.now(UTC)
    state = db.metadata_state.find_one({"_id": STATE}) or {}
    until = state.get("retry_not_before")
    if until and until.replace(tzinfo=UTC) > now:
        print("PWR photo provider cooldown until " + until.isoformat())
        return 0
    query = {"_id": args.player or {"$regex": "^women:"},
             "photo_url": {"$in": [None, ""]},
             "manual_fields": {"$ne": "photo_url"}}
    if not args.force:
        query["$or"] = [{"pwr_photo_retry_at": {"$exists": False}},
                        {"pwr_photo_retry_at": {"$lte": now}}]
    evidence = candidates(db)
    checked = found = 0
    for player in db.players.find(query).sort("_id", 1):
        if checked >= args.limit:
            break
        rows = [row for row in evidence.get(player["_id"], [])
                if row[2] in (player.get("source_ids") or [])]
        if not rows:
            continue
        # Multiple provider IDs sharing a historical name are ambiguous.
        if len({sid for sid in player.get("source_ids", []) if sid.startswith("pwr_lineups:")}) != 1:
            continue
        filters = {"_id": player["_id"], "photo_url": {"$in": [None, ""]},
                   "manual_fields": {"$ne": "photo_url"},
                   "manual_revision": player.get("manual_revision")}
        success = False
        complete = True
        for season, url, source_id in rows[:3]:
            if checked >= args.limit:
                complete = False
                break
            if checked:
                time.sleep(args.delay)
            checked += 1
            try:
                success = valid_image(url)
            except HTTPError as exc:
                if exc.code in (403, 429, 503):
                    if args.apply:
                        retry = exc.headers.get("Retry-After", "") if exc.headers else ""
                        wait = max(3600, int(retry)) if str(retry).isdigit() else 3600
                        db.metadata_state.update_one({"_id": STATE}, {"$max": {
                            "retry_not_before": dt.datetime.now(UTC) + dt.timedelta(seconds=min(wait, 86400*365))}},
                            upsert=True)
                    print(f"PWR photo cooldown: HTTP {exc.code}")
                    return 1
                if exc.code != 404:
                    complete = False
                    break
            except OSError:
                complete = False
                break
            if success:
                print(player["_id"] + ": " + url)
                if args.apply:
                    db.players.update_one(filters, {"$set": {
                        "photo_url": url, "photo_source": "pwr",
                        "pwr_photo_source_id": source_id}, "$unset": {"pwr_photo_retry_at": ""}})
                found += 1
                break
        if not success and args.apply and (complete or checked < args.limit):
            db.players.update_one(filters, {"$set": {"pwr_photo_retry_at":
                dt.datetime.now(UTC) + dt.timedelta(days=90 if complete else 7)}})
    print(json.dumps({"requests": checked, "photos": found, "preview": not args.apply}))
    return 0


def main():
    from orchestration.polling import database_connection
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--player", help="Exact Atlas player ID")
    parser.add_argument("--limit", type=int, default=50, help="Maximum HTTP requests")
    parser.add_argument("--delay", type=float, default=10)
    parser.add_argument("--database", default=os.getenv("MONGODB_DATABASE", "pvr"))
    args = parser.parse_args()
    if args.limit < 1 or not 10 <= args.delay <= 600:
        parser.error("Positive limit and delay of 10–600 seconds required")
    with database_connection(args.database) as client:
        return run(client[args.database], args)


if __name__ == "__main__":
    raise SystemExit(main())
