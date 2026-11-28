#!/usr/bin/env python3
"""Daily link checker for tv/channels.json.
Probes every channel URL, writes tv/status.json: {"<index>": {"ok": bool, "code": int, "at": epoch}}.
Only failures and state changes matter to the app; ok entries let it mark dead channels."""
import json, time, urllib.request, urllib.error, ssl, sys
from concurrent.futures import ThreadPoolExecutor

SRC = "https://raw.githubusercontent.com/radio-alghonemy/stations/main/tv/channels.json"
OUT = "status.json"
CONC = 32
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
                continue  # retry with GET
            return i, {"ok": e.code < 400, "code": e.code}
        except Exception:
            if method == "GET":
                return i, {"ok": False, "code": -1}
    return i, {"ok": False, "code": -1}

def main():
    chans = json.load(urllib.request.urlopen(SRC, timeout=60))
    try:
        old = json.load(open(OUT))
    except Exception:
        old = {}
    status = {}
    t0 = time.time()
    done = 0
    with ThreadPoolExecutor(max_workers=CONC) as ex:
        for i, res in ex.map(probe, enumerate(chans)):
            key = str(i)
            prev = old.get(key)
            entry = {"ok": res["ok"], "code": res["code"]}
            if not prev or prev.get("ok") != res["ok"]:
                entry["at"] = int(time.time())
            else:
                entry["at"] = prev.get("at", int(time.time()))
            status[key] = entry
            done += 1
            if done % 2000 == 0:
                print(f"{done}/{len(chans)} {time.time()-t0:.0f}s", flush=True)
    json.dump(status, open(OUT, "w"), separators=(",", ":"))
    ok = sum(1 for v in status.values() if v["ok"])
    print(f"done: {ok}/{len(chans)} ok in {time.time()-t0:.0f}s")

if __name__ == "__main__":
    main()
