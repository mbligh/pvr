"""Incremental RugbyPass profile metadata and reverse team membership."""
import argparse
import base64
import datetime as dt
import json
import os
import re
import time
import unicodedata
from collections import defaultdict
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from .rugbypass_players import ROOT, TEAM, BIO
from .players import bio_url

UTC = dt.timezone.utc
STATE = "rugby_rugbypass_profiles"
# Explicit senior national team names/slugs; unknown teams are not guessed
# to be international just because they are not in PREM/PWR.
NATIONS = set("""argentina australia belgium brazil canada chile china colombia
czech-republic england fiji france georgia germany hong-kong hong-kong-china
ireland italy japan kenya madagascar mexico namibia netherlands new-zealand
paraguay poland portugal romania samoa scotland south-africa south-korea
spain sweden switzerland tonga uganda uruguay usa united-states wales
zimbabwe""".split())
CDN = "https://eu-cdn.rugbypass.com"


def name_key(name):
    normalized = unicodedata.normalize("NFKD", name.casefold())
    normalized = "".join(c for c in normalized if not unicodedata.combining(c))
    normalized = re.sub(r"['’‘ʼ]", "", normalized)
    normalized = "".join(" " if unicodedata.category(c) == "Pd" else c for c in normalized)
    return " ".join(normalized.split())


def image_url(value, kind):
    if not value:
        return None
    url = urlsplit(value)
    prefix = "/webp-images/images/" + kind + "/"
    if (url.scheme == "https" and url.netloc == "eu-cdn.rugbypass.com"
            and url.path.startswith(prefix)
            and re.fullmatch(r"[0-9]+\.(?:png|jpg|jpeg)\.webp",
                             url.path[len(prefix):])):
        return CDN + url.path
    return None


def team_type(slug):
    if slug.removesuffix("-women") in NATIONS:
        return "international"
    return "other"


class ProfileParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.section = None
        self.current = None
        self.teams = {}
        self.heading = False
        self.name = []
        self.canonical = None
        self.images = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "h1":
            self.heading = True
        if tag == "link" and a.get("rel") == "canonical":
            self.canonical = a.get("href")
        if tag == "div":
            self.depth += 1
            if "player-teams" in (a.get("class") or "").split():
                self.section = self.depth
        if tag == "a" and self.section is not None:
            url = urljoin(ROOT, a.get("href") or "")
            name = (a.get("aria-label") or "").strip()
            if name and TEAM.fullmatch(url):
                slug = url.rstrip("/").rsplit("/", 1)[-1]
                self.current = {"_id": slug, "name": name,
                                "rugbypass_url": url, "type": team_type(slug)}
                self.teams[slug] = self.current
        if tag == "img":
            src = a.get("data-src") or a.get("src")
            photo = image_url(src, "players/head")
            if photo:
                self.images.append((a.get("alt") or "", photo))
            if self.current:
                logo = image_url(src, "team-images/logos/png")
                if logo:
                    self.current["logo_url"] = logo

    def handle_endtag(self, tag):
        if tag == "h1":
            self.heading = False
        if tag == "a":
            self.current = None
        if tag == "div":
            if self.depth == self.section:
                self.section = None
                self.current = None
            self.depth -= 1

    def handle_data(self, data):
        if self.heading:
            self.name.append(data)


def parse_profile(html, player):
    parser = ProfileParser()
    parser.feed(html)
    actual_name = " ".join("".join(parser.name).split())
    expected_name = player["name"]
    expected_url = player["rugbypass_url"]
    actual_url = urljoin(ROOT, parser.canonical) if parser.canonical else None
    details = (f"expected name={expected_name!r}, canonical={expected_url!r}; "
               f"actual name={actual_name!r}, canonical={actual_url!r}")
    if actual_url != expected_url or not BIO.fullmatch(expected_url):
        raise ValueError("Profile canonical URL mismatch: " + details)
    if not actual_name:
        raise ValueError("Missing profile heading: " + details)
    reviewed = player.get("rugbypass_reviewed_identity") or {}
    reviewed_match = (reviewed.get("url") == expected_url
                      and name_key(reviewed.get("name") or "") == name_key(actual_name))
    if (name_key(actual_name) != name_key(expected_name)
            and not reviewed_match
            and not (player.get("rugbypass_verified") is True
                     and player.get("rugbypass_id")
                     and (TEAM.fullmatch(player.get("club_source_url") or "")
                          or TEAM.fullmatch(player.get("international_source_url") or "")))):
        raise ValueError("Profile name mismatch: " + details)
    teams = list(parser.teams.values())
    for team in teams:
        if team["rugbypass_url"] == player.get("club_source_url"):
            team["type"] = "club"
    national = [t["name"] for t in teams if t["type"] == "international"]
    photos = {url for name, url in parser.images
              if name_key(name) in {name_key(actual_name), name_key(expected_name)}}
    result = {"rugbypass_verified": True}
    if teams:
        result["teams"] = [t["name"] for t in teams]
        result["team_affiliations"] = teams
        if len(national) == 1:
            result["international"] = national[0]
    if len(photos) == 1:
        result["photo_url"] = photos.pop()
    if not teams and "photo_url" not in result:
        raise ValueError("No identifiable profile metadata")
    return result


