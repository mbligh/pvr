# PVR project

## Requirements

- Discover scheduled rugby (including EPCR Investec Champions Cup and official 2026-onward men's and women's Six Nations) and Formula 1 events, and index recordings from supported providers.
- Match releases to canonical events without mixing competitions, and preserve source metadata. For PWR, use an explicit UK fixture date from the video title ahead of later YouTube upload timestamps when unambiguous.
- Acquire selected media, inspect recordings, and file episodes under the established sports directory structure.
- Discover official PWR full-match recordings from both YouTube channel streams and the curated full-match playlist, deduplicating by video ID and avoiding repeated metadata fetches. The same YouTube provider polls The Women's Rugby Archive for Women’s Six Nations replays uploaded on or after 2026-01-01; link only a unique ordered national-team pairing in the explicit title season (2026 onward), with verified upload date, completed video and duration of at least one hour. Never infer season from upload date. Independent YouTube catalogue polling states and indexer locks (`youtube` for PWR, `youtube:womens-sixnations` for the archive), with shared video identities, downloader lock, download and upgrade paths. Scoped runs only discover/match the requested catalogue. External status reports active local indexer locks and start times; discovery emits start/completion diagnostics.
- Store event, release, and file metadata in the MongoDB Atlas `pvr` database.
- Run natively on slagg from scheduler/CLI entry points without Docker or a virtual environment.
- Provide a read-only local dashboard for events, installed recordings, and quality, with explicit player metadata editing.

## High-level implementation

- Command-line entry points (including `import_rugby`, `run_rugby`, `run_f1` and `pvr_dashboard`) drive workflows.
- Rugby acquisition uses one globally newest-first queue across selected series (even when `--season` is set), with one episode budget and per-episode locking/revalidation; `acquire_rugby --all-series` supports direct acquisition without discovery.
- Explicit rugby repair via `acquire_rugby --series … --season … --episode … --redownload --apply` downloads a fresh copy of one installed fixture, bypasses download history and relative quality ranking, requires eligible video and an audio stream, and uses the existing verified replacement/recovery mechanism without changing the NFO. Preview remains read-only.
- All new recordings from every downloader use a shared, verified pre-publication audio standardization step: AAC-LC stereo at 48 kHz, 192 kbps when encoding, copy already-conforming tracks and all staged video, preserve commentary tracks, set a default audio track if absent, and leave previously downloaded files unchanged.
- A successful applied Rugby24 refresh resets only the independently scanned category polling state(s), clearing stale Cloudflare failure cooldowns; previews and failed refreshes never reset them.
- `indexers/`, `matchers/`, `orchestration/`, `schedulers/`, `downloaders/`, `inventory/`, and `filing/` separate discovery, matching, acquisition, inspection, and publishing.
- `schedulers/rugby/mens_six_nations.py` fetches the official public SDP JSON schedule API for men's (1055) and women's (1106) Six Nations, using current and following season IDs YYYY00 (2026 onward). It requires a complete 15-match five-round round robin, uses explicit timezone-aware kickoffs, preserves stable fixture UIDs and freezes accepted past fixtures; results and scores are never persisted. The legacy HTML parser is retained for compatibility.
- `dashboard/` implements a standard-library HTTP server at port 8787; it reads Atlas and filesystem state, serves its own static CSS, JavaScript and `favicon.ico`, and does not modify recordings. Series navigation has three separate horizontal rows: Formula 1, men's rugby and women's rugby, with horizontal scrolling within rows on narrow screens.
- Deployment is through pulling the Git repository on slagg and restarting the dashboard service. The optional service/install script installs and enables a native systemd unit or SysV init wrapper running as mbligh; it does not start or replace existing processes automatically. Systemd restarts failed processes; SysV requires manual restart on failure.

- RugbyPass WXV Global Series 2026 full-match replay discovery reads dedicated playlist 37547 in addition to featured homepage carousels, using the shared `mbligh/tools/video/rugbypass` CLI. Individual authenticated VOD-detail requests provide actual publication times for unambiguous matching across repeat fixtures; playlist listing alone does not provide dates. The playlist discovery currently covers its first 20 entries. Both repos must be pulled on slagg before applied WXV acquisition.
Detailed behavior and commands are documented in `DASHBOARD.md`, `RUGBY_IMPORT.md`, `INDEXERS.md`, `ACQUISITION.md`, `MATCHING.md`, and `F1_AUTOMATION.md`.

