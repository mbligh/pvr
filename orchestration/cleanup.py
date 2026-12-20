"""Conservative reclamation of redundant, inventoried PVR downloads.

Run after the library inventory refresh. Never touch unknown recordings,
resumable TransferNow partials, library files, or upgrade recovery copies.
"""
import contextlib
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import socket
import stat
import sys

from filing.publish import canonical_paths, stat_identity, ensure_unchanged
from filing.upgrade import recovery_paths
from orchestration.locks import DOWNLOAD_SITES, LockBusy, episode_lock, site_lock
from selection.f1_files import minimum_duration
from selection.quality import evaluate_file, prefer_bbc, rugby_rank


def unchanged(record, path):
    """Require the exact recorded size and mtime, and a regular file."""
    if (record.get("path") != str(path) or record.get("file_state") == "moved"
            or record.get("mtime_ns") is None):
        return False
    try:
        st = path.lstat()
    except OSError:
        return False
    return (stat.S_ISREG(st.st_mode) and st.st_size > 0
            and st.st_size == record.get("size_bytes")
            and st.st_mtime_ns == record["mtime_ns"])


def reclaim(db, *, sports_root, incoming_root, hostname=None, apply=False,
            series_ids=None, stream=sys.stderr, now=None):
    """Remove only redundant PVR candidates; keep history and release IDs."""
    root = Path(incoming_root)
    sports = Path(sports_root)
    hostname = hostname or socket.gethostname()
    now = now or dt.datetime.now(dt.timezone.utc)
    totals = dict(files=0, bytes=0, staging=0, errors=0)
    if not root.is_absolute() or not root.is_dir() or not sports.is_absolute():
        raise ValueError("Cleanup requires existing absolute incoming and sports roots")
    query = {"host": hostname, "file_state": {"$ne": "moved"},
             "release_uri": {"$exists": True}}
    if series_ids is not None:
        query["series_id"] = {"$in": list(series_ids)}
    for record in db.files.find(query):
        value = record.get("path")
        if not isinstance(value, str):
            continue
        path = Path(value)
        if (path.parent != root or not path.name.startswith("pvr-")
                or path.suffix != ".mkv" or not unchanged(record, path)):
            continue
        eid = record.get("episode_id")
        uri = record.get("release_uri")
        if not isinstance(eid, str) or not isinstance(uri, str):
            continue
        site = uri.split(":", 1)[0]
        if site == "reddit-teletz":
            site = "transfernow"
        if site not in DOWNLOAD_SITES:
            continue
        try:
            with contextlib.ExitStack() as stack:
                if apply:
                    # Same lock ordering as acquisition (episode, then provider).
                    stack.enter_context(episode_lock(root, eid))
                    stack.enter_context(site_lock(root, "download", site))
                # Refresh records only after obtaining both reservations.
                candidate = db.files.find_one({"_id": record["_id"], "host": hostname,
                                               "episode_id": eid})
                ep = db.episodes.find_one({"_id": eid})
                if (not candidate or not ep or candidate.get("release_uri") != uri
                        or not unchanged(candidate, path)):
                    continue
                try:
                    target, nfo = canonical_paths(ep, sports)
                except ValueError:
                    continue
                if (target == path or target.parent.is_symlink()
                        or target.parent.parent.is_symlink()
                        or nfo.is_symlink() or not nfo.is_file()
                        or any(os.path.lexists(p) for p in recovery_paths(target))):
                    continue
                if db.jobs.find_one({"host": hostname, "episode_id": eid,
                                     "type": {"$in": ["upgrade", "filing"]},
                                     "$or": [{"status": "running"},
                                             {"requires_reconciliation": True}]}):
                    continue
                installed = db.files.find_one({"_id": f"{hostname}:{target}",
                                               "host": hostname, "episode_id": eid})
                if not installed or not unchanged(installed, target):
                    continue
                if ep.get("series_id") == "Formula_1":
                    # F1 commentary preference differs from rugby's FPS/size.
                    # Only delete explicitly rejected, successfully compared files.
                    if (candidate.get("upgrade_comparison") != "not_better"
                            or not candidate.get("upgrade_compared_at")):
                        continue
                    if not db.jobs.find_one({"type": "upgrade", "status": "succeeded",
                                             "host": hostname, "episode_id": eid,
                                             "comparisons.file_id": candidate["_id"],
                                             "started_at": {"$lte": candidate["upgrade_compared_at"]},
                                             "finished_at": {"$gte": candidate["upgrade_compared_at"]}}):
                        continue
                    if not evaluate_file(installed, min_duration_seconds=minimum_duration(ep))["eligible"]:
                        continue
                else:
                    current = evaluate_file(installed)
                    other = evaluate_file(candidate)
                    # Never remove a potentially better, unverified or unknown
                    # recording. Explicitly rejected ineligible candidates are
                    # retained as well, for conservative recovery.
                    bbc_available = prefer_bbc([current, other])
                    if (not current["eligible"] or not other["eligible"]
                            or rugby_rank(other, bbc_available=bbc_available)
                            > rugby_rank(current, bbc_available=bbc_available)):
                        continue
                original = stat_identity(path)
                kept = stat_identity(target)
                if (original[2:] != (candidate["size_bytes"], candidate["mtime_ns"])
                        or kept[2:] != (installed["size_bytes"], installed["mtime_ns"])):
                    continue
                if apply:
                    ensure_unchanged(target, kept)
                    ensure_unchanged(path, original)
                    path.unlink()
                    # Keep the historical release link so acquisition will not
                    # repeatedly download this same discarded candidate.
                    db.files.update_one({"_id": candidate["_id"],
                                         "size_bytes": candidate["size_bytes"],
                                         "mtime_ns": candidate["mtime_ns"]},
                                        {"$set": {"cleanup_at": now,
                                                  "cleanup_reason": "redundant_recording",
                                                  "cleanup_kept_file_id": installed["_id"]}})
                totals["files"] += 1
                totals["bytes"] += original[2]
                print(json.dumps({"type": "incoming_cleanup", "mode": "apply" if apply else "preview",
                                  "path": str(path), "kept": str(target),
                                  "bytes": original[2]}, sort_keys=True), file=stream)
        except LockBusy:
            continue
        except (OSError, ValueError) as exc:
            totals["errors"] += 1
            print(f"Incoming cleanup skipped {path.name}: {exc}", file=stream)

    # The temporary-directory adapters normally remove these on exit.
    # Only old orphan directories (seven days) are eligible; retain resumable
    # TransferNow directories and all lock files. Acquire every provider lock
    # so no supported downloader can be writing a staging directory.
    try:
        with contextlib.ExitStack() as stack:
            if apply:
                for site in sorted(DOWNLOAD_SITES):
                    stack.enter_context(site_lock(root, "download", site))
            cutoff = now.timestamp() - 7 * 86400
            for path in root.glob(".pvr-download-*"):
                # tempfile.TemporaryDirectory creates exactly eight random
                # characters, unlike the persistent provider lock filenames.
                suffix = path.name.removeprefix(".pvr-download-")
                if len(suffix) != 8 or not all(c in "abcdefghijklmnopqrstuvwxyz0123456789_" for c in suffix):
                    continue
                try:
                    st = path.lstat()
                    if not stat.S_ISDIR(st.st_mode) or st.st_mtime >= cutoff:
                        continue
                    if any(p.lstat().st_mtime >= cutoff for p in path.rglob("*")):
                        continue
                    if apply:
                        shutil.rmtree(path)
                    totals["staging"] += 1
                    print(json.dumps({"type": "orphan_staging_cleanup",
                                      "mode": "apply" if apply else "preview",
                                      "path": str(path)}, sort_keys=True), file=stream)
                except OSError as exc:
                    totals["errors"] += 1
                    print(f"Incoming staging cleanup skipped {path.name}: {exc}", file=stream)
    except LockBusy:
        pass
    print(json.dumps(dict(totals, type="incoming_cleanup_summary",
                          mode="apply" if apply else "preview"), sort_keys=True), file=stream)
    return totals
