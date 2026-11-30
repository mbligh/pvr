"""Match full Women's Six Nations archive replays by explicit competition year."""
import datetime as dt
import re

from matchers.pwr import fixture_date
from matchers.rugbypass import normalize_team

SERIES_ID = "Rugby_Womens_6N"
METHOD = "youtube-womens-sixnations-teams-season-v1"
CATALOGUE = "womens-sixnations-archive"
TEAMS = "England|France|Ireland|Italy|Scotland|Wales"
TITLE = re.compile(
    rf"^\s*(?P<home>{TEAMS})\s+(?:v|vs|versus)\.?\s+(?P<away>{TEAMS})"
    r"\s*[-–—|:]\s*women(?:['’]?s)?\s+(?:six|6)\s+nations"
    r"(?:\s+rugby)?\s+(?P<year>20\d{2})"
    r"(?:\s*[-–—|:]?\s*full match(?: replay)?)?\s*$", re.I)
MIN_DURATION = 60 * 60
EXCLUDED = {"cancelled", "canceled", "superseded", "postponed", "abandoned"}


def is_archive(release):
    return (release.get("source") == "youtube"
            and (release.get("metadata") or {}).get("catalogue") == CATALOGUE)


def match_release(release, episodes):
    if not is_archive(release):
        return {"status": "not_womens_sixnations"}
    title = release.get("title")
    match = TITLE.fullmatch(title) if isinstance(title, str) else None
    if not match:
        return {"status": "not_womens_sixnations"}
    if release.get("available") is not True:
        return {"status": "unavailable"}
    duration = release.get("duration")
    if type(duration) not in (int, float) or not duration >= MIN_DURATION:
        return {"status": "not_full_match"}
    try:
        uploaded = dt.datetime.strptime(release["metadata"]["upload_date"], "%Y%m%d").date()
    except (KeyError, TypeError, ValueError):
        return {"status": "undated"}
    teams = (normalize_team(match["home"]), normalize_team(match["away"]))
    season = int(match["year"])
    if uploaded < dt.date(2026, 1, 1) or season < 2026 or uploaded.year < season:
        return {"status": "outside_archive_scope"}
    if teams[0] == teams[1]:
        return {"status": "not_womens_sixnations"}
    evidence = {"teams": list(teams), "season": season, "date_basis": "title_season",
                "upload_date": uploaded.isoformat()}
    # A pairing occurs once per tournament. A recent upload of an old match
    # must never be linked to a different season. Do not use upload date as kickoff.
    candidates = [
        ep for ep in episodes
        if ep.get("series_id") == SERIES_ID and ep.get("season") == season
        and str(ep.get("status", "")).lower() not in EXCLUDED
        and (normalize_team(ep.get("home")), normalize_team(ep.get("away"))) == teams
    ]
    if not candidates:
        return dict(evidence, status="no_fixture")
    if len(candidates) != 1:
        return dict(evidence, status="ambiguous",
                    candidates=[ep["_id"] for ep in candidates])
    episode = candidates[0]
    if type(episode.get("episode")) is not int:
        return dict(evidence, status="unnumbered_fixture")
    scheduled = fixture_date(episode)
    if scheduled is None or scheduled.year != season or scheduled > uploaded:
        return dict(evidence, status="invalid_fixture_date")
    return dict(evidence, status="candidate", episode_id=episode["_id"],
                series_id=SERIES_ID, episode=episode["episode"],
                scheduled_date=scheduled.isoformat())
