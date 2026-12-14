"""Safe staged download publication shared by the BBC and RugbyPass adapters.

External tools write only inside a temporary directory beside the requested
output. Remuxing uses stream copy (no transcoding). Only a probed MKV is
published using atomic no-overwrite hard-link semantics.
"""
import os
import pathlib
import re
import shlex
import subprocess
import tempfile
from urllib.parse import unquote_plus, urlsplit, urlunsplit

from inventory.scan import probe_video
from downloaders.diagnostics import failure_reason, http_gone


def destination_path(destination):
    destination = pathlib.Path(destination)
    if not destination.is_absolute() or destination.suffix.lower() != ".mkv":
        raise ValueError("Destination must be an absolute .mkv filename")
    if os.path.lexists(destination):
        raise FileExistsError(f"Destination already exists: {destination}")
    if not destination.parent.is_dir():
        raise ValueError(f"Destination directory does not exist: {destination.parent}")
    return destination


_SENSITIVE_PARAMETER = re.compile(
    r"(?:^|[-_])(?:auth|authorization|token|sig|signature|password|passwd|"
    r"secret|credential|policy|key|jwt|hdnea|hdnts|hmac|session|cookie)"
    r"(?:$|[-_])|^(?:apikey|accesskey|accesstoken|authtoken|keypairid|"
    r"key-pair-id|x-amz-.*|x-goog-.*)$", re.IGNORECASE)


def _redact_url(match):
    url = match.group()
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[malformed URL redacted]"
    netloc = parts.netloc
    if "@" in netloc:
        netloc = "[redacted]@" + netloc.rsplit("@", 1)[1]

    def redact_parameters(value):
        fields = []
        for field in value.split("&"):
            key, separator, _ = field.partition("=")
            if separator and _SENSITIVE_PARAMETER.search(unquote_plus(key)):
                field = key + "=[redacted]"
            fields.append(field)
        return "&".join(fields)

    return urlunsplit((parts.scheme, netloc, parts.path,
                       redact_parameters(parts.query),
                       redact_parameters(parts.fragment)))


def _diagnostic_output(value):
    """Keep ordinary URLs; redact known credential fields and URL userinfo."""
    value = re.sub(r"(?im)^.*?(?<![\w/?&])(?:authorization|cookie|set-cookie|password|"
                   r"token|signature|secret|credential|api[-_ ]?key)\s*:\s*.*$",
                   "[sensitive line redacted]", value or "")
    value = re.sub(r"https?://[^\s<>\"']+", _redact_url, value,
                   flags=re.IGNORECASE)
    # Preserve the end, where the tool usually reports the fatal error.
    return ("[earlier output truncated]\n" + value[-16000:]
            if len(value) > 16000 else value)


def run_checked(command, *, execute=subprocess.run, capture_diagnostics=False):
    """No command shell. Avoid leaking sensitive signed URLs in exceptions."""
    result = execute(command, capture_output=True, text=True, check=False)
    if result.returncode:
        # Both streams may contain useful diagnostics, but also signed URLs.
        # Only cascade an allowlisted category, never arbitrary output.
        raw = (result.stderr or "") + "\n" + (result.stdout or "")
        reason = "http_410" if http_gone(raw) else failure_reason(raw)
        detail = reason.replace("_", " ") if reason != "download_failed" else (
            "see job tool_diagnostics" if capture_diagnostics else
            "inspect the original tool directly for details")
        error = RuntimeError(
            f"{pathlib.Path(command[0]).name} failed (exit {result.returncode}); {detail}")
        if capture_diagnostics:
            error.tool_diagnostics = {
                "command": shlex.join(command),
                "returncode": result.returncode,
                "stderr": _diagnostic_output(result.stderr),
                "stdout": _diagnostic_output(result.stdout),
            }
        raise error
    return result


def publish_remuxed(destination, *, produce, ffmpeg="ffmpeg", ffprobe="ffprobe",
                    execute=subprocess.run, probe=probe_video):
    """Produce an MP4 in staging, remux to MKV, verify, then no-clobber publish."""
    destination = destination_path(destination)
    with tempfile.TemporaryDirectory(prefix=".pvr-download-", dir=destination.parent) as directory:
        staging = pathlib.Path(directory)
        recording = produce(staging)
        recording = pathlib.Path(recording)
        if (recording.parent != staging or recording.suffix.lower() != ".mp4" or
                recording.is_symlink() or not recording.is_file() or
                recording.stat().st_size == 0):
            raise ValueError("Downloader did not create exactly one staged MP4")
        mkv = staging / "verified.mkv"
        run_checked([ffmpeg, "-hide_banner", "-loglevel", "error",
                     "-nostdin", "-n", "-i", str(recording),
                     "-map", "0:v:0", "-map", "0:a?",
                     "-c", "copy", "-f", "matroska", str(mkv)], execute=execute)
        if not mkv.is_file() or mkv.is_symlink() or mkv.stat().st_size <= 0:
            raise ValueError("Remux did not produce a nonempty MKV")
        original = mkv.stat()
        media = probe(mkv, binary=ffprobe)
        checked = mkv.stat()
        if (original.st_ino, original.st_size, original.st_mtime_ns) != (
                checked.st_ino, checked.st_size, checked.st_mtime_ns):
            raise ValueError("Staged recording changed while probing")
        os.link(mkv, destination, follow_symlinks=False)
        return media
