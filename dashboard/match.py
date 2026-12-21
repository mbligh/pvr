"""Read-only, spoiler-free rugby match information."""
import html
from datetime import datetime, timezone as dt_timezone
import re
from urllib.parse import urlsplit

from zoneinfo import ZoneInfo

from .data import SERIES, event_time
from .player_edit import edit_path, portrait_url
from schedulers.rugby.players import player_key, BASE
from schedulers.rugby.rugbypass_profiles import NATIONS

ID = re.compile(r"(Rugby_[A-Za-z0-9_]+)-s([0-9]{4})e([0-9]{3,4})")
COLLECTIONS = {"Rugby_Womens_PWR": "pwr_lineups", "Rugby_Mens_Prem": "prem_lineups"}
OFFICIALS = (("referee", "Referee"), ("assistant_referee_1", "Assistant referee 1"),
             ("assistant_referee_2", "Assistant referee 2"), ("tmo", "TMO"),
             ("fpro", "Foul-play review officer"))


def esc(value):
    return html.escape(str(value or ""), quote=True)


def source_link(url):
    if not isinstance(url, str) or any(ord(c) <= 32 for c in url):
        return ""
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
            return ""
    except ValueError:
        return ""
    return f' <a href="{esc(url)}" rel="noreferrer">Source</a>'


def international_flag(value):
    if not isinstance(value, str) or not value.strip():
        return ""
    label = value.strip()
    nation = "-".join(label.casefold().split())
    while nation.endswith(("-women", "-rugby")):
        nation = nation.rsplit("-", 1)[0]
    nation = {"all-blacks": "new-zealand", "black-ferns": "new-zealand",
              "springboks": "south-africa", "springbok": "south-africa",
              "wallabies": "australia", "wallaroos": "australia",
              "england-red-roses": "england", "red-roses": "england",
              "united-states": "usa"}.get(nation, nation)
    if nation not in NATIONS:
        return esc(label)
    filename = "United-States" if nation == "usa" else nation.title()
    url = "https://eu-cdn.rugbypass.com/images/flags/" + filename + ".png"
    return (f'<img class="player-flag" src="{esc(url)}" alt="{esc(label)}" '
            f'title="{esc(label)}" loading="lazy" decoding="async" '
            'referrerpolicy="no-referrer">')


def load_match(db, identifier):
    match = ID.fullmatch(identifier)
    if not match or match[1] not in SERIES:
        return None
    series, season, episode = match.groups()
    number = int(episode)
    if number < 1 or episode != f"{number:03d}":
        return None
    rows = list(db.episodes.find(
        {"series_id": series, "season": int(season), "episode": number},
        {"home": 1, "away": 1, "scheduled": 1, "scheduled_date": 1, "venue": 1,
         "match_officials": 1, "broadcast_commentary": 1, "crew_icdb": 1}).limit(2))
    if len(rows) != 1:
        return None
    event = rows[0]
    collection = COLLECTIONS.get(series, "world_rugby_lineups")
    lineup = db[collection].find_one({"_id": event["_id"]},
        {"home": 1, "away": 1, "source": 1, "url": 1}) or {}
    if lineup.get("home") or lineup.get("away"):
        keys = {player_key(series, p) for side in ("home", "away")
                for p in lineup.get(side, [])} - {None}
        fields = ("rugbypass_url", "photo_url", "international", "name")
        metadata = {p["_id"]: p for p in db["players"].find(
            {"_id": {"$in": sorted(keys)}}, {field: 1 for field in fields})}
        lineup = dict(lineup)
        for side in ("home", "away"):
            lineup[side] = [
                dict(p, **{field: metadata.get(player_key(series, p), {}).get(field)
                           for field in fields if field != "name"},
                     display_name=metadata.get(player_key(series, p), {}).get("name"),
                     edit_url=edit_path(player_key(series, p)) if player_key(series, p) in metadata else None)
                for p in lineup.get(side, [])]
    from .squad import squad_links
    links = squad_links(db, series, event)
    if links:
        event = dict(event, squad_links=links)
    return event, lineup


def players(lineup, side):
    return {p["shirt_number"]: p for p in lineup.get(side, [])
            if type(p.get("shirt_number")) is int and 1 <= p["shirt_number"] <= 23
            and p.get("name")}


