# PVR rugby source refresh and missing-recording acquisition

Three one-shot commands separate rugby discovery and acquisition:

- **refresh_releases** discovers BBC iPlayer, YouTube PWR and RugbyPass
  and Rugby24 releases, validates their IDs, indexes them in Atlas, and links recordings
  to already scheduled fixtures. Preview makes no writes; --apply imports
  and matches. It never downloads media.
- **acquire_rugby** uses only releases *already linked in Atlas*, evaluates
  available recordings, downloads at most --max-candidates per due episode,
  and publishes the quality winner with the canonical NFO. It never calls
  provider discovery or release indexers. Preview is the default.
- **run_rugby** orchestrates both. On --apply it checks Atlas's
  per-source polling schedule (age-based backoff and daily fallback),
  runs refresh_releases --apply for due sources, then attempts
  bounded acquisition. Discovery errors are isolated by source or Rugby24
  category: the remaining checks run, then acquisition uses existing Atlas
  links (including those from a failed refresh's provider). The runner logs
  each failure, preserves retry cooldowns, and exits nonzero after acquisition
  if any discovery failed. An acquisition error takes precedence over the
  discovery exit status. Valid empty scans count as successful checks. Without --apply it
  previews poll decisions and indexed acquisition candidates.
  --skip-discovery bypasses refresh even on --apply.

Command pairing: run_rugby/run_f1 for discovery and acquisition,
acquire_rugby/acquire_f1 for previously indexed releases, and
import_rugby/import_f1 for official fixture schedules. The runners
do not update fixture schedules. See [POLLING.md](POLLING.md) for the
source registry and full polling policy.

Both acquire workers accept --season (alias --year), --round, --episode,
--limit, --min-age-hours, --retry-after-hours, --sports-root, --incoming-root,
--host, --ffmpeg, --ffprobe, --show-skipped, --database, and mutually
exclusive --apply/--dry-run. Rugby-specific acquisition options include
--series, --source and --max-candidates. Discovery pagination options
(--youtube-limit, --bbc-pages, --rugbypass-pages) now belong to
run_rugby or refresh_releases, not acquire_rugby.

**Cron migration:** Existing commands of the form
`./acquire_rugby --refresh --apply` must become
`./run_rugby --apply`. The --refresh flag is no longer
accepted by acquire_rugby. No crontab changes are performed automatically.

Acquisition defaults to `--min-age-hours 0`: no added wait after kickoff
for an already indexed rugby release. The runner's discovery eligibility
continues to use expected fixture completion. The optional explicit
minimum age and retry cooldown remain available.

## Getting started on slagg

```sh
cd ~/pvr
git pull

# Inspect provider catalogue sizes without modifying Atlas:
python3 refresh_releases --rugby24-category all

# Refresh the Atlas source catalogue and link unambiguous matches:
python3 refresh_releases --rugby24-category all --apply

# Preview acquisition (may show several source downloads for one episode):
./acquire_rugby --limit 3

# Run a bounded single-episode trial across available sources:
./acquire_rugby --limit 1 --apply
```

To combine due discovery, matching and acquisition in one invocation:

```sh
./run_rugby --limit 1 --apply
```

To preview from currently indexed releases:

```sh
./run_rugby --limit 3
```

Like run_f1, this preview **does not discover new recordings**. To
inspect a plan using newly discovered sources, first run
`./refresh_releases --rugby24-category all --apply`, then preview
`./acquire_rugby`.
For apply against previously indexed releases only, use
`./run_rugby --skip-discovery --apply` or
`./acquire_rugby --apply`.

Unscoped `run_rugby` acquires from one global newest-first fixture queue,
not one competition at a time: a single `--limit` is applied across all
eligible series. `acquire_rugby --all-series` exposes the same planner
without discovery. With or without `--season`, newest scheduled kickoffs
are processed first (ties use stable episode IDs). `--series` still narrows
to one competition when requested.


Continue the historical **YouTube-only** backfill without involving new
providers:

```sh
./acquire_rugby --season 2025 --source youtube --limit 10 --apply
```

`--source` is repeatable, e.g. `--source bbc --source youtube`. The
acquisition worker filters already indexed sources; run_rugby applies the
same selected sources during its refresh.

## RugbyPass: internationals and Nations Championship

The same safe PWR worker now supports `--series` for the three other
**already-numbered** Atlas rugby fixture series, plus the separately
registered `Rugby_Womens_WXV` series. For these non-PWR series,
the supported source is **RugbyPass only**; BBC and YouTube remain
PWR-specific until their international catalogue and matching rules
are established.

```sh
cd ~/pvr
git pull

# Preview matches already found in RugbyPass's Atlas catalogue:
python3 match_rugbypass --verbose

# Link only unambiguous full-match replays to existing numbered fixtures:
python3 match_rugbypass --apply

# Inspect missing men's internationals and Nations Championship recordings:
./acquire_rugby --series Rugby_Mens_Intl --limit 5
./acquire_rugby --series Rugby_Mens_Nations --limit 5

# Inspect women's internationals:
./acquire_rugby --series Rugby_Womens_Intl --limit 5

# WXV has its own scheduler fixture identities after import_rugby is applied:
./acquire_rugby --series Rugby_Womens_WXV --limit 5

# Safely trial exactly one Nations Championship RugbyPass recording:
./acquire_rugby --series Rugby_Mens_Nations --limit 1 --apply

# Later: refresh RugbyPass listings, match and acquire in one bounded run:
./run_rugby --series Rugby_Womens_Intl --limit 1 --apply
```

These commands use the existing `pvr.episodes` IDs, numbered
`Season_YYYY` directories and stored NFO XML, and apply the same
>=720p, >=1h, prefer >=47fps, otherwise largest-file rule.
A canonical recording is never replaced and lower-ranked incoming
recordings are retained. The RugbyPass adapter reuses
`~/tools/video/rugbypass` and its existing local login profile.

**Nations Championship routing:** These matches also appear in the men's
international calendar, but an explicitly labelled `Nations Championship`
RugbyPass recording links only to `Rugby_Mens_Nations`; it is not acquired
a second time into `Rugby_Mens_Intl`. This prevents duplicate videos
between those two libraries.

**WXV directory separation:** The updated scheduler partitions
already-accepted WXV fixtures from the women's-international series,
creates distinct `Rugby_Womens_WXV` IDs and week-based round numbering,
and keeps the original WXV records as superseded history. This takes
effect after `import_rugby --apply` is run on slagg with the new code. The
RugbyPass matcher then links replays to WXV's dedicated series. No
existing media recordings are automatically moved or overwritten.

**Unnumbered fixtures and ambiguity:** At the time of this change, Atlas
has 110 numbered men's internationals, 44 numbered women's internationals
and 12 numbered Nations Championship fixtures. Other Nations fixtures
lack canonical episode numbers/NFOs and are excluded until metadata is
updated. Duplicate national fixtures whose teams/dates overlap within
the replay matching window are marked ambiguous, not guessed. See
[MATCHING.md](MATCHING.md).

For PWR, the default command without `--series` continues to use BBC,
YouTube and RugbyPass together. Source selection for the international
series is restricted to RugbyPass: using `--source youtube` or
`--source bbc` with one of these series is deliberately an error.

## Rugby24 Champions Cup

The existing Rugby24 OK.ru embed downloader now also accepts matched
`Rugby_Mens_Championship` fixtures. The indexer scans the supported Rugby24
Premiership and Champions Cup category pages by default, while matchers
keep Premiership Rugby Cup replays distinct from European Champions Cup.
As always, downloads are preview-only unless `--apply` is supplied.

```sh
./refresh_releases --source rugby24 --rugby24-category championship --rugby24-pages 2 --apply
./match_championship                   # inspect linked/ambiguous fixtures
./acquire_rugby --series Rugby_Mens_Championship --limit 10
./run_rugby --series Rugby_Mens_Championship --apply --limit 1
```

Downloads are staged and verified with ffprobe, then filed under
`/data/sports/Rugby_Mens_Championship/Season_YYYY/` with the
existing EPCR NFO. Existing published files are never overwritten.

## Complete selection policy

For each scheduled, numbered supported rugby fixture older than three hours (configurable),
the worker:

1. Checks the canonical episode NFO/filename from Atlas; skips cancelled
   matches or inconsistent metadata.
2. If there is an existing canonical MKV/NFO, an actual published file
   registered under `/data/sports`, or a previous move that needs
   reconciliation, **does not acquire another version**.
3. Evaluates existing local incoming MKVs using `pvr.files` and actual
   filesystem information. Rejects files smaller than 720p, shorter than
   one hour, with unknown FPS, or whose inventory is stale.
4. Finds the **remaining** finished, matched BBC/YouTube/RugbyPass releases.
   A source URI already inventoried is not downloaded again, even if the
   recording is below minimum quality; untracked source files are not
   overwritten. Known short (<3600s) remote releases are excluded.
5. If more than one provider is available, **downloads all missing
   candidates within `--max-candidates` (default 3)**. Only after those
   downloads does it measure actual duration, FPS, resolution and bytes.
   It cannot reliably rank catalogue-only video quality before download.
6. Applies the established quality rule: >=720p, duration >=3600s;
   largest file among recordings at >=47fps, otherwise largest lower-FPS
   recording. 60fps does not automatically beat 48fps or 50fps. An eligible
   BBC copy overrides YouTube regardless of resolution, frame rate or size;
   other sources compete using the measured quality rule. The override does
   not bypass the minimum eligibility checks.
7. Uses `file_recording` to publish only that selected source, with
   atomic no-clobber MKV and exact canonical NFO.
8. Leaves all unselected recordings in `/data/incoming`; there is no
   automatic deletion or upgrade of already-published files.

For a single missing release, the familiar preview action is
`download_then_file`. For multiple releases it is
`download_candidates_then_file` with an ordered `downloads` array.
`action=file` means an eligible local recording can be published without
downloading anything. The ordering BBC, YouTube, RugbyPass is only a stable
transfer order; the separate BBC-over-YouTube override applies only to
eligible measured recordings.

`--max-candidates` counts the best existing local recording plus all new
remote candidates and is limited to 1..5. If the limit is exceeded the
episode is skipped as `too_many_source_candidates` instead of choosing
arbitrarily or silently ignoring a provider. `--limit` counts episodes,
not individual video downloads: one episode may require up to three
large transfers at the default candidate limit.

## Source adapters

All new downloads, including F1, use the shared staged AAC-LC stereo audio standardization policy in [DOWNLOADING.md](DOWNLOADING.md) before they enter inventory and selection. Video is stream-copied, not transcoded.

- **BBC**: `downloaders/bbc.py` calls `get_iplayer --pid` with an isolated
  per-download profile and an explicit temporary output directory. It asks
  for `fhd,hd` quality and avoids the host's existing `get_iplayer`
  command hooks, PVR history and media filing. The resulting MP4 is remuxed
  to MKV by FFmpeg, then checked by ffprobe. BBC availability can change,
  and downloads may be subject to region and programme restrictions.
- **YouTube**: existing `yt-dlp-sabr` configuration is respected; the
  adapter stages and probes a completed MKV.
- **RugbyPass**: the existing `~/tools/video/rugbypass` tool performs
  authenticated single-VOD downloads to an explicit temporary MP4 with
  `--no-fixture-nfo`; the adapter remuxes and probes it. The existing
  private RugbyPass auth profile must be functional. The source indexer
  reads accessible full-match replays from featured sections; it is not
  a complete historical catalogue.

Both new adapters use one temporary folder next to the requested incoming
MKV. Verified publication uses an atomic no-overwrite hard link. The canonical
library move may involve a verified cross-filesystem copy. They never write
an NFO themselves: the authoritative NFO comes from MongoDB at filing time.

Direct single-source trials (always preview first):

```sh
python3 download_release bbc:m0034hxp --destination /data/incoming/pvr-bbc-m0034hxp.mkv
python3 download_release bbc:m0034hxp --destination /data/incoming/pvr-bbc-m0034hxp.mkv --apply
```

Note: the BBC example is a **previously matched episode that is already
published** on slagg. The default download command will report
`already_owned` and skip it; this is expected. The explicit
`--allow-existing-episode` option would permit an alternative recording
without replacing the published copy.

## Safety and recovery

- **Preview first**; `--apply` is required for Atlas updates and media.
- Provider indexers and physical downloads use **separate per-site flock
  locks**, and each acquisition additionally reserves its episode.
  A hung download cannot block unrelated indexers. See [POLLING.md](POLLING.md)
  for lock names and contention behavior.
- A recent failed or running download prevents immediate provider retries
  for six hours by default (`--retry-after-hours`). Explicitly set the
  value to 0 only after diagnosing a failure.
- If any candidate fails or is unexpectedly skipped during an episode's
  multi-source acquisition, the batch **stops without filing a winner**,
  leaving complete downloaded candidates intact for reconciliation and
  later retry. The CLI reports a failure and returns nonzero.
- Media failing quality checks is retained for investigation, not
  published or deleted. Missing FFprobe information is not guessed.
- Stale/duplicate records, untracked destination files, and partial
  previous moves are hard stops; existing published media is never
  overwritten.
- `pvr.jobs` tracks each provider download and canonical filing, and
  `pvr.files` tracks all local candidates/provenance.

## Scheduling

The command is a **one-shot** cron-compatible worker; no cron job is
installed by the repository. Once manual trials are successful and all
three providers work on slagg, a conservative unattended invocation is:

```cron
*/5 * * * * cd /home/mbligh/pvr && ./run_rugby --limit 2 --apply >> /home/mbligh/pvr-acquire.log 2>&1
```

The sample is not installed or enabled. Only when the source is due,
run_rugby --apply refreshes the BBC brand,
up to 100 YouTube stream entries and up to five RugbyPass catalogue pages
per section by default. Override with `--youtube-limit`,
`--bbc-pages`, `--rugbypass-pages` and `--rugbypass`. Avoid very
frequent full-catalogue refreshes or unbounded historical backfills.

## Not implemented yet

- Acquisition from unrelated TV series, other rugby competitions or Formula 1
  through this rugby worker (Formula 1 has its separate acquisition path).
- Predictive source quality ranking without downloading the media.
- Replacing a published recording with a newly discovered better version.
- Cleaning up lower-ranked incoming recordings.
- Distributed host locking or automatic repair of partial Atlas writes.
- Full historical RugbyPass discovery beyond its featured catalogue.

## Men's Gallagher PREM (Rugby24)

The official `Rugby_Mens_Prem` episodes already exist in Atlas.
Rugby24 full-match articles are indexed separately from fixture imports;
only league games are matched to this series. Premiership Rugby **Cup**
recordings remain unmatched until a distinct cup fixture series exists.
OK.ru embeds are passed directly to `yt-dlp` and verified with `ffprobe`
in a temporary directory before atomic MKV publication.

    ./indexers/rugby24 --category prem --pages 2
    ./refresh_releases --source rugby24 --rugby24-category prem --rugby24-pages 2 --apply
    ./acquire_rugby --series Rugby_Mens_Prem --limit 5
    ./acquire_rugby --series Rugby_Mens_Prem --limit 1 --apply
    ./run_rugby --series Rugby_Mens_Prem --apply

Existing `./run_rugby --apply` cron automatically includes this source,
subject to the global episode limit. No cron changes are required.

## Men's Six Nations (Rugby24)

Rugby24 is an additional source for `Rugby_Mens_6N`, alongside RugbyPass.
The matcher accepts senior men's Six Nations full-match titles with exact
national teams and an unambiguous fixture date within two days. Women's
and age-grade titles are excluded. The existing Rugby24 downloader is reused.

```sh
./indexers/rugby24 --category sixnations --pages 1
./refresh_releases --source rugby24 --rugby24-category sixnations --apply
./match_sixnations
./run_rugby --series Rugby_Mens_6N --source rugby24 --apply
```

## Manually redownload a defective rugby recording

Preview an exact episode (no DB writes or downloads), then add `--apply`:

```sh
./acquire_rugby --series Rugby_Womens_PWR --season 2026 --episode 503 --redownload
./acquire_rugby --series Rugby_Womens_PWR --season 2026 --episode 503 --redownload --apply
```

This mode requires one installed, verified canonical MKV/NFO and one exact season/episode. It downloads a fresh copy from an already-indexed, ready release, preferring the original release or a unique current release from the original provider. Use `--source bbc` (or another supported source) to select a different provider explicitly; ambiguous releases are rejected. Previous downloads, comparisons, cooldowns and terminal download failures do not block a manual attempt; yt-dlp's download archive is also disabled for it. Normal provider and episode locks, source availability, free-space checks and minimum media thresholds remain in force. No existing incoming copy is reused.

The fresh copy must meet the minimum video thresholds and contain an audio stream (not a guarantee of audible sound). It replaces the old recording even if its relative quality is lower. The original is retained until a verified replacement and inventory update succeed; the existing NFO is preserved. Failed fresh copies are excluded from automatic selection, and interrupted swaps retain recovery files for manual reconciliation. The CLI reports `redownloaded` on success.

## Automatic rugby upgrades

The shared acquisition queue prioritizes missing fixtures, then checks installed canonical MKVs (including historical fixtures in the existing 2025+ scope) for previously uncompared indexed releases. The incumbent consumes one candidate slot. Candidates are downloaded and verified using existing provider locks and quality rules, including BBC-over-YouTube; ties keep the original. Previously compared or replaced releases are not automatically reopened by this policy change. Rejected files remain in incoming with comparison metadata so they are not repeatedly downloaded. A hidden same-directory original and staged verified replacement protect the canonical video; the NFO is unchanged. Atlas upgrade jobs record comparisons and original provenance. A failed or interrupted swap retains recovery copies and blocks further upgrades of that episode pending manual reconciliation. Noncanonical, ambiguous or unverified library files are not automatically replaced. F1 uses the shared safe replacement mechanism with commentary preference and its own media thresholds.

### Automatic incoming cleanup and disk headroom

Applied runners sweep after inventory, before discovery/acquisition. Only unchanged PVR-owned incoming MKVs with an unchanged verified canonical MKV/NFO are eligible: rugby candidates must be no better by FPS/size; F1 requires an explicitly rejected completed comparison. Active locks, incomplete upgrade/filing jobs, recovery copies and unknown/unverified files are preserved. Historical release links remain in Atlas, with cleanup metadata. Orphan random temporary staging directories older than seven days are removed only while all provider download locks are held; resumable TransferNow partials are retained. No cleanup in preview mode. New downloads require at least 10 GiB free on their staging filesystem (`PVR_MIN_FREE_GIB`, nonnegative integer, 0 disables). This is not a space reservation and cannot prevent concurrent writers from exhausting the filesystem.

Run `./cleanup_incoming` for a read-only preview, or `./cleanup_incoming --apply` to reclaim eligible files immediately without running discovery or acquisition. The CLI uses the same cleanup rules and locks as the runners.

### Replacement releases and retry classification

For each rugby episode, only the highest numeric matched RugbyPass VOD ID is a remote candidate, including upgrades and discovery demand. Older IDs remain in Atlas for history; do not fall back to them if the replacement is not ready. Other providers remain independent. Download cooldown is per release, not per fixture. A single HTTP 404 is retryable; three consecutive 404 failures spanning at least 12 hours or explicit HTTP 410 Gone suppress automatic retries for that release on this host (including with `--retry-after-hours 0`). A successful manual `download_release` resets the history. Other failures, including authentication, rate limits, disk space and network errors, retain ordinary cooldowns. A new release ID starts with a clean retry history. The worker still does not publish a partial comparison when a planned download fails mid-batch.