- `import_rugby_crew` enriches existing rugby episodes from World Rugby, PWR and ICDb, with provenance and broadcast-specific commentary. ICDb is independent of RugbyPass replay matching, accepts both known PWR competition labels, prioritizes recent sitemap entries within the fetch budget, and records each eligible match's last check outcome for dashboard diagnostics without clearing existing crew. See `RUGBY_CREW.md`.

World Rugby enrichment is rate-limited (sequential, 10 seconds, max 24 pages/run) and persists a 429/403/503 cooldown in Atlas when applying; see `RUGBY_CREW.md`.

- `import_rugby_lineups` applies provider-specific per-run budgets, request spacing, and MongoDB-backed 429/403/503 cooldowns, documented in `RUGBY_LINEUPS.md`. Complete team sheets refresh every three hours before kickoff, at kickoff, +24 hours and +7 days, using the last successful check and current schedule. A separate five-minute `--kickoff-only` cron job checks only due fixtures just after kickoff, under the same lock and provider limits as normal runs. `--fixture` accepts official fixture IDs or PVR season/episode references, resolved from Atlas with provider/series scoping and ambiguity checks.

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

- `download_release` validates the linked canonical series against the shared source registry used for polling and acquisition, so adding a supported competition does not require a separate downloader allowlist. Existing URI validation, season floor and provider-specific checks still apply.

- The F1 calendar importer and raw fetcher follow the API's active season by default, including off-season rollover; explicit `--year` remains strict. Equal start/end timestamps for free practice use a logged, provisional 60-minute duration and `scheduled_end_estimated` flag, cleared by subsequent valid data. Reversed times and zero-duration non-practice sessions remain validation errors with meeting/session context.
- Each live applied fixture fetch records independent health in `calendar_poll_state` (nine rugby feeds and Formula 1): attempt, success/failure, consecutive failures, last successful fixture/session count and running marker. Previews, offline imports and saved input do not change health. A running marker older than two hours is activity unknown, not proof of live work. `publish_status` includes these rows in the existing signed PVR snapshot. Fetch success is distinct from subsequent batch persistence; no cron schedule is inferred from timestamps.

- WXV seasonal polling accepts zero matching fixtures when the full World Rugby scan succeeds and contains other matches; the existing merger preserves accepted fixtures. A globally empty feed or empty final WXV catalogue still fails validation. Other competition empty-feed guards remain unchanged.

- PWR fixture requests send the official website's public `X-PWR-Key` client header (optional `PWR_CLIENT_KEY` override for rotation), restricted to the official HTTPS host. Existing fixture conversion remains unchanged.

- Rugby match information pages at `/match/Rugby_Womens_PWR-s2026e301` read episodes and lineup collections live, render spoiler-free team sheets and crew, and link from generated rugby NFO plots. Existing NFOs can be updated by the preview-first backfill; see DASHBOARD.md.

- PWR fixture, lineup and officials requests share the public client header configuration in `schedulers/rugby/pwr_http.py`; `PWR_CLIENT_KEY` overrides the published key. Existing provider cooldowns remain in effect.

- `pvr.players` is a player catalogue derived from all three lineup collections, keyed provisionally by men's/women's category and normalized display name, with provider IDs retained and guessed RugbyPass bio URLs. Applied lineup imports upsert players without overwriting manually curated URLs. The read-only match page retrieves the links in a single query; `python3 -m schedulers.rugby.players --apply` backfills stored lineups (preview without --apply).

### RugbyPass player profiles and teams

