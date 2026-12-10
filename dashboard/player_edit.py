"""Trusted-LAN player editing; historical lineup keys remain immutable."""
import hashlib
import html
import re
from urllib.parse import unquote, urlsplit

from schedulers.rugby.players import bio_url
from schedulers.rugby.rugbypass_players import BIO
from schedulers.rugby.rugbypass_profiles import NATIONS

FIELDS = ("name", "rugbypass_url", "club", "international", "photo_url",
          "rugbypass_verified", "rugbypass_reviewed_identity")
PATH = re.compile(r"/player/(women|men)/([a-z0-9-]+)/edit")


def esc(value):
    return html.escape(str(value or ""), quote=True)


def edit_path(key):
    gender, _, name = key.partition(":")
    if gender not in ("women", "men") or not name:
        return None
    slug = unquote((bio_url(name) or "/player/").split("/")[-2])
    slug = re.sub(r"[^a-z0-9-]+", "-", slug).strip("-") or "player"
    # Plain space-separated names have human-friendly reversible URLs.
    # Other keys get a stable suffix to disambiguate punctuation and accents.
    if not re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+)*", name):
        slug += "--" + hashlib.sha256(key.encode()).hexdigest()[:16]
    return f"/player/{gender}/{slug}/edit"


def find_player(db, path):
    match = PATH.fullmatch(path)
    if not match:
        return None
    gender, slug = match.groups()
    if "--" not in slug:
        key = gender + ":" + slug.replace("-", " ")
        return db.players.find_one({"_id": key}) if edit_path(key) == path else None
    matches = [p for p in db.players.find({"_id": {"$regex": "^" + gender + ":"}})
               if edit_path(p["_id"]) == path]
    return matches[0] if len(matches) == 1 else None


def portrait_url(value):
    # Browser-loaded images only; never fetch arbitrary URLs server-side.
    if not isinstance(value, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value):
        return None
    try:
        parsed = urlsplit(value)
        if (parsed.scheme in ("http", "https") and parsed.hostname
                and parsed.username is None and parsed.password is None):
            parsed.port  # Reject malformed ports.
            return value
    except ValueError:
        pass
    return None


def player_update(player, form):
    def value(key):
        values = form.get(key, [""])
        if len(values) != 1 or len(values[0]) > 512 or any(ord(c) < 32 for c in values[0]):
            raise ValueError("Invalid " + key)
        return values[0].strip()
    name = value("name")
    if not name:
        raise ValueError("Player name is required")
    url = value("rugbypass_url")
    if url and not BIO.fullmatch(url):
        raise ValueError("Use a canonical HTTPS RugbyPass player URL")
    photo = value("photo_url")
    if photo and not portrait_url(photo):
        raise ValueError("Use a valid HTTP or HTTPS image URL")
    international = value("international")
    verified = value("rugbypass_verified") == "1"
    alias = value("profile_name")
    if (alias or verified) and not url:
        raise ValueError("A profile URL is required for a verified identity")
    reviewed = player.get("rugbypass_reviewed_identity") or {}
    identity = (reviewed if reviewed.get("url") == url and reviewed.get("name") == alias
                else {"url": url, "name": alias, "source": "dashboard"} if alias else None)
    fields = dict(name=name, rugbypass_url=url or None, club=value("club") or None,
                  international=international or None,
                  photo_url=portrait_url(photo),
                  rugbypass_verified=verified, rugbypass_reviewed_identity=identity)
    changed = {k: v for k, v in fields.items() if player.get(k) != v}
    locks = set(player.get("manual_fields") or [])
    locks.update(changed)
    unset = {}
    if "rugbypass_url" in changed:
        unset.update(rugbypass_id="", profile_checked_at="", profile_retry_at="", profile_error="")
        locks.update(("rugbypass_url", "rugbypass_verified", "rugbypass_reviewed_identity"))
    if "club" in changed:
        unset["club_source_url"] = ""
    if "international" in changed:
        unset["international_source_url"] = ""
    if "photo_url" in changed:
        changed["photo_source"] = "manual"
        unset["pwr_photo_source_id"] = ""
    if not changed:
        return None
    update = {"$set": dict(changed, manual_fields=sorted(locks)),
              "$inc": {"manual_revision": 1}}
    if unset:
        update["$unset"] = unset
    return update


def render_editor(player, token, *, message=""):
    def field(label, key, value=None):
        value = player.get(key) if value is None else value
        locked = " · manual" if key in (player.get("manual_fields") or []) else ""
        return f'<label>{esc(label + locked)}<input name="{key}" value="{esc(value)}" maxlength="512"></label>'
    alias = (player.get("rugbypass_reviewed_identity") or {}).get("name") or ""
    photo = portrait_url(player.get("photo_url"))
    picture = f'<img class="editor-photo" src="{esc(photo)}" alt="Player photo">' if photo else ""
    options = sorted({n.replace("-", " ").title() + (" Women" if player["_id"].startswith("women:") else "")
                      for n in NATIONS})
    suggestions = "".join(f'<option value="{esc(n)}"></option>' for n in options)
    checked = " checked" if player.get("rugbypass_verified") else ""
    ids = ", ".join(player.get("source_ids") or [])
    return f'''<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Edit {esc(player.get("name"))}</title><link rel="stylesheet" href="/style.css"></head>
<body><main class="shell player-editor"><h1>Edit {esc(player.get("name"))}</h1>
<p class="intro">{esc(message)}</p>{picture}
<form method="post">
<input type="hidden" name="token" value="{esc(token)}">
{field("Display name", "name")}{field("RugbyPass URL", "rugbypass_url")}
{field("RugbyPass display name / alias", "profile_name", alias)}
{field("Club", "club")}
<label>International affiliation<input name="international" list="nations" maxlength="512" value="{esc(player.get("international"))}"></label>
<datalist id="nations">{suggestions}</datalist>
{field("Photo URL", "photo_url")}
<label><input type="checkbox" name="rugbypass_verified" value="1"{checked}> Profile identity verified</label>
<p class="intro">Changed fields are protected from automatic imports. Save before requesting a refresh.</p>
<div class="actions"><button name="action" value="save">Save</button>
<button id="refresh" name="action" value="refresh">Fetch from RugbyPass</button>
<button name="action" value="reset">Reset retry deadline</button></div></form>
<p>Record ID: {esc(player["_id"])}</p><p>Lineup IDs: {esc(ids)}</p>
<p>Last error: {esc(player.get("profile_error"))}</p>
<p><a href="/">Dashboard</a></p></main></body></html>'''
