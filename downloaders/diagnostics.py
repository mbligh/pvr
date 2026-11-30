"""Public-safe diagnostic categories; never return raw provider output."""
import re


def http_gone(error):
    return bool(re.search(r"(?:http(?: error| status)?[: ]+|status code[: ]+)410\b",
                          str(error or "").lower()))


def failure_reason(error):
    text = str(error or "").lower()
    if http_gone(text):
        return "recording_unavailable"
    # Search the entire tool output, not just the final generic failure line.
    rules = (
        ("no_space_left_on_device", r"no space left on device|disk full|disk quota exceeded|errno\s*28\b|insufficient (?:free |disk )?space"),
        ("permission_denied", r"permission denied|read-only file system|errno\s*13\b"),
        ("authentication_failed", r"authentication failed|login required|not logged in|sign in to confirm|unauthorized|http(?: error| status)?[: ]+401\b"),
        ("http_403", r"(?:http(?: error| status)?[: ]+|status code[: ]+)403\b"),
        ("http_404", r"(?:http(?: error| status)?[: ]+|status code[: ]+)404\b"),
        ("http_429", r"(?:http(?: error| status)?[: ]+|status code[: ]+)429\b"),
        ("timeout", r"timeout|timed out"),
        ("recording_unavailable", r"not available|no matching programmes|video unavailable|programme unavailable|recording unavailable"),
        ("extractor_failed", r"unable to extract|extractor failed|extractor error"),
        ("conversion_failed", r"conversion failed|postprocessing|ffmpeg failed|error muxing|error while writing trailer"),
        ("verification_failed", r"ffprobe|verification|no video|empty recording|did not produce"),
        ("network_error", r"connection refused|connection reset|network is unreachable|temporary failure in name resolution|could not resolve|network error"),
        ("write_failed", r"curl failed \(exit 23\)|failed writing|unable to write|write error|input/output error"),
        ("download_tool_failed", r"get_iplayer failed|rugbypass failed|yt-dlp failed|curl failed"),
    )
    for reason, pattern in rules:
        if text == reason or reason.replace("_", " ") in text or re.search(pattern, text):
            return reason
    return "download_failed"