`python3 -m schedulers.rugby.rugbypass_players --apply` imports club squad links for PWR and PREM. `python3 -m schedulers.rugby.rugbypass_profiles --apply` enriches players incrementally from their canonical profile pages, checking identity, extracting the parameter-free headshot URL and explicit team affiliations (names, URLs, logos), and recording a single `international` string only when a known senior national team is unambiguous. Unknown team types are not assumed international. The profile importer prioritizes verified URLs, limits each run to 50 profiles by default, waits at least 10 seconds between requests, refreshes successful profiles after 30 days, retries ordinary failures after seven days and persists provider cooldowns for HTTP 403/429/503. Use `--har FILE` for saved profile HTML, `--player ID` for one player, `--force` to ignore individual freshness, and `--rebuild-teams --apply` to rebuild the derived team membership arrays without network requests. Omit --apply for preview (profile preview still fetches pages). `pvr.teams` uses the RugbyPass team slug as _id, retains metadata and contains sorted player _id references derived from player affiliations and squad club fields. Only URLs, not image bytes, are stored. Run profile imports serially (e.g. flock in cron), and do not overlap with squad enrichment when rebuilding memberships. Failed profile fetches do not clear existing metadata.

- Match team sheets retrieve player photos and single international affiliations with the existing batched player metadata lookup. Each player has a fixed circular 72px headshot slot (empty if missing), linked name and right-aligned national affiliation. Photos are loaded lazily from the RugbyPass CDN by the browser; no remote fetch is performed by the dashboard server. The table scrolls horizontally on narrow displays.

- Dashboard Content-Security-Policy permits images from its own origin and https://eu-cdn.rugbypass.com for player portraits; scripts and connections remain same-origin.

- RugbyPass profile identity validation normalizes punctuation, accents and whitespace. Squad-verified URLs with a provider player ID and valid club source can accept alternate display names, but canonical URLs must still match exactly. Photos match either accepted name; identity failures log both expected and observed values.

- RugbyPass squad enrichment includes the 12 Nations Championship national teams (`--competition nations`) in addition to PWR and PREM; default `all` scans 31 squads. National squad matches set the single international affiliation and source URL without changing club metadata, and rebuild the reverse team index. Match pages render recognized international affiliations using the RugbyPass CDN flag icons, with the full affiliation in alt text and tooltips; unknown labels remain text. Flag filenames are derived from known country names and aliases.

- Match headshots and empty portrait slots are 72 × 72 CSS pixels. RugbyPass US flags use the confirmed United-States.png filename (including USA aliases).

- International flag rendering normalizes trailing Rugby and Women qualifiers in either order, preserving the original affiliation as the tooltip and leaving Atlas metadata unchanged.

- Match-page international flags use a 56 × 40 CSS pixel box, preserving the image aspect ratio.

- RugbyPass squad enrichment now also scans the 13 women's national squads listed on the WXV Global Series competition page (`--competition wxv`), for 44 squad pages by default across PWR, PREM, Nations Championship and WXV. Women's national squad matches enrich only existing women's player records, set `international` and `international_source_url`, verify bio URLs and rebuild the team membership index without overwriting club affiliations. The team list is currently static, matching the competition page at implementation time.

- Match team sheets place flags immediately after player names and separate the two team columns with a continuous 100px gutter using the outer page background. The shared shirt-number column and row alignment are retained.

- Profile HTTP 404 responses trigger bounded base/-1/-2 and apostrophe-as-separator URL alternatives with normal request spacing. A replacement requires canonical URL, normalized player name and at least one known club or national team match; successful apply saves the corrected URL. Other HTTP failures retain existing cooldown behavior.

- Match team sheets use a shared 180px maximum name track and fixed 56px flag track per row, keeping flags vertically aligned within each team while retaining the 100px team gutter. Name tracks shrink on narrower tables.

- Match team sheets place the shared shirt numbers and Forwards (1–8), Backs (9–15) and Replacements (16–23) labels in the central 100px dark gutter, between equal-width team columns.


- Manually researched profile identities can store a URL-bound expected heading in `rugbypass_reviewed_identity` (with historical lineup evidence); this permits documented spelling/name variants without accepting arbitrary aliases. Exhausted 404s retry after 90 days, rejected identities after 30 days, and other non-cooldown failures after 7 days. Store the diagnostic in `profile_error` and clear it on success.


