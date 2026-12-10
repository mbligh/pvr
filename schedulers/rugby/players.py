"""Player catalogue derived from stored team sheets; no external HTTP requests."""
import re
import unicodedata
from urllib.parse import quote

COLLECTIONS = ("pwr_lineups", "prem_lineups", "world_rugby_lineups")
BASE = "https://www.rugbypass.com/players/"


def player_key(series, player):
    name = player.get("name")
    if not isinstance(name, str) or not name.strip():
        return None
    if series.startswith("Rugby_Womens_"):
        group = "women"
    elif series.startswith("Rugby_Mens_"):
        group = "men"
    else:
        return None
    return group + ":" + " ".join(name.lower().split())


def bio_url(name):
    ascii_name = "".join(c for c in unicodedata.normalize("NFKD", name.lower())
                         if not unicodedata.combining(c))
    slug = re.sub(r"[\s-]+", "-", ascii_name.replace("'", "").replace("’", "")).strip("-")
    return BASE + quote(slug, safe="-") + "/" if slug else None


def lineup_players(lineup):
    for side in ("home", "away"):
        yield from lineup.get(side) or []
        yield from (lineup.get("additional_players") or {}).get(side) or []


def catalogue_records(lineups):
    records = {}
    for collection, lineup in lineups:
        series = lineup.get("series_id") or ""
        for player in lineup_players(lineup):
            key = player_key(series, player)
            if not key:
                continue
            name = " ".join(player["name"].split())
            record = records.setdefault(key, {"_id": key, "name": name,
                "rugbypass_url": bio_url(name), "rugbypass_verified": False,
                "source_ids": set()})
            if player.get("id") is not None:
                record["source_ids"].add(collection + ":" + str(player["id"]))
    for record in records.values():
        record["source_ids"] = sorted(record["source_ids"])
    return list(records.values())


def sync_players(db, lineups, *, apply=False):
    records = catalogue_records(lineups)
    if apply and records:
        from pymongo import UpdateOne
        operations = []
        for record in records:
            ids = record.pop("source_ids")
            key = record.pop("_id")
            operations.append(UpdateOne({"_id": key},
                {"$setOnInsert": record, "$addToSet": {"source_ids": {"$each": ids}}},
                upsert=True))
        for start in range(0, len(operations), 500):
            db.players.bulk_write(operations[start:start + 500], ordered=False)
    return len(records)


def stored_lineups(db):
    for collection in COLLECTIONS:
        for lineup in db[collection].find({}, {"series_id": 1, "home": 1,
                                              "away": 1, "additional_players": 1}):
            yield collection, lineup


def main():
    import argparse
    import os
    from orchestration.polling import database_connection
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--database", default=os.getenv("MONGODB_DATABASE", "pvr"))
    args = parser.parse_args()
    with database_connection(args.database) as client:
        db = client[args.database]
        count = sync_players(db, stored_lineups(db), apply=args.apply)
    print(f"{'Processed' if args.apply else 'Would process'} {count} player records")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
