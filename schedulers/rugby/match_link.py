"""Shared NFO match link formatting."""
import html
import os
import re
from urllib.parse import urlsplit

ID = re.compile(r"Rugby_[A-Za-z0-9_]+-s[0-9]{4}e[0-9]{3,4}")
LABEL = "Team lineups and match information"


def append_match_link(plot, identifier):
    if not ID.fullmatch(identifier):
        return plot
    base = os.environ.get("PVR_MATCH_BASE_URL", "http://slagg:8787").rstrip("/")
    parsed = urlsplit(base)
    if (parsed.scheme not in ("http", "https") or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or any(ord(c) <= 32 for c in base)):
        raise ValueError("Invalid PVR_MATCH_BASE_URL")
    url = html.escape(f"{base}/match/{identifier}", quote=True)
    link = f'<a href="{url}">{LABEL}</a>'
    plot = plot or ""
    # Replace only a previously generated link, retaining the surrounding plot.
    pattern = r'<a href="[^"]*/match/' + re.escape(identifier) + r'">' + LABEL + r'</a>'
    if re.search(pattern, plot):
        return re.sub(pattern, lambda _: link, plot)
    return plot + ("<br><br>" if plot else "") + link
