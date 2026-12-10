"""Request headers for the official public PWR JSON API."""
import os
from urllib.parse import urlsplit

# Public client key published in the official PWR website's JavaScript.
PUBLIC_CLIENT_KEY = "cd8c7974abcffb884a29f5e0bb608c0e"


def pwr_headers(url, user_agent):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != "www.thepwr.com":
        raise ValueError("Unexpected PWR API endpoint")
    return {
        "User-Agent": user_agent,
        "Accept": "application/json",
        "X-PWR-Key": os.environ.get("PWR_CLIENT_KEY") or PUBLIC_CLIENT_KEY,
    }
