"""Shared team-sheet refresh policy, based on the current fixture kickoff."""
import datetime as dt

UTC = dt.timezone.utc
THREE_HOURS = dt.timedelta(hours=3)
ONE_DAY = dt.timedelta(days=1)
FINAL_DELAY = dt.timedelta(days=7)


def utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def kickoff(episode):
    scheduled = utc(episode.get("scheduled"))
    if scheduled is None and episode.get("scheduled_date"):
        # Only an approximate date is known; use noon UTC for ordinary polling.
        return dt.datetime.combine(dt.date.fromisoformat(episode["scheduled_date"]),
                                   dt.time(12), tzinfo=UTC)
    return scheduled


def near_kickoff(episode, now):
    """Only known kickoff times qualify for the frequent kickoff-only job."""
    start = utc(episode.get("scheduled"))
    return start is not None and start <= now < start + THREE_HOURS


def next_complete_check(start, checked):
    """Next milestone after the most recent successful complete sheet."""
    if start is None:
        return None
    if checked < start:
        return min(checked + THREE_HOURS, start)
    if checked < start + ONE_DAY:
        return start + ONE_DAY
    if checked < start + FINAL_DELAY:
        return start + FINAL_DELAY
    return None


def next_incomplete_check(episode, now):
    start = kickoff(episode)
    if start and now < start + dt.timedelta(days=2):
        due = now + THREE_HOURS
        return min(due, start) if now < start else due
    if start and now < start + dt.timedelta(days=14):
        return now + ONE_DAY
    return now + dt.timedelta(days=30)


def is_due(episode, previous, now):
    start = kickoff(episode)
    checked = utc(previous.get("checked_at"))
    retry = utc(previous.get("next_check_at"))
    if previous.get("status") == "complete":
        # Legacy records without a timestamp: revisit recent/coming matches,
        # but do not blindly refetch the entire historical catalogue.
        if checked is None:
            return bool(start and now < start + FINAL_DELAY and not (retry and retry > now))
        due = next_complete_check(start, checked)
    else:
        due = retry
        # Previously saved incomplete records may predate kickoff alignment.
        if start and checked and checked < start and due and due > start:
            due = start
        retry = None
        if due is None:
            return True
    return due is not None and due <= now and not (retry and retry > now)


def preserve_complete(collection, record):
    """Defer a failed refresh but leave the last good sheet/timestamp intact."""
    collection.update_one({"_id": record["_id"]}, {
        "$set": {"next_check_at": record["next_check_at"]}})
    return False
