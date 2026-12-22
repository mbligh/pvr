"""Strictly better rugby recordings may replace a verified canonical MKV.

The worker owns the episode lock. Hidden recovery files block further swaps
until reconciled; they deliberately do not have a video extension.
"""
import datetime as dt
import os
from pathlib import Path
import uuid

from filing.publish import (_copy_and_publish, ensure_unchanged, prepare_directory,
                            stat_identity, canonical_paths, validate_nfo)
from inventory.scan import probe_video
from selection.quality import evaluate_file, prefer_bbc, rugby_rank, REDOWNLOAD_PREFIX
from selection.f1_files import minimum_duration
from selection.f1_releases import classification


def recovery_paths(target):
    target = Path(target)
    return tuple(target.with_name("." + target.name + ".pvr-upgrade-" + suffix)
                 for suffix in ("original", "stage"))


def verified_incumbent(record):
    quality = evaluate_file(record)
    return quality["eligible"] or quality.get("reason") in ("below_720p", "under_one_hour")


def plan_upgrade(base, target, nfo, records, releases, recent_jobs, incoming_root,
                 max_candidates, *, validate_release, incoming_path, source_order,
                 redownload=False, sources=()):
    target, nfo, incoming_root = Path(target), Path(nfo), Path(incoming_root)
    def skip(reason):
        return dict(base, action="skip", reason=reason, destination=str(target))
    if any(os.path.lexists(p) for p in recovery_paths(target)):
        return skip("upgrade_requires_reconciliation")
    incumbent = next((r for r in records if r.get("path") == str(target)
                      and r.get("file_state") != "moved"), None)
    if not incumbent or not nfo.is_file() or nfo.is_symlink():
        return skip("canonical_destination_exists")
    if target.parent.is_symlink() or target.parent.parent.is_symlink():
        return skip("unsafe_upgrade_directory")
    if any(r.get("file_state") != "moved" and r.get("path") != str(target)
           and isinstance(r.get("path"), str) and Path(r["path"]).is_file()
           and not Path(r["path"]).is_relative_to(incoming_root) for r in records):
        return skip("ambiguous_published_recordings")
    if not verified_incumbent(incumbent):
        return skip("unverified_incumbent")
    if redownload:
        # Prefer the original release, or a unique current release of the
        # same provider (e.g. a replacement RugbyPass VOD). Do not silently
        # switch providers unless the operator selected another one.
        eligible = [r for r in releases if validate_release(r) is not None
                    and not any(isinstance(duration, (float, int)) and duration < 3600
                                for duration in (r.get("duration"),
                                    (r.get("metadata") or {}).get("duration")))]
        uri = incumbent.get("release_uri")
        provider = uri.split(":", 1)[0] if isinstance(uri, str) else None
        if provider in sources:
            eligible = [r for r in eligible if r["source"] == provider]
        exact = [r for r in eligible if r["_id"] == uri]
        if exact:
            eligible = exact
        if not eligible:
            return skip("no_available_redownload_release")
        if len(eligible) != 1:
            return dict(skip("ambiguous_redownload_release"),
                        sources=sorted(r["_id"] for r in eligible))
        release = eligible[0]
        path = incoming_root / (REDOWNLOAD_PREFIX + uuid.uuid4().hex + ".mkv")
        if os.path.lexists(path) or any(r.get("path") == str(path) for r in records):
            return skip("redownload_destination_exists")
        return dict(base, action="redownload", destination=str(target),
                    incumbent_file_id=incumbent["_id"],
                    incumbent_identity=list(stat_identity(target)),
                    incumbent_quality=evaluate_file(incumbent), candidate_file_ids=[],
                    downloads=[dict(source_uri=release["_id"], incoming=str(path))])
    if max_candidates < 2:
        return skip("upgrade_candidate_budget")
    seen = {r.get("release_uri") for r in records}
    seen.update(incumbent.get("upgrade_seen_uris") or [])
    local = sorted((r for r in records if r.get("file_state") != "moved"
                    and not r.get("upgrade_compared_at")
                    and isinstance(r.get("path"), str)
                    and Path(r["path"]).parent == incoming_root
                    and Path(r["path"]).suffix == ".mkv"
                    and evaluate_file(r)["eligible"]), key=lambda r: r["_id"])[:max_candidates-1]
    downloads = []
    for release in sorted(releases, key=lambda r: (source_order[r["source"]], r["_id"])):
        uri = release["_id"]
        if uri in seen or uri in recent_jobs or validate_release(release) is None:
            continue
        duration = release.get("duration") or (release.get("metadata") or {}).get("duration")
        if isinstance(duration, (float, int)) and duration < 3600:
            continue
        path = incoming_path(incoming_root, release)
        if os.path.lexists(path) or any(r.get("path") == str(path) for r in records):
            continue
        if len(local) + len(downloads) >= max_candidates-1:
            break
        downloads.append(dict(source_uri=uri, incoming=str(path)))
    if not local and not downloads:
        return skip("no_uncompared_upgrade")
    return dict(base, action="upgrade", destination=str(target),
                incumbent_file_id=incumbent["_id"], incumbent_quality=evaluate_file(incumbent),
                candidate_file_ids=[r["_id"] for r in local], downloads=downloads)