def fetch_profile(url):
    if not BIO.fullmatch(url):
        raise ValueError("Unexpected profile URL")
    request = Request(url, headers={"User-Agent": "pvr-player-metadata/1.0",
                                    "Accept": "text/html"})
    with urlopen(request, timeout=30) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected profile redirect")
        data = response.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError("Oversized profile")
        return data.decode("utf-8")


class ProfileDiscoveryError(ValueError):
    """Candidates existed but could not be safely identified."""


def candidate_urls(player):
    """Bounded alternatives, including apostrophes represented as separators."""
    original = player["rugbypass_url"]
    base = re.sub(r"-[12]$", "", original.rstrip("/")) + "/"
    variants = [base]
    punctuation = bio_url(re.sub(r"['’‘ʼ]", " ", player["name"]))
    if punctuation and punctuation not in variants:
        variants.append(punctuation)
    return list(dict.fromkeys(url for stem in variants
                              for url in (stem, stem.rstrip("/") + "-1/",
                                          stem.rstrip("/") + "-2/")
                              if url != original and BIO.fullmatch(url)))


def fetch_player_fields(player, delay):
    url = player["rugbypass_url"]
    try:
        html = fetch_profile(url)
    except HTTPError as original:
        if original.code != 404:
            raise
        rejected = []
        for candidate in candidate_urls(player):
            time.sleep(delay)
            try:
                html = fetch_profile(candidate)
            except HTTPError as exc:
                if exc.code == 404:
                    continue
                raise
            # Squad verification applies only to the original URL.
            # Require a matching name AND known team for a guessed replacement.
            try:
                fields = parse_profile(html, dict(player, rugbypass_url=candidate,
                                                  rugbypass_verified=False))
            except ValueError as exc:
                rejected.append(f"{candidate}: {exc}")
                continue
            known = {player.get("club_source_url"), player.get("international_source_url")} - {None, ""}
            observed = {t["rugbypass_url"] for t in fields.get("team_affiliations", [])}
            if not known.intersection(observed):
                rejected.append(f"{candidate}: no corroborating team")
                continue
            fields["rugbypass_url"] = candidate
            print(f'{player["_id"]}: corrected profile URL {url} -> {candidate}')
            return fields
        if rejected:
            raise ProfileDiscoveryError("; ".join(rejected))
        raise original
    return parse_profile(html, player)


def har_profiles(path):
    for entry in json.loads(Path(path).read_text())["log"]["entries"]:
        url = entry["request"]["url"]
        response = entry["response"]
        content = response["content"]
        if not BIO.fullmatch(url) or response["status"] != 200 or not content.get("text"):
            continue
        body = content["text"]
        if content.get("encoding") == "base64":
            body = base64.b64decode(body).decode("utf-8")
        yield url, body


def rebuild_teams(db):
    # Rebuild only our managed membership arrays; retain other team metadata.
    teams = {}
    for player in db.players.find({}, {"team_affiliations": 1, "club": 1,
                                       "club_source_url": 1, "international": 1,
                                       "international_source_url": 1, "manual_fields": 1}):
        locks = set(player.get("manual_fields") or [])
        affiliations = [team for team in player.get("team_affiliations") or []
                        if not (team["type"] == "international" and "international" in locks
                                and team["name"] != player.get("international"))
                        and not (team["type"] == "club" and "club" in locks
                                 and team["name"] != player.get("club"))]
        url = player.get("club_source_url") or ""
        if player.get("club") and TEAM.fullmatch(url):
            slug = url.rstrip("/").rsplit("/", 1)[-1]
            affiliations.append({"_id": slug, "name": player["club"],
                                 "type": "club", "rugbypass_url": url})
        url = player.get("international_source_url") or ""
        if player.get("international") and TEAM.fullmatch(url):
            slug = url.rstrip("/").rsplit("/", 1)[-1]
            affiliations.append({"_id": slug, "name": player["international"],
                                 "type": "international", "rugbypass_url": url})
        for team in affiliations:
            key = team["_id"]
            record = teams.setdefault(key, {"name": team["name"], "type": team["type"],
                "rugbypass_url": team["rugbypass_url"], "players": set()})
            if team["type"] != "other":
                record["type"] = team["type"]
            if team.get("logo_url"):
                record["logo_url"] = team["logo_url"]
            record["players"].add(player["_id"])
    for key, record in teams.items():
        record["players"] = sorted(record["players"])
        record["membership_source"] = "rugbypass"
        db.teams.update_one({"_id": key}, {"$set": record}, upsert=True)
    db.teams.update_many({"membership_source": "rugbypass",
                          "_id": {"$nin": list(teams)}}, {"$set": {"players": []}})
    return len(teams)


def retry_days(exc):
    # A genuinely absent profile is much less likely to change overnight.
    if getattr(exc, "code", None) == 404:
        return 90
    if isinstance(exc, ValueError):
        return 30
    return 7


