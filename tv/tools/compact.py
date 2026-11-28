#!/usr/bin/env python3
"""Compact a master-format channel list into tv/channels.json (app data format).

Input: a JSON list with readable keys (id,name,country,cats,url,tag,needs_headers,website[,headers]).
Output keys (compact):
  n=name, c=country, u=url, t=tag ("official"|"open"|"unlicensed"),
  k=kinds[], l=languages[], z=timezones[], w=website, h=headers {"ua","ref"}
Usage: python3 compact.py master.json channels.json
"""
import json, sys

def compact(ch):
    out = {"n": ch["name"], "c": ch.get("country", ""), "u": ch["url"],
           "t": {"freetv": "official"}.get(ch.get("tag", "open"), ch.get("tag", "open")),
           "k": ch.get("cats", []), "l": ch.get("langs", []), "z": ch.get("tz", [])}
    if ch.get("website"): out["w"] = ch["website"]
    h = ch.get("headers")
    if h: out["h"] = h
    return out

src, dst = sys.argv[1], sys.argv[2]
data = [compact(c) for c in json.load(open(src))]
json.dump(data, open(dst, "w"), separators=(",", ":"), ensure_ascii=False)
print(f"{len(data)} channels -> {dst}")
