# PVR project

## Requirements

- Discover scheduled rugby (including EPCR Investec Champions Cup and official 2026-onward men's and women's Six Nations) and Formula 1 events, and index recordings from supported providers.
- Match releases to canonical events without mixing competitions, and preserve source metadata. For PWR, use an explicit UK fixture date from the video title ahead of later YouTube upload timestamps when unambiguous.
- Acquire selected media, inspect recordings, and file episodes under the established sports directory structure.
- Discover official PWR full-match recordings from both YouTube channel streams and the curated full-match playlist, deduplicating by video ID and avoiding repeated metadata fetches.
- Store event, release, and file metadata in the MongoDB Atlas `pvr` database.
- Run natively on slagg from scheduler/CLI entry points without Docker or a virtual environment.
- Provide a read-only local dashboard for events, installed recordings, and quality.

## High-level implementation

- Command-line entry points (including `import_rugby`, `run_rugby`, `run_f1` and `pvr_dashboard`) drive workflows.
- Rugby acquisition uses one globally newest-first queue across selected series (even when `--season` is set), with one episode budget and per-episode locking/revalidation; `acquire_rugby --all-series` supports direct acquisition without discovery.
- A successful applied Rugby24 refresh resets only the independently scanned category polling state(s), clearing stale Cloudflare failure cooldowns; previews and failed refreshes never reset them.
- `indexers/`, `matchers/`, `orchestration/`, `schedulers/`, `downloaders/`, `inventory/`, and `filing/` separate discovery, matching, acquisition, inspection, and publishing.
- `schedulers/rugby/mens_six_nations.py` parses the official Six Nations 2026+ men's and women's fixture cards and server-component UTC kickoff metadata, requiring 15 fixtures in five complete rounds. It fetches the current and next season, never before 2026, uses competition-specific URL kickoff fallback for completed report cards in every supported year, preserves previously accepted past kickoffs and legacy ICS fixture UIDs, and excludes results for both separate competition series.
- `dashboard/` implements a standard-library HTTP server at port 8787; it reads Atlas and filesystem state, serves its own static CSS, JavaScript and `favicon.ico`, and does not modify recordings. Series navigation has three separate horizontal rows: Formula 1, men's rugby and women's rugby, with horizontal scrolling within rows on narrow screens.
- Deployment is through pulling the Git repository on slagg and restarting the existing dashboard process; no automatic restart is configured.

- RugbyPass WXV Global Series 2026 full-match replay discovery reads dedicated playlist 37547 in addition to featured homepage carousels, using the shared `mbligh/tools/video/rugbypass` CLI. Individual authenticated VOD-detail requests provide actual publication times for unambiguous matching across repeat fixtures; playlist listing alone does not provide dates. The playlist discovery currently covers its first 20 entries. Both repos must be pulled on slagg before applied WXV acquisition.
Detailed behavior and commands are documented in `DASHBOARD.md`, `RUGBY_IMPORT.md`, `INDEXERS.md`, `ACQUISITION.md`, `MATCHING.md`, and `F1_AUTOMATION.md`.

- `import_rugby_crew` enriches existing rugby episodes from World Rugby, PWR and ICDb, with provenance and broadcast-specific commentary. See `RUGBY_CREW.md`.

World Rugby enrichment is rate-limited (sequential, 10 seconds, max 24 pages/run) and persists a 429/403/503 cooldown in Atlas when applying; see `RUGBY_CREW.md`.

- `import_rugby_lineups` applies provider-specific per-run budgets, request spacing, and MongoDB-backed 429/403/503 cooldowns, documented in `RUGBY_LINEUPS.md`.

