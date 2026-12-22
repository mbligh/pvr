# pvr

## Local dashboard

Run `./pvr_dashboard` on slagg for a read-only dark-mode series/event
dashboard at `http://127.0.0.1:8787/`. Add `--bind 0.0.0.0` to make
it accessible from a trusted LAN (no login is provided). The dashboard
lists all canonical series, future events through the next seven days,
and installed recordings' verified files and media quality.
See [DASHBOARD.md](DASHBOARD.md) for setup, options and security.

## Rugby match crew

Run `./import_rugby_crew` to preview referee/commentary enrichment from official
match pages and ICDb, or `./import_rugby_crew --apply` to update existing Atlas
episodes. See [RUGBY_CREW.md](RUGBY_CREW.md).

## Force redownload episode

./acquire_rugby --series Rugby_Womens_PWR --season 2026 --episode 503 --redownload --apply

## Remove sports episode screenshots from Jellyfin

Disable Screen Grabber (and any unwanted episode image fetchers) in the Sports library first. Create an administrative API key under Jellyfin Dashboard → API Keys. On the server, run:

```sh
./clear_jellyfin_episode_images --library Sports
./clear_jellyfin_episode_images --library Sports --apply
```

The script prompts privately for the API key, or reads `JELLYFIN_API_KEY` from the environment. `--url` or `JELLYFIN_URL` overrides the default `http://127.0.0.1:8096`. Use the exact library name. Preview makes no deletion requests; `--apply` deletes episode-owned Primary and Thumb images via the Jellyfin API, including manually assigned images of those types. Series/season artwork, other image types, video files and NFOs are not targeted. It is safe to rerun after a partial cleanup. No extra Python dependencies or scheduled jobs are required.
