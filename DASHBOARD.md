# Local PVR dashboard (`pvr_dashboard`)

Dark-mode web interface to Atlas `pvr.episodes`, with installed
recording state verified against slagg's `/data/sports` filesystem.
No Docker, npm, external CDNs, reverse proxy or additional Python packages
beyond the existing `requirements.txt`. The server uses Python's
standard library and existing PyMongo dependency.

## Start on slagg

```sh
cd ~/pvr
git pull --ff-only

# Run in the foreground, listen on slagg itself:
./pvr_dashboard
# On slagg: http://127.0.0.1:8787/

# Access from another computer on a trusted LAN:
./pvr_dashboard --bind 0.0.0.0 --port 8787
# From another computer: http://slagg:8787/
```

The default listener is **127.0.0.1 only**, deliberately not accessible
from the LAN. Binding 0.0.0.0 exposes the page on all interfaces,
**without authentication**. Use this only on a trusted LAN and block
WAN/DMZ access to TCP 8787 (or bind specifically to slagg's LAN IP).
The service does not modify any media. Player editing explicitly writes player metadata to Atlas; anyone with access to this trusted-LAN dashboard can edit players.

## Boot service on slagg

Install the service once:

```sh
cd ~/pvr
sudo sh service/install
```

The installer detects systemd or SysV init and enables the corresponding
native service at boot. It does not start the service or kill an existing
manual dashboard. Stop the old dashboard and remove any old dashboard
`@reboot` cron entry before starting the service:

```sh
sudo service pvr_dashboard start
sudo service pvr_dashboard status
sudo service pvr_dashboard restart
sudo service pvr_dashboard stop
```

Both wrappers run as mbligh in /home/mbligh/pvr, with HOME set so the
existing ~/.mongodb/pvr credentials are used. They listen on 0.0.0.0:8787;
retain trusted-LAN firewall restrictions. Systemd retries on failures after
15 seconds and logs to the journal (`sudo journalctl -u pvr_dashboard -n 100`).
SysV logs to /var/log/pvr_dashboard/dashboard.log and does not automatically
retry a failed process. The service requires the sports directory and
working network/Atlas connection. Pull updates and restart with
`sudo service pvr_dashboard restart`. Rerun the installer if service
definitions change.

## Page behavior

- The top selector includes exactly the 13 canonical recording series:
  `Formula_1`; `Rugby_Mens_6N`, `Rugby_Mens_Intl`,
  `Rugby_Mens_Lions`, `Rugby_Mens_Nations`, `Rugby_Mens_Prem`,
  `Rugby_Mens_World_Cup`; `Rugby_Womens_6N`, `Rugby_Womens_Intl`,
  `Rugby_Womens_Lions`, `Rugby_Womens_PWR`,
  `Rugby_Womens_World_Cup`, `Rugby_Womens_WXV`.
- Each selected series lists **every** Atlas episode with an event time
  at most **seven days into the future**. Historical events are
  included without a lower cutoff, sorted newest first.
- Fixture rows include start time in configured local timezone,
  season/episode (or `Unnumbered`), title, status, resolution / FPS /
  codec, actual file size and recording source when known.
- Date-only fixtures are shown without an invented clock time.
  Undated fixtures remain visible, sorted to the bottom. Explicitly
  cancelled/superseded episodes remain visible and annotated.
- `Installed` means a nonempty media file **physically exists inside
  that series's `/data/sports/<series>` directory**. For numbered episodes
  the authoritative Atlas `nfo_path` is checked (MKV plus alternate common
  video extensions). Other paths require a positive Atlas `files`
  episode-ID association and an existing regular file within the
  selected series directory. No fuzzy title matching.
- Atlas `files.media.video` quality is used when the inventory record
  describes the current file. Otherwise the page automatically asks
  `/api/quality` to run `ffprobe` only for installed rows as they scroll
  into view; probe metadata is cached in RAM keyed by actual file
  identity, size and modification time. Probe calls are capped at
  two concurrent processes and 12 seconds each. Failures display
  `Quality unavailable`; the file still counts as installed.
- The episode listing is read-only. Explicit player editor actions can write player metadata and fetch RugbyPass; no dashboard action downloads or overwrites recordings.
- `/favicon.ico` serves the England Rugby ball icon (16 and 32 px), linked
  from the HTML head for browser tabs and bookmarks. After `git pull` on
  slagg, restart a running `pvr_dashboard` process to load the change.

## Options

```sh
./pvr_dashboard --help
./pvr_dashboard --database pvr --sports-root /data/sports   --timezone America/New_York --ffprobe ffprobe   --bind 127.0.0.1 --port 8787
```

Atlas credentials are read from `MONGODB_URI` or `~/.mongodb/pvr`,
matching the existing PVR CLI. The `/healthz` endpoint returns a basic
HTTP health response; it does not reveal credentials or perform writes.

## Tests

```sh
cd ~/pvr
python3 -m unittest discover -s tests -p 'test_pvr_dashboard.py' -v
```

Tests use fake Atlas collections and temporary media trees, including
real localhost HTTP requests. The server does not need a live Atlas
connection to run these tests.

## Rugby match information

The library dashboard links each numbered rugby event title directly to its match information page. Unnumbered fixtures and Formula 1 event titles remain plain text.

Each numbered rugby episode has a stable URL, e.g. http://slagg:8787/match/Rugby_Womens_PWR-s2026e301. Every request reads Atlas directly; no provider calls or database writes. Missing lineups or crew are displayed independently. External source pages may contain spoilers. New rugby NFO plots include an HTML link. Set `PVR_MATCH_BASE_URL` when importing fixtures or backfilling to override the default http://slagg:8787.

Existing canonical episode sidecars can be updated without changing recordings:

```sh
python3 backfill_rugby_match_links --series Rugby_Womens_PWR
python3 backfill_rugby_match_links --series Rugby_Womens_PWR --apply
```

Omit --series for all rugby series. Preview is default; applied updates preserve other XML bytes and file ownership/mode, skipping malformed or mismatched NFOs. Run while filing/inventory jobs are idle. Refresh affected Jellyfin episode metadata after updating. Restart the dashboard after pulling changes.


## Squad pages

Team names in match headings and lineup table headers link to the stored
squad, when available. For example:

    http://slagg:8787/squad/Rugby_Womens_PWR/saracens-women

PWR pages use all players from the active official `pvr.pwr_squads` roster,
grouped by listed position in conventional shirt-number order (Prop to Fullback),
including players not yet selected for a match. Unknown positions appear last.
PREM and senior national teams use the existing RugbyPass-derived
`pvr.teams` membership and are labelled as potentially incomplete or
historical. Exact team aliases and gender-scoped identifiers avoid mixing
men's and women's teams. Pages join player metadata in one Atlas query,
use catalogue portraits (or official PWR portrait URLs as fallback), and
display flags only when an international affiliation is known. Verified or
manually curated RugbyPass profiles take precedence over the official player
link; official PWR links are used for unverified players or unresolved identities.
The existing right-click player editor is available for joined catalogue
records. No provider HTTP calls or writes occur on squad page requests.

## Player editor

Right-click a player name on a match or squad page to open the context menu, including
Edit player, Open player profile and Refresh player metadata. Normal
left-click opens RugbyPass (or the editor if no profile URL exists).
The local editor URL is e.g. /player/women/abbie-fleming/edit. Gender is
part of the key; punctuation/accents that cannot be reversed unambiguously
have a stable hash suffix. Changing the display name does not change that URL
or the original historical lineup IDs.

Save writes only changed fields and locks those fields against subsequent
squad/profile imports. Use the alias field for a reviewed RugbyPass heading.
Fetch from RugbyPass acts on the saved URL, respects existing provider
cooldowns, and leaves manually locked fields unchanged. Reset retry deadline
clears retry/freshness timestamps without fetching. Do not run manual refresh
concurrently with scheduled profile imports. The editor uses POST and
per-record revision-bound CSRF tokens; the LAN service remains unauthenticated.
Keep TCP 8787 restricted to trusted clients.

### PWR photo fallback

For players without RugbyPass portraits, run:

    python3 -m schedulers.rugby.pwr_photos --apply

Without --apply this checks candidates without writes; --limit bounds HTTP
requests (default 50), --player selects an exact Atlas ID, and --force
ignores individual retry deadlines but not provider cooldowns. Use the
same serialized scheduling approach as the existing profile importer.
PWR image URLs retain both query parameters; the player editor accepts
them as well as manually supplied HTTP(S) image URLs from any host.
Existing and manually locked photos
are not overwritten by the fallback. A valid image response cannot by
itself distinguish a provider placeholder from a real portrait.
