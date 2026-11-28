# TV data pipeline — agent handoff

Everything a fresh agent needs to maintain the TV app's data. No sandbox state required; all inputs/outputs live in this repo (radio-alghonemy/stations, branch main).

## Files
- `tv/channels.json` — the app's channel database (16,981 entries at handoff). Compact keys: n=name, c=country, u=stream URL, t=tag (official | open | unlicensed), k=kinds, l=languages, z=timezones, w=website, h=headers {ua,ref}.
- `tv/status.json` — dead/alive per channel index, written by the daily checker: {"<index>": {"ok":bool,"code":int,"at":epoch}}.
- `tv/ffmpeg.exe` — Windows recording engine (UPX-packed), downloaded by the app on first record. Do not re-upload unless replacing; the app falls back to gyan.dev automatically.
- `tv/tools/slice_run.py` — daily link checker (see below).
- `tv/tools/compact.py` — master-format JSON -> channels.json compactor.
- `tv/tools/sources.md` — where channel data comes from, incl. the unlicensed lane.

## Daily checker (the 7-slice rule)
Each run probes channels whose index % 7 == weekday (0=Sunday, 6=Saturday). Seven daily runs cover everything once a week. Do not probe the whole list in one day.

How to run (agent sandbox, stdlib python only):
1. Download tv/tools/slice_run.py into a work dir.
2. Run `python3 slice_run.py 300` repeatedly (each call ~20-60s) until it prints SLICE COMPLETE. State persists in progress.json next to the script; a new weekday or a changed channel count resets it automatically.
3. It writes status.json (merged with the previous status.json so other slices survive). Publish it:
   - GET https://api.github.com/repos/radio-alghonemy/stations/contents/tv/status.json to read .sha
   - PUT the same URL with base64 content, that sha, message like "tv: link status slice N (x/y ok)"
   - EVERY commit MUST set author AND committer to name `radio-alghonemy`, email `radio-alghonemy@users.noreply.github.com`.
4. Auth: vault item "GitHub PAT (radio app project)" — use `tools vault write-file` (sandbox_access allowed), read the file inside the curl command, never print it, delete after.

## Updating channels.json
Edit via compact.py from a master-format list, or patch entries directly, then PUT via the contents API exactly like status.json (sha first, correct author/committer). The app pulls channels.json on every launch and caches it, so data fixes ship without a new app build.

## Unlicensed-source lane
Ingest new sources ONLY as entries with t="unlicensed". The app shows them in a separate "غير مرخص" group that is hidden by default behind its own toggle; never mix them into official/open counts. Test URLs before adding (the probe in slice_run.py works). See sources.md.

## Hard rules (from the user)
- Personal use only. Never publish the app anywhere; this public repo holds DATA ONLY, no app code, no personal names anywhere (commits, files, comments).
- No fake/inflated numbers: counts shown anywhere must come from the data itself.