- The Champions Cup scheduler in `schedulers/rugby/epcr.py` reads EPCR's public RugbyViz fixtures (compId 1008), projects schedule-only fields, numbers rounds 1–8 under `Rugby_Mens_Championship`, and saves official match IDs in Atlas. Current-season completed fixtures are backfilled as Missing; previously accepted kickoffs are frozen. Rugby24 discovery, matching and downloading are separate: the shared Rugby24 indexer covers Premiership, Champions Cup and men's Six Nations, requires an explicit competition selection (including an explicit `all` for combined scans) from every caller, with strict competition-aware team/date matching, validated same-host HTTP(S) redirects when Rugby24 requires HTTP, a per-category scan and per-category Atlas poll schedule, cached embedded video URLs from existing `pvr.releases` documents, long Cloudflare challenge cooldowns, Debian-packaged `/usr/bin/cf-curl` and `/usr/bin/cfsolve` with packaged browser profiles and cached clearance (Rust solver invoked only on Cloudflare challenges), legacy curl-only fallback and optional local browser cookies, and the existing verified OK.ru downloader. Challenges fail closed when unsolved.

- Before applied polling/acquisition, `run_rugby` and `run_f1` incrementally inventory installed recordings in their supported sports directories. `inventory_files` defaults to all supported rugby/F1 series; identity is series, season and episode number, independent of filename title suffix. It probes new/changed media, reuses unchanged verified metadata, records actual paths in Atlas and creates missing NFOs alongside videos using canonical episode XML, and canonicalizes noncanonical installed filenames within the same season directory using Atlas nfo_path (preserving the real video extension). Existing NFO contents move byte-for-byte; missing ones use Atlas XML. Shared filing and inventory renames publish complete NFO sidecars with mode 0644 before exposing the final video filename, including under a restrictive umask. Cross-filesystem copy staging uses a non-video extension. Failed publication removes only newly created paths, video first; existing canonical NFOs are not rewritten or chmodded during inventory or quality upgrades. No destination is overwritten; same-directory hardlinks and episode locks protect publication, and old paths are retired only after successful Atlas updates. Preview is read-only; explicit `--root` and repeatable `--series` constrain inventory. Past seasons absent from Atlas are silently counted as unmanaged, not conflicts; actual identity conflicts remain visible. Reappearing moved paths are re-probed and revived only for the same episode and observed move state, without overwriting or deleting a canonical copy; association conflicts are reported separately from probe failures.

- Both senior Six Nations series participate in RugbyPass polling, replay matching and automatic acquisition via `run_rugby`; men's Six Nations also uses Rugby24 with a separate category polling state and strict date/team matching. For Rugby24, the site's unqualified Six Nations titles are treated as senior men's matches, excluding women's and age-grade labels. RugbyPass matching requires explicit competition/gender evidence, exact national teams and a nearby publication timestamp. Age-grade matches are excluded. The existing shared downloader and filing path are reused.

- Source-independent rugby team/date matching in `matchers/teams_date.py` accepts a listing string and explicit canonical series allowlist, reuses existing aliases, requires a unique ordered fixture within ±1 day across all allowed series, rejects ambiguous/unnumbered and explicitly non-match content, and offers a read-only Atlas wrapper and reusable fixture pool for batches. Existing provider-specific matchers remain unchanged. See `MATCHING.md`.

- Men's international fixture imports strip legacy `NC:` and `6N:` entries from snapshots, and remove their duplicate Atlas episodes only after checking for linked files, releases and jobs. Dedicated Nations Championship and men's Six Nations episodes remain authoritative; see `RUGBY_IMPORT.md`.

- Rugby discovery errors are isolated by provider/category. `run_rugby` continues other due checks and its single globally budgeted acquisition worker using existing validated Atlas links, preserves independent failure backoff, and reports a nonzero exit after acquisition if a refresh failed. Database/inventory failures still abort rather than bypass safety checks.

- `publish_status` exports a public-safe snapshot of seven indexer poll states to the generic dashboard Worker. Preview is read-only; `--apply` uses a separate HMAC secret, local locked change detection and hourly heartbeat. Independent five-minute cron preserves normal acquisition behavior and minimizes KV writes. See `STATUS_PUBLISHING.md`.

