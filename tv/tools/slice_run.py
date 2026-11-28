#!/usr/bin/env python3
"""Daily slice link-checker for tv/channels.json. Standalone (stdlib only).

Each run probes the weekday's slice: channels whose index %% 7 == weekday
(0=Sunday ... 6=Saturday). Full coverage = 7 daily runs. Resumable: state in
progress.json next to this script; delete it to restart the week's slice.

Usage:
  python3 slice_run.py [chunk_size]     # probe one chunk (~20-60s per 250)
Repeat until it prints SLICE COMPLETE, then publish status.json to tv/
(see HANDOFF.md for the publish step and commit-author rule).
"""
import json, time, urllib.request, urllib.error, ssl, sys, os
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = "https://raw.githubusercontent.com/radio-alghonemy/stations/main/tv/channels.json"
CHUNK = int(sys.argv[1]) if len(sys.argv) > 1 else 250
TIMEOUT = 8

ctx = ssl.create_default_context()
ctx.check_hostname = False
ctx.verify_mode = ssl.CERT_NONE

def probe(item):
    i, ch = item
    url = ch.get("u", "")
    if not url.startswith("http"):
        return i, {"ok": False, "code": 0}
    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(url, method=method,
                headers={"User-Agent": "Mozilla/5.0 (TV-checker)", "Range": "bytes=0-0"})
            with urllib.request.urlopen(req, timeout=TIMEOUT, context=ctx) as r:
                return i, {"ok": r.status < 400, "code": r.status}
        except urllib.error.HTTPError as e:
            if method == "HEAD" and e.code in (403, 405, 501):
                continue
            return i, {"ok": e.code < 400, "code": e.code}
        except Exception:
            if method == "GET":
                return i, {"ok": False, "code": -1}
    return i, {"ok": False, "code": -1}

def main():
    chans = json.load(urllib.request.urlopen(SRC, timeout=60))
    slice_id = int(time.strftime("%w"))  # 0=Sunday
    idxs = [i for i in range(len(chans)) if i % 7 == slice_id]

    pf = os.path.join(HERE, "progress.json")
    try:
        st = json.load(open(pf))
        if st.get("slice") != slice_id or st.get("total") != len(idxs):
            st = {"slice": slice_id, "total": len(idxs), "pos": 0, "results": {}}
    except Exception:
        st = {"slice": slice_id, "total": len(idxs), "pos": 0, "results": {}}

    todo = idxs[st["pos"]:st["pos"] + CHUNK]
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=48) as ex:
        for i, res in ex.map(probe, [(i, chans[i]) for i in todo]):
            st["results"][str(i)] = res
    st["pos"] += len(todo)
    json.dump(st, open(pf, "w"))
    print(f"slice {slice_id}: {st['pos']}/{st['total']} ({time.time()-t0:.0f}s this chunk)", flush=True)

    if st["pos"] >= st["total"]:
        out = {}
        # merge with existing status.json so other slices' results survive
        try:
            old = json.load(urllib.request.urlopen(
                "https://raw.githubusercontent.com/radio-alghonemy/stations/main/tv/status.json", timeout=60))
        except Exception:
            old = {}
        now = int(time.time())
        for k, v in st["results"].items():
            out[k] = {"ok": v["ok"], "code": v["code"], "at": now}
        old.update(out)
        json.dump(old, open(os.path.join(HERE, "status.json"), "w"), separators=(",", ":"))
        ok = sum(1 for v in out.values() if v["ok"])
        print(f"SLICE COMPLETE: {ok}/{len(out)} ok this slice; merged status.json has {len(old)} entries", flush=True)

if __name__ == "__main__":
    main()