def render_player(p):
    if not p:
        return "—"
    name = esc(p.get("display_name") or p["name"])
    edit = p.get("edit_url")
    attr = f' data-player-edit="{esc(edit)}"' if edit else ""
    url = p.get("rugbypass_url")
    if isinstance(url, str) and re.fullmatch(re.escape(BASE) + r"[^/?#\s]+/", url):
        name = f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer"{attr}>{name}</a>'
    elif isinstance(p.get("official_profile_url"), str) and re.fullmatch(
            r"https://www\.thepwr\.com/clubs/[a-z0-9-]+/players/[a-z0-9-]+\?seasonId=20[0-9]{2}01",
            p["official_profile_url"]):
        url = p["official_profile_url"]
        name = f'<a href="{esc(url)}" target="_blank" rel="noopener noreferrer"{attr}>{name}</a>'
    elif edit:
        name = f'<a href="{esc(edit)}"{attr}>{name}</a>'
    name += " (c)" if p.get("captain") else ""
    photo = p.get("photo_url")
    image = ""
    if portrait_url(photo):
        image = (f'<img src="{esc(photo)}" alt="" width="72" height="72" '
                 'loading="lazy" decoding="async" referrerpolicy="no-referrer">')
    international = international_flag(p.get("international"))
    return (f'<div class="match-player"><span class="player-photo">{image}</span>'
            f'<span class="player-name">{name}</span>'
            f'<span class="player-international">{international}</span></div>')


def render_match(identifier, event, lineup, *, timezone=ZoneInfo("America/New_York")):
    moment, day_only = event_time(event, timezone)
    date_label = ""
    if moment is not None:
        local = moment.astimezone(timezone)
        date_label = local.strftime("%a %d %b %Y" if day_only else "%a %d %b %Y · %I:%M %p %Z")
    subtitle = " · ".join(str(value) for value in (identifier, date_label, event.get("venue")) if value)
    home, away = players(lineup, "home"), players(lineup, "away")
    title = f'{event.get("home") or "Home"} vs {event.get("away") or "Away"}'
    def team(side, fallback=""):
        name = esc(event.get(side) or fallback)
        url = (event.get("squad_links") or {}).get(side)
        return f'<a href="{esc(url)}">{name}</a>' if url else name
    rows = []
    if home or away:
        sections = {1: "Forwards", 9: "Backs", 16: "Replacements"}
        for n in range(1, 24):
            if n in sections:
                rows.append(f'<tr><th></th><th class="team-middle">{sections[n]}</th><th></th></tr>')
            rows.append(f'<tr><td>{render_player(home.get(n))}</td><td class="team-middle">{n}</td><td>{render_player(away.get(n))}</td></tr>')
    table = ('<table><thead><tr><th>' + team("home")
             + '</th><th class="team-middle">No.</th><th>' + team("away") + '</th></tr></thead><tbody>'
             + "".join(rows) + '</tbody></table>') if rows else '<p>Team lineups not available.</p>'
    officials = event.get("match_officials") or {}
    roles = "".join(f"<li>{label}: {esc(officials[key])}</li>" for key, label in OFFICIALS if officials.get(key))
    crew = []
    for broadcast in event.get("broadcast_commentary") or []:
        people = "".join(f'<li>{esc(p.get("role"))}: {esc(p.get("name"))}'
                         + (f' ({esc(p["language"])})' if p.get("language") else "") + "</li>"
                         for p in broadcast.get("people") or [] if p.get("name"))
        if people:
            crew.append(f'<h3>{esc(broadcast.get("channel"))}{source_link(broadcast.get("url"))}</h3><ul>{people}</ul>')
    check = event.get("crew_icdb") or {}
    messages = {
        "source_error": "ICDb sitemap could not be retrieved or parsed.",
        "no_candidate": "No candidate fixture found in the ICDb sitemap.",
        "no_verified_crew": "No verified commentary crew found on the candidate ICDb pages.",
        "incomplete": "ICDb check incomplete (request failed or fetch limit reached).",
        "matched": "Verified ICDb commentary found.",
    }
    message = messages.get(check.get("status"), "ICDb check not recorded.")
    checked_at = check.get("checked_at")
    if isinstance(checked_at, datetime):
        if checked_at.tzinfo is None:
            checked_at = checked_at.replace(tzinfo=dt_timezone.utc)
        message += " Last attempt: " + checked_at.astimezone(timezone).strftime("%Y-%m-%d %H:%M %Z") + "."
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(title)}</title><link rel="stylesheet" href="/style.css"><script src="/dashboard.js" defer></script></head>
<body><main class="shell match-page"><header><h1>{team("home", "Home")} vs {team("away", "Away")}</h1>
<p class="intro">{esc(subtitle)}</p></header>
<section><h2>Team lineups</h2>{table}<p>{esc(lineup.get("source"))}{source_link(lineup.get("url"))}</p></section>
<section><h2>Match officials</h2>{("<ul>" + roles + "</ul>" + source_link(officials.get("url"))) if roles else "<p>Officials not available.</p>"}</section>
<section><h2>Broadcast commentary</h2>{"".join(crew) or "<p>Commentary not available.</p>"}<p class="intro">{esc(message)}</p></section>
<p class="intro">External source pages may contain scores.</p></main></body></html>"""