- The existing PVR status snapshot includes downloader activity plus independent latest success/failure from Atlas download jobs. Host-local provider locks distinguish interrupted jobs, and remote activity is unknown. Canonical public event titles and UTC timestamps are rendered in the browser's local timezone; failure codes are sanitized. Same cron, HMAC and KV key; no additional writes or download progress instrumentation. See `STATUS_PUBLISHING.md`.

- F1 and rugby acquisition default to zero extra age delay. F1 uses scheduled session end, and direct rugby acquisition uses kickoff; runner discovery/missing-event demand still uses expected completion. Optional positive age overrides and retry cooldowns remain supported.

- The common `download_release` emits one flushed stderr start notice after locking, validation and Atlas job creation. `run_f1` and `run_rugby` relay acquisition stderr immediately, preserving the existing captured stdout/results and summary parsing; no progress bars or additional provider calls.

- Rugby acquisition now prioritizes missing recordings then bounded quality upgrades of verified canonical MKVs, including historical indexed alternatives. The strict existing FPS-tier/size policy keeps ties, compares actual verified media, records comparisons in Atlas, and uses hidden original/stage recovery paths and conditional inventory updates. The runner checks upgrades even when no fixtures are missing. F1 and ordinary no-overwrite filing remain unchanged.

- F1 now supports strict commentary upgrades (Sky > MULTi with Sky > F1TV > other) for verified canonical recordings with known release provenance; equal-tier releases and unknown incumbent commentary are skipped. Existing F1 availability/backoff/verification and recent-window limits apply, missing sessions first; shared replacement journal/recovery safeguards are used. The runner checks for upgrades even with no missing sessions.

- `clear_jellyfin_episode_images` is a standalone, standard-library Jellyfin maintenance CLI. It resolves one exact library name, enumerates only episodes with pagination, inspects owned image records, previews by default and deletes only Primary/Thumb images on explicit `--apply`. No direct media/NFO deletion, no inherited series/season artwork changes, no automatic execution. API key is read from the environment or a hidden prompt; HTTP redirects are refused.

- F1 NFO display titles omit the meeting name's trailing `Grand Prix` for compact episode captions; official event titles, plot, matching metadata, IDs and canonical filenames retain their original names. Reimport the season to refresh Atlas NFO XML; existing sidecars are not rewritten.

- Applied `run_rugby` and `run_f1` reclaim redundant inventoried incoming MKVs after refreshing library inventory. The canonical file and candidate must match recorded size/mtime, canonical NFO must exist, and episode/provider locks and recovery-journal checks protect active or incomplete work. Rugby keeps any potentially better or unverified file; F1 removes only explicitly rejected successful comparisons. Release history is retained. Seven-day orphan temporary staging directories are cleaned under all provider locks; resumable TransferNow partials are preserved. Downloads check staging free space (10 GiB default, `PVR_MIN_FREE_GIB` override). Dashboard diagnostics use bounded allowlisted reasons, including disk exhaustion, instead of raw tool output.

- `cleanup_incoming` exposes the same locked cleanup independently, preview by default and destructive only with `--apply`.

- The shared preferred frame-rate tier starts at 47 FPS (inclusive), accommodating 48 and 49.95 FPS recordings alongside 50/58/60 FPS. Selection, rugby upgrades and cleanup use the same tier; F1 retains commentary-first ranking. Actual measured FPS values are unchanged. Previously compared/rejected releases are not automatically reopened by the threshold change.

- RugbyPass duplicate VODs: highest numeric matched ID per episode supersedes older remote candidates. Rugby acquisition uses per-release cooldowns; repeated 404s (three spanning >=12h) or HTTP 410 suppress automatic retries without altering release history, while other errors remain retryable. Discovery demand ignores terminal/superseded releases. Direct manual downloads can recover an incorrectly classified release.
