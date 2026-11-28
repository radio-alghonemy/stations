# Channel data sources

## Official / free (tag: official)
- Free-TV/IPTV project playlists (freely licensed streams) — ~2,243 channels.
- Broadcaster-official public streams (e.g. pluto.tv, samsung, official YouTube live where available).

## Open directory (tag: open)
- iptv-org (github.com/iptv-org) community index — the bulk, ~14,738 entries.
  Feeds used at handoff: streams.json, channels.json, feeds.json, categories, countries, languages, blocklist (blocklisted streams excluded).
  Refresh: re-download https://iptv-org.github.io/iptv/index.m3u8 or the API JSONs, re-merge, re-compact.

## Unlicensed lane (tag: unlicensed) — separate, hidden by default in the app
- User-approved (2026-11-28): include unlicensed IPTV channels, but only in their own clearly-tagged group.
- Candidate sources: public m3u aggregators for Arabic sports/news/movies. Vet each: reachable, actually HLS, no credential-in-URL. Test with the probe in slice_run.py before adding.
- Add via the contents API like any channels.json update; keep them at the END of the array so existing status.json indices stay valid (appending never breaks indices; inserting/deleting does — after any insert/delete, full re-check all slices).

## Index-safety rule
status.json is keyed by channel index. Only append new channels. If a rebuild reorders or removes entries, delete tv/status.json and run all 7 slices fresh.
