"""Safe staged download publication shared by the BBC and RugbyPass adapters.

External tools write only inside a temporary directory beside the requested
output. Video is always stream copied; incompatible audio is converted to AAC stereo. Only a probed MKV is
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
        mkv, media = standard_audio(mkv, staging, ffmpeg=ffmpeg, ffprobe=ffprobe,
                                    execute=execute, probe=probe)
        os.link(mkv, destination, follow_symlinks=False)
        return media

def _verified_media(path, *, ffprobe, probe):
    if not path.is_file() or path.is_symlink() or path.stat().st_size <= 0:
        raise ValueError("Expected a regular nonempty staged recording")
    before = path.stat()
    media = probe(path, binary=ffprobe)
    after = path.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("Staged media changed while probing")
    return media, before


def _compatible_audio(track):
    return (track.get("codec") == "aac" and track.get("profile") == "LC"
            and track.get("channels") == 2 and str(track.get("sample_rate")) == "48000")


def standard_audio(source, staging, *, ffmpeg="ffmpeg", ffprobe="ffprobe",
                   execute=subprocess.run, probe=probe_video):
    """Verify and normalize audio in private staging before no-clobber publication.

    Keep all audio tracks, video, subtitles and attachments. Encode only
    nonconforming audio tracks, leaving existing AAC-LC stereo untouched.
    """
    source, staging = pathlib.Path(source), pathlib.Path(staging)
    media, before = _verified_media(source, ffprobe=ffprobe, probe=probe)
    tracks = media["audio_streams"]
    if len(tracks) != media["audio_tracks"]:
        raise ValueError("Inconsistent audio stream inventory")
    convert = [i for i, track in enumerate(tracks) if not _compatible_audio(track)]
    set_default = bool(tracks) and not any(track["default"] for track in tracks)
    if not convert and not set_default:
        return source, media
    target = staging / "standard-audio.mkv"
    command = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-n",
               "-i", str(source), "-map", "0", "-map_metadata", "0",
               "-map_chapters", "0", "-c", "copy"]
    for i in convert:
        command.extend([f"-c:a:{i}", "aac", f"-profile:a:{i}", "aac_low",
                        f"-ac:a:{i}", "2", f"-ar:a:{i}", "48000",
                        f"-b:a:{i}", "192k"])
    if set_default:
        command.extend(["-disposition:a:0", "+default"])
    command.append(str(target))
    run_checked(command, execute=execute, capture_diagnostics=True)
    result, _ = _verified_media(target, ffprobe=ffprobe, probe=probe)
    after = source.stat()
    if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino, after.st_size, after.st_mtime_ns):
        raise ValueError("Original staged media changed during audio conversion")
    output_tracks = result["audio_streams"]
    if (len(output_tracks) != len(tracks) or result["audio_tracks"] != len(tracks)
            or not all(_compatible_audio(track) for track in output_tracks)
            or not any(track["default"] for track in output_tracks)
            or any(media["video"].get(key) != result["video"].get(key)
                   for key in ("codec", "width", "height"))
            or abs(result["duration_seconds"] - media["duration_seconds"]) > 2):
        raise ValueError("Audio conversion output failed media verification")
    return target, result