def _condition(record):
    return {"_id": record["_id"], "episode_id": record["episode_id"],
            "size_bytes": record["size_bytes"], "mtime_ns": record.get("mtime_ns"),
            "file_state": {"$ne": "moved"}}


def _mark_compared(db, record, now, result):
    changed = db.files.update_one(_condition(record), {"$set": {
        "upgrade_compared_at": now, "upgrade_comparison": result}})
    if changed.matched_count != 1:
        raise ValueError("Candidate inventory changed during comparison")


def compare_and_upgrade(db, row, *, hostname, sports_root, incoming_root,
                        ffprobe="ffprobe", probe=probe_video):
    """Compare only planned files; explicit redownloads bypass relative ranking."""
    eid = row["episode_id"]
    episode = db.episodes.find_one({"_id": eid})
    if not episode:
        raise ValueError("Missing canonical episode")
    validate_nfo(episode)
    target, nfo = canonical_paths(episode, sports_root)
    if str(target) != row["destination"] or not nfo.is_file() or nfo.is_symlink():
        raise ValueError("Canonical upgrade target changed")
    prepare_directory(target, sports_root)
    backup, stage = recovery_paths(target)
    if any(os.path.lexists(p) for p in (backup, stage)):
        raise ValueError("Upgrade recovery files exist; reconciliation required")
    ids = [row["incumbent_file_id"], *row["candidate_file_ids"],
           *[f'{hostname}:{c["incoming"]}' for c in row["downloads"]]]
    records = {r["_id"]: r for r in db.files.find(
        {"_id": {"$in": ids}, "episode_id": eid, "host": hostname})}
    if any(i not in records for i in ids):
        raise ValueError("Upgrade candidate missing from inventory")
    old = records[ids[0]]
    f1 = episode.get("series_id") == "Formula_1"
    redownload = row.get("action") == "redownload"
    if redownload and (f1 or len(row["downloads"]) != 1 or row["candidate_file_ids"]):
        raise ValueError("Redownload requires one fresh rugby candidate")
    # Commentary is authoritative only when linked to an indexed release.
    uris = [r["release_uri"] for r in records.values() if r.get("release_uri")]
    releases = {r["_id"]: r for r in db.releases.find({
        "_id": {"$in": uris}, "episode_id": eid, "source": "reddit-teletz"
    })} if f1 and uris else {}
    def evaluate(record):
        if not f1:
            return evaluate_file(record, allow_redownload=redownload)
        result = evaluate_file(record, min_duration_seconds=minimum_duration(episode))
        release = releases.get(record.get("release_uri"))
        result["preference"] = classification(release["metadata"]) if (
            release and isinstance(release.get("metadata"), dict)) else 4
        return result

    def score(item):
        if f1:
            # Strict commentary improvement only. Same tier is never an upgrade.
            return -item["preference"] if item["eligible"] and item["preference"] < 4 else -5
        return rugby_rank(item, bbc_available=bbc_available)

    old_quality = evaluate(old)
    if (old.get("path") != str(target) or
            (f1 and (not old_quality["eligible"] or old_quality["preference"] == 4)) or
            (not f1 and not verified_incumbent(old))):
        raise ValueError("Incumbent cannot be verified")
    old_identity = stat_identity(target)
    if redownload and list(old_identity) != row.get("incumbent_identity"):
        raise ValueError("Original recording changed since redownload was planned")
    candidates = [records[i] for i in dict.fromkeys(ids[1:])]
    for r in candidates:
        if (Path(r["path"]).parent != Path(incoming_root) or
                Path(r["path"]).suffix != ".mkv" or r.get("file_state") == "moved"):
            raise ValueError("Unsafe upgrade candidate")
    if redownload and (candidates[0]["path"] != row["downloads"][0]["incoming"]
                       or not Path(candidates[0]["path"]).name.startswith(REDOWNLOAD_PREFIX)
                       or candidates[0].get("release_uri") != row["downloads"][0]["source_uri"]):
        raise ValueError("Redownload candidate does not match the fresh download")
    measured = [(r, evaluate(r)) for r in candidates]
    if redownload and (not measured[0][1]["eligible"]
                       or not (candidates[0].get("media") or {}).get("audio_tracks", 0)):
        raise ValueError("Redownload must be eligible and contain an audio track; original kept")
    if any(q.get("reason") in ("not_found", "inventory_changed", "not_regular_video")
           for _, q in measured):
        raise ValueError("Candidate changed; re-inventory before comparison")
    bbc_available = not f1 and not redownload and prefer_bbc([old_quality, *(q for _, q in measured)])
    winner, quality = max(measured, key=lambda pair: score(pair[1]))
    now = dt.datetime.now(dt.timezone.utc)
    job_id = uuid.uuid4().hex
    db.jobs.insert_one({"_id": job_id, "type": "upgrade", "status": "running",
        "episode_id": eid, "host": hostname, "started_at": now, "incumbent": old,
        "comparisons": [{"file_id": r["_id"], "release_uri": r.get("release_uri"),
                         "quality": q} for r, q in measured],
        "backup": str(backup), "stage": str(stage), "candidate": winner["_id"],
        "redownload": redownload})
    try:
        if not redownload and score(quality) <= score(old_quality):
            for r in candidates:
                _mark_compared(db, r, now, "not_better")
            outcome = "not_better"
        else:
            source = Path(winner["path"])
            source_identity = stat_identity(source)
            ensure_unchanged(target, old_identity)
            _copy_and_publish(source, stage, source_identity)
            media = probe(stage, binary=ffprobe)
            staged = stat_identity(stage)
            staged_quality = evaluate({"path": str(stage), "size_bytes": staged[2],
                                       "mtime_ns": staged[3], "media": media,
                                       "release_uri": winner.get("release_uri")})
            if (not staged_quality["eligible"] or score(staged_quality) != score(quality)
                    or (not redownload and score(staged_quality) <= score(old_quality))
                    or (redownload and not media.get("audio_tracks", 0))):
                raise ValueError("Staged upgrade quality differs from inventory")
            _copy_and_publish(target, backup, old_identity)
            ensure_unchanged(target, old_identity)
            ensure_unchanged(source, source_identity)
            os.replace(stage, target)
            installed = stat_identity(target)
            new = dict(old)
            seen = set(old.get("upgrade_seen_uris") or [])
            seen.update(r.get("release_uri") for r in [old, *candidates] if r.get("release_uri"))
            new.update(media=media, size_bytes=installed[2], mtime_ns=installed[3],
                       release_uri=winner.get("release_uri"), previous_file_id=winner["_id"],
                       last_seen=now, upgraded_at=now, upgrade_job_id=job_id,
                       upgrade_seen_uris=sorted(seen))
            changed = db.files.replace_one(_condition(old), new)
            if changed.matched_count != 1:
                raise ValueError("Incumbent inventory changed; retained recovery copies")
            changed = db.files.update_one(_condition(winner), {"$set": {
                "file_state": "moved", "moved_to": old["_id"], "moved_at": now,
                "upgrade_compared_at": now, "upgrade_comparison": "selected"}})
            if changed.matched_count != 1:
                raise ValueError("Winner inventory changed; retained recovery copies")
            for r in candidates:
                if r["_id"] != winner["_id"]:
                    _mark_compared(db, r, now, "not_better")
            outcome = "redownloaded" if redownload else "upgraded"
        changed = db.jobs.update_one({"_id": job_id}, {"$set": {
            "status": "succeeded", "result": outcome,
            "finished_at": dt.datetime.now(dt.timezone.utc)}})
        if changed.matched_count != 1:
            raise ValueError("Upgrade job commit not acknowledged")
        if outcome in ("upgraded", "redownloaded"):
            ensure_unchanged(source, source_identity)
            source.unlink()
            backup.unlink()
        return {"status": outcome, "job_id": job_id}
    except Exception as exc:
        # Never remove recovery files or source after an ambiguous write.
        try:
            db.jobs.update_one({"_id": job_id}, {"$set": {
                "status": "failed", "error": str(exc)[:1000],
                "requires_reconciliation": any(os.path.lexists(p) for p in (backup, stage)),
                "finished_at": dt.datetime.now(dt.timezone.utc)}})
        except Exception:
            pass
        raise