- Match player names retain normal RugbyPass navigation and offer a right-click
  menu for the local editor at /player/{gender}/{hyphenated-name}/edit.
  Non-reversible names use a stable hash suffix to avoid collisions. The
  original Atlas key and lineup IDs remain immutable. The editor validates
  external URLs, uses escaped HTML and revision-bound CSRF-protected POSTs,
  stores only changed fields, and marks manually edited fields in
  manual_fields. Squad/profile imports honor locks and guard against
  concurrent manual changes with manual_revision. Explicit refresh uses the
  existing profile importer and cooldowns; retry reset clears freshness and
  retry state. The existing unauthenticated dashboard is trusted-LAN only.

- PWR portrait fallback: `python3 -m schedulers.rugby.pwr_photos --apply`
  fills only missing (unlocked) player photo_url fields, using exact PWR
  lineup source IDs and club/season evidence from stored lineups or episodes.
  The nine current PWR club slugs are explicit; historical seasons use the
  lineup season year followed by 01. Try up to three recent combinations,
  with bounded requests, spacing and persistent provider cooldowns. Validate
  image MIME/signature before storing the PWR URL including seasonId and
  size=highres; record photo_source and source ID. RugbyPass portraits take
  precedence on later profile refresh. Match pages and the editor accept
  any absolute HTTP(S) image URL, including manually supplied external portraits.
  Images are loaded by the browser, not fetched by the dashboard server.
  Preview is default and performs network checks.

- Dashboard player edit forms use same-origin referrer policy (no external referrer), accept legacy null Origin only with same-origin Fetch Metadata and a valid editor token, and return a specific cross-origin rejection message.


- YouTube PWR streams/playlist and Women's Six Nations archive discovery now
  flat-scan and deduplicate video IDs before a batch Atlas release lookup.
  Completed, dated, duration-verified metadata is reused without per-video
  requests, and cache hits only update discovery bookkeeping. Explicit
  `refresh_releases --youtube-force-metadata` rechecks listed IDs. Precisely
  classified copyright/private/deleted/geographic restrictions do not block
  the rest of a scan; applied refreshes persist unavailable status and a
  seven-day retry marker in releases without changing existing episode links
  or recordings. Unfinished livestreams are reconsidered normally. Unknown
  and systemic failures remain fatal, with bounded reason codes in independent
  indexer poll states and existing backoff. See INDEXERS.md and POLLING.md.

- Failed BBC get_iplayer commands retain bounded stdout and stderr with ordinary URLs preserved and known credentials redacted, exit code and shell-quoted command in private Atlas download jobs (`tool_diagnostics`); public status remains category-only.

- The library dashboard links numbered rugby fixture titles to their existing spoiler-free match information pages; Formula 1 and unnumbered fixture titles remain plain text.

- BBC iPlayer discovery requests `mixin=live` in the bulk PWR catalogue and emits only entries with explicit `live: false` and `status: available`. Skipped entries are reconsidered on subsequent scans; no fixed kickoff delay or additional per-episode request is needed. Existing release and download history is unchanged.

- Rugby selection, upgrades and incoming cleanup share the BBC-over-YouTube preference: if eligible BBC media competes, exclude YouTube from the quality ranking. Minimum media eligibility, measured ranking of other sources, F1 commentary ranking and history-based retry safeguards are unchanged. Previously compared or replaced releases are not reopened automatically.

- Official PWR squad import: `./import_pwr_squads --apply` discovers the club directory and reads the current Players cards for every listed club, independently of match-day team sheets. Atlas `pvr.pwr_squads` has one document per official club slug with season-specific player names, positions, profile/portrait URLs, numeric PWR IDs when exposed, catalogue references and refresh timestamps. The player catalogue is extended using exact PWR IDs first and normalized women's names second; conflicts are retained in the squad but not merged. Existing curated player metadata and historical match sheets remain untouched. The existing RugbyPass-derived `teams` collection is independent. The importer skips successful refreshes less than seven days old and shares PWR lineup HTTP cooldowns. See `PWR_SQUADS.md` for cron and operation.

- Squad dashboard: match team names link to `/squad/{series}/{team-slug}` where a stored roster exists. PWR uses the active official full squad, grouped by listed position in conventional shirt-number order (Prop to Fullback); other PREM/senior international teams use existing RugbyPass-derived membership with an explicit completeness warning. The read-only page shares match portrait, national flag and player-editor rendering and loads catalogue metadata in one query; official PWR profile/portrait URLs fill gaps without changing metadata. No scores or provider calls are added.
