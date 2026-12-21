"""Read-only team squads with live catalogue metadata, independent of match selection."""
import re
from urllib.parse import urlsplit

from .data import SERIES, aware
from .player_edit import edit_path, portrait_url
from schedulers.rugby.pwr_photos import club_slug, slug
from schedulers.rugby.prem_identity import normalize_team as prem_key
from schedulers.rugby.rugbypass_profiles import NATIONS
from schedulers.rugby.rugbypass_players import PREM_TEAMS, BIO
from matchers.rugbypass import normalize_team

PWR = "Rugby_Womens_PWR"
PREM = "Rugby_Mens_Prem"
SLUG = re.compile(r"[a-z0-9-]{1,100}")
PATH = re.compile(r"/squad/(Rugby_[A-Za-z0-9_]+)/([a-z0-9-]{1,100})")
PREM_ALIASES = {
    "bath": "bath", "bristol": "bristol", "bristolbears": "bristol",
    "exeterchiefs": "exeter-chiefs", "gloucester": "gloucester",
    "harlequins": "harlequins", "leicester": "leicester", "leicestertigers": "leicester",
    "newcastle": "newcastle", "northampton": "northampton", "northamptonsaints": "northampton",
    "sale": "sale", "salesharks": "sale", "saracens": "saracens",
}
POSITION_ORDER = ("Prop", "Hooker", "Lock", "Flanker", "No. 8",
                  "Scrum-Half", "Fly-Half", "Centre", "Wing", "Fullback")
POSITION_RANK = {name: i for i, name in enumerate(POSITION_ORDER)}
POSITION_LABELS = {re.sub(r"[^a-z0-9]", "", name.casefold()): name for name in POSITION_ORDER}
POSITION_LABELS.update({"number8": "No. 8", "numbereight": "No. 8", "8": "No. 8",
                        "noeight": "No. 8", "center": "Centre"})

PLAYER_FIELDS = {k: 1 for k in ("name", "rugbypass_url", "rugbypass_verified",
                                  "photo_url", "international", "manual_fields")}


def gender(series):
    return "women" if series.startswith("Rugby_Womens_") else "men"


def national_slug(series, name):
    nation = normalize_team(name).replace(" ", "-")
    nation = {"united-states": "usa", "red-roses": "england", "black-ferns": "new-zealand",
              "wallaroos": "australia"}.get(nation, nation)
    if nation not in NATIONS:
        return None
    return nation + ("-women" if gender(series) == "women" else "")


def team_id(series, name):
    if not isinstance(name, str):
        return None
    if series == PREM:
        return PREM_ALIASES.get(prem_key(name))
    return national_slug(series, name)


def allowed_team(series, key):
    if series not in SERIES or not series.startswith("Rugby_"):
        return False
    if series == PWR:
        return bool(SLUG.fullmatch(key))
    if series == PREM:
        return key in PREM_TEAMS
    if gender(series) == "women":
        return key.endswith("-women") and key.removesuffix("-women") in NATIONS
    return key in NATIONS


def squad_links(db, series, event):
    """Only link teams with an actual stored roster, not a guessed team name."""
    names = {side: event.get(side) for side in ("home", "away")
             if isinstance(event.get(side), str)}
    if not names:
        return {}
    if series == PWR:
        # Discover current club names dynamically, with the established PWR
        # aliases for fixtures whose spelling differs from the directory.
        clubs = list(db.pwr_squads.find({"active": True}, {"name": 1}))
        candidates = {}
        for side, name in names.items():
            aliases = (slug(name), club_slug(name))
            matches = {row["_id"] for row in clubs
                       if row["_id"] in aliases or slug(row.get("name") or "") == aliases[0]}
            if len(matches) == 1:
                candidates[side] = next(iter(matches))
    else:
        candidates = {side: team_id(series, name) for side, name in names.items()}
        keys = [key for key in candidates.values() if key and allowed_team(series, key)]
        if not keys:
            return {}
        available = {row["_id"] for row in db.teams.find(
            {"_id": {"$in": keys}, "players.0": {"$exists": True}}, {"_id": 1})}
        candidates = {side: key for side, key in candidates.items() if key in available}
    return {side: f"/squad/{series}/{key}" for side, key in candidates.items()
            if key and allowed_team(series, key)}


