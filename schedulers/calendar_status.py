"""Durable live calendar fetch health (not snapshot persistence timestamps)."""
import datetime as dt
import socket
import uuid

UTC = dt.timezone.utc
CALENDARS = (
    ("Rugby_Mens_Intl", "World Rugby — Men's Internationals"),
    ("Rugby_Mens_Nations", "World Rugby — Nations Championship"),
    ("Rugby_Mens_Championship", "EPCR — Champions Cup"),
    ("Rugby_Mens_Prem", "Premiership Rugby"),
    ("Rugby_Mens_6N", "Men's Six Nations"),
    ("Rugby_Womens_6N", "Women's Six Nations"),
    ("Rugby_Womens_Intl", "World Rugby — Women's Internationals"),
    ("Rugby_Womens_WXV", "World Rugby — WXV"),
    ("Rugby_Womens_PWR", "Women's Premiership"),
    ("Formula_1", "Formula 1"),
)


def now():
    return dt.datetime.now(UTC)


def track_fetch(db, key, fetch, count):
    """Record each actual live fetch; never call for previews or cached inputs."""
    if db is None:
        return fetch()
    token = uuid.uuid4().hex
    collection = db.calendar_poll_state
    collection.update_one({"_id": key}, {"$set": {
        "run_id": token, "last_attempt": now(), "running": True,
        "host": socket.gethostname(),
    }}, upsert=True)
    query = {"_id": key, "run_id": token}
    try:
        result = fetch()
        size = count(result)
    except Exception:
        collection.update_one(query, {"$set": {
            "running": False, "last_failure": now(), "reason": "calendar_fetch_failed",
        }, "$inc": {"failures": 1}})
        raise
    collection.update_one(query, {"$set": {
        "running": False, "last_success": now(), "failures": 0,
        "reason": None, "fixtures": size,
    }})
    return result