def run(db, args):
    now = dt.datetime.now(UTC)
    if args.rebuild_teams:
        print(json.dumps({"teams": rebuild_teams(db) if args.apply else None,
                          "preview": not args.apply}))
        return 0
    state = db.metadata_state.find_one({"_id": STATE}) or {}
    until = state.get("retry_not_before")
    if not args.har and until and until.replace(tzinfo=UTC) > now:
        print("RugbyPass profile cooldown until " + until.isoformat())
        return 0
    query = {"rugbypass_url": {"$type": "string"}}
    if args.player:
        query["_id"] = args.player
    elif args.gender != "all":
        query["_id"] = {"$regex": "^" + args.gender + ":"}
    if not args.har and not args.force:
        query["$and"] = [
            {"$or": [{"profile_checked_at": {"$exists": False}},
                     {"profile_checked_at": {"$lt": now - dt.timedelta(days=30)}}]},
            {"$or": [{"profile_retry_at": {"$exists": False}},
                     {"profile_retry_at": {"$lte": now}}]}]
    if args.har:
        jobs = []
        for url, html in har_profiles(args.har):
            for player in db.players.find(dict(query, rugbypass_url=url)):
                jobs.append((player, html))
    else:
        order = [("rugbypass_verified", -1), ("profile_checked_at", 1), ("_id", 1)]
        if args.gender == "all" and not args.player:
            queues = [iter(db.players.find(dict(query, _id={"$regex": "^" + gender + ":"}))
                           .sort(order).limit(args.limit))
                      for gender in ("women", "men")]
            jobs = []
            while queues and len(jobs) < args.limit:
                for queue in list(queues):
                    player = next(queue, None)
                    if player is None:
                        queues.remove(queue)
                    else:
                        jobs.append((player, None))
                        if len(jobs) >= args.limit:
                            break
        else:
            jobs = [(p, None) for p in db.players.find(query).sort(order).limit(args.limit)]
    success = failures = 0
    for index, (player, html) in enumerate(jobs):
        if html is None and index:
            time.sleep(args.delay)
        try:
            fields = (parse_profile(html, player) if html is not None
                      else fetch_player_fields(player, args.delay))
            if args.apply:
                locked = set(player.get("manual_fields") or [])
                if "rugbypass_url" in locked and fields.get("rugbypass_url", player["rugbypass_url"]) != player["rugbypass_url"]:
                    raise ValueError("Discovered alternative differs from manually locked URL")
                fields = {k: v for k, v in fields.items() if k not in locked}
                unset = {"profile_retry_at": "", "profile_error": ""}
                if "photo_url" in fields:
                    fields["photo_source"] = "rugbypass"
                    unset["pwr_photo_source_id"] = ""
                fields["profile_checked_at"] = dt.datetime.now(UTC)
                db.players.update_one({"_id": player["_id"],
                                       "rugbypass_url": player["rugbypass_url"],
                                       "manual_revision": player.get("manual_revision")},
                                      {"$set": fields, "$unset": unset})
            success += 1
        except (OSError, ValueError) as exc:
            failures += 1
            print(player["_id"] + ": " + str(exc))
            status = getattr(exc, "code", None)
            if status in (403, 429, 503):
                if args.apply:
                    delay = {403: 86400, 429: 21600, 503: 3600}[status]
                    retry = getattr(exc, "headers", {}).get("Retry-After", "")
                    if str(retry).isdigit():
                        delay = max(delay, int(retry))
                    db.metadata_state.update_one({"_id": STATE},
                        {"$max": {"retry_not_before": dt.datetime.now(UTC) +
                                  dt.timedelta(seconds=min(delay, 365*86400))}},
                        upsert=True)
                break
            if args.apply and not args.har:
                db.players.update_one({"_id": player["_id"], "rugbypass_url": player["rugbypass_url"],
                                       "manual_revision": player.get("manual_revision")},
                    {"$set": {"profile_retry_at": dt.datetime.now(UTC) +
                              dt.timedelta(days=retry_days(exc)),
                              "profile_error": str(exc)[:2000]}})
    count = rebuild_teams(db) if args.apply else None
    print(json.dumps({"profiles": success, "errors": failures, "teams": count,
                      "preview": not args.apply}))
    return int(bool(failures))


def main():
    from orchestration.polling import database_connection
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--har")
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--player", help="Exact Atlas player _id")
    selection.add_argument("--gender", choices=("all", "women", "men"), default="all",
                           help="Restrict profiles by category (default: alternate women and men)")
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--delay", type=float, default=10)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--rebuild-teams", action="store_true")
    parser.add_argument("--database", default=os.getenv("MONGODB_DATABASE", "pvr"))
    args = parser.parse_args()
    if args.limit < 1 or not 10 <= args.delay <= 600:
        parser.error("Positive limit and delay of 10–600 seconds required")
    with database_connection(args.database) as client:
        return run(client[args.database], args)


if __name__ == "__main__":
    raise SystemExit(main())