def official_profile(value, club):
    if not isinstance(value, str) or any(ord(c) <= 32 for c in value):
        return None
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.netloc == "www.thepwr.com"
                and not url.fragment
                and re.fullmatch(r"/clubs/" + re.escape(club) + r"/players/[a-z0-9-]+", url.path)
                and re.fullmatch(r"seasonId=20\d{2}01", url.query)):
            return value
    except ValueError:
        pass
    return None


def load_squad(db, path):
    match = PATH.fullmatch(path)
    if not match:
        return None
    series, key = match.groups()
    if not allowed_team(series, key):
        return None
    official = series == PWR
    if official:
        roster = db["pwr_squads"].find_one({"_id": key, "active": True})
    else:
        roster = db["teams"].find_one({"_id": key})
    if not roster:
        return None
    prefix = gender(series) + ":"
    if official:
        rows = roster.get("players") or []
    else:
        rows = [{"player_id": pid} for pid in roster.get("players") or []
                if isinstance(pid, str) and pid.startswith(prefix)]
    keys = sorted({row["player_id"] for row in rows
                   if isinstance(row.get("player_id"), str) and row["player_id"].startswith(prefix)})
    metadata = {p["_id"]: p for p in db["players"].find({"_id": {"$in": keys}}, PLAYER_FIELDS)} if keys else {}
    players = []
    for row in rows:
        pid = row.get("player_id")
        p = metadata.get(pid, {})
        name = p.get("name") or row.get("name")
        if not name:
            continue
        photo = p.get("photo_url")
        if (official and not portrait_url(photo)
                and "photo_url" not in (p.get("manual_fields") or [])):
            photo = row.get("photo_url")
        profile = official_profile(row.get("profile_url"), key) if official else None
        bio = p.get("rugbypass_url")
        # The official profile is preferable to an unverified guessed URL.
        if profile and (not isinstance(bio, str) or not BIO.fullmatch(bio)
                        or (not p.get("rugbypass_verified")
                            and "rugbypass_url" not in (p.get("manual_fields") or []))):
            bio = None
        players.append({"name": name, "photo_url": photo,
                        "international": p.get("international"), "rugbypass_url": bio,
                        "official_profile_url": profile,
                        "edit_url": edit_path(pid) if p else None,
                        "position": row.get("position") if official else None})
    return series, roster, players, official


def position_group(value):
    label = (value or "").strip()
    key = re.sub(r"[^a-z0-9]", "", label.casefold())
    return POSITION_LABELS.get(key, label.title() or "Other players")


def render_squad(series, roster, players, official, *, timezone):
    # Reuse the match row markup, photo sizes, flags and right-click editor.
    from .match import esc, render_player, source_link
    name = roster.get("name") or roster["_id"]
    groups = {}
    for p in players:
        group = position_group(p.get("position")) if official else ""
        groups.setdefault(group, []).append(p)
    body = []
    for group, members in sorted(groups.items(), key=lambda item: POSITION_RANK.get(item[0], len(POSITION_ORDER))):
        if group:
            body.append(f"<h3>{esc(group)}</h3>")
        body.append('<ul class="squad-grid">' + "".join(
            "<li>" + render_player(p) + "</li>"
            for p in sorted(members, key=lambda row: row["name"].casefold())) + "</ul>")
    if not body:
        body.append("<p>Squad players not available.</p>")
    label = "Official current PWR squad" if official else "RugbyPass player catalogue (may include former players or omit current players)"
    checked = aware(roster.get("checked_at"))
    if official and checked:
        label += " · Updated " + checked.astimezone(timezone).strftime("%d %b %Y")
    url = roster.get("source_url") if official else roster.get("rugbypass_url")
    count = f"{len(players)} player" + ("" if len(players) == 1 else "s")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(name)} – Squad</title><link rel="stylesheet" href="/style.css"><script src="/dashboard.js" defer></script></head>
<body><main class="shell match-page squad-page"><header><h1>{esc(name)}</h1>
<p class="intro">{esc(label)} · {count}{source_link(url)}</p>
<p><a href="/?series={esc(series)}">Library</a></p></header>
<section><h2>Squad</h2>{"".join(body)}</section>
</main></body></html>"""
