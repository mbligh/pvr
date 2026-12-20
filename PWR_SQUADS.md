# Official PWR club squads

Run from the repository root:

    ./import_pwr_squads
    ./import_pwr_squads --apply
    ./import_pwr_squads --apply --force

Preview fetches and parses the site and checks the catalogue without writing.
Normally a successful import is refreshed after seven days; force bypasses
that freshness check but never an active provider cooldown. The same existing
Atlas configuration as `import_rugby_lineups` is used.

The importer discovers club links and names from the official directory
(https://www.thepwr.com/clubs) each refresh. It reads the server-rendered
Players section of each club, with no per-player requests. It records player
name, listed position, season ID, official profile and portrait URL (no image
bytes), and the numeric Oval ID if available in embedded server-rendered data.
An incomplete directory (<8 clubs), incomplete squad (<15 cards), duplicate
profiles or failed fetch abort the entire refresh before any data is written.
Ordinary successful removals are reflected in the new squad; a club no longer
listed is marked inactive. Older match lineups and catalogue entries are not
deleted.

`pvr.pwr_squads` stores one active roster per official club slug with
`players` containing the raw roster and resolved catalogue reference
(`player_id`). New players are added to `pvr.players` even if they have
never played a fixture. Numeric PWR IDs are matched against the existing
`pwr_lineups:<id>` identity namespace; otherwise the normalized women's
name key is used. Conflicting identities are left unlinked rather than merged.
Existing player names, manually curated metadata, club affiliations and
RugbyPass profile data are not changed. The official squad is independent of
the existing RugbyPass-derived `pvr.teams` membership and per-match lineups.

The directory currently has nine clubs, so each complete refresh takes ten
HTTP GET requests (default at least three seconds between requests).
HTTP 403/429/503 backoff shares the team-sheet importer's PWR cooldown.

## Cron

Run daily to pick up the first successful refresh after a week; the command
does not contact PWR between weekly refreshes. Reuse the existing lineup
lock to avoid competing with match-day lineup requests:

```cron
37 4 * * * cd /home/mbligh/pvr && flock -n /home/mbligh/.log/pvr-lineups.lock ./import_pwr_squads --apply >> /home/mbligh/.log/pvr-squads 2>&1
```

Install this entry on slagg under the normal PVR account. The repository does
not automatically modify the remote crontab.
