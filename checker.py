#!/usr/bin/env python3
"""Daily station-link checker for radio-alghonemy/stations.

Probes every station's current effective stream URL (bundled dataset + existing
overlay applied), finds verified replacements for dead ones via radio-browser,
and updates overlay.json + version.json.

SAFETY CONTRACT - do not break any of these:
  * overlay.json is read whole and only the keys this script owns are changed:
    version, replace, remove, counts. Every other key (add, parts, names_index
    and anything added later) is carried through untouched. The script aborts
    instead of writing if any of them would change.
  * remove is append-only. Previous removals are never dropped.
  * counts is kept in step with what this run changes (a station this run
    removes decrements its section count, because the app shows those numbers).
  * overlay.json and version.json always carry the same version number; a
    mismatch found at start is healed to the higher of the two.
  * Nothing is written when nothing changed (no empty commits).
  * A station is removed only after REMOVE_AFTER consecutive daily failures
    with every known link dead (current URL plus every alternate) and no
    verified replacement found.
  * A circuit breaker aborts the run without writing if the dead share looks
    like a network fault rather than real dead links.

Geo-restricted hosts (e.g. onlinehorizons.net, Egypt-only) are never probed or
auto-replaced: their state is human-managed.
"""
import argparse
import gzip
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {'User-Agent': 'Mozilla/5.0 (Linux; Android) RadioArab-checker/1.0'}
GEO_HOSTS = ('onlinehorizons.net',)          # Egypt-only: never auto-dead
REMOVE_AFTER = 3                              # consecutive daily failures
TIMEOUT = 8
WORKERS = 60
REPLACE_WORKERS = 8                           # concurrent radio-browser lookups
MAX_DEAD_FRACTION = 0.35                      # circuit breaker

OVERLAY = 'overlay.json'
VERSION_FILE = 'version.json'
HEALTH_FILE = 'health.json'
DATA_FILE = 'all-stations.min.json'
DATA_GZ = 'all-stations.min.json.gz'

OWNED_KEYS = ('version', 'replace', 'remove', 'counts')
REQUIRED_KEYS = ('version', 'replace', 'remove', 'counts', 'add', 'parts', 'names_index')

# section prefix -> ISO country code, for sections whose name is not the
# radio-browser country name. Used only to filter replacement candidates.
COUNTRY_CODE = {
    'kuwait': 'KW', 'egypt': 'EG', 'saudi arabia': 'SA', 'lebanon': 'LB',
    'algeria': 'DZ', 'morocco': 'MA', 'tunisia': 'TN', 'syrian arab republic': 'SY',
    'jordan': 'JO', 'iraq': 'IQ', 'yemen': 'YE', 'the united arab emirates': 'AE',
    'libya': 'LY', 'state of palestine': 'PS', 'qatar': 'QA', 'oman': 'OM',
    'the sudan': 'SD', 'bahrain': 'BH', 'the comoros': 'KM', 'mauritania': 'MR',
    'somalia': 'SO', 'djibouti': 'DJ',
}
COUNTRY_ALIASES = {
    'united states of america': 'united states',
    'united kingdom of great britain and northern ireland': 'united kingdom',
    'russian federation': 'russia',
    't-xfcrkiye': 'turkey',
    'türkiye': 'turkey',
    'czechia': 'czech republic',
    'the netherlands': 'netherlands',
    'the bahamas': 'bahamas',
    'the gambia': 'gambia',
}


def die(msg):
    print('ERROR: ' + msg, file=sys.stderr, flush=True)
    sys.exit(2)


def norm_url(u):
    m = re.match(r'https?://(?:stream-\d+\.zeno\.fm|stream\.zeno\.fm)(/.*)', u)
    if m:
        return 'https://stream.zeno.fm' + m.group(1).split('?')[0]
    m = re.match(r'https?://[a-z0-9]+\.radiojar\.com(/[^?]*)', u)
    if m:
        return 'https://stream.radiojar.com' + m.group(1)
    return u


def probe(u, dyn_meta=None):
    """True if the station looks playable. dyn_meta: metadata url for dynamic dailymotion."""
    try:
        if dyn_meta:
            req = urllib.request.Request(dyn_meta, headers={**UA, 'Referer': 'https://www.maspero.eg/stream/9'})
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                d = json.loads(r.read(65536).decode('utf-8', 'replace'))
            return 'qualities' in d
        req = urllib.request.Request(norm_url(u), headers={**UA, 'Range': 'bytes=0-2047'})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status < 400
    except urllib.error.HTTPError as e:
        return e.code < 400
    except http.client.BadStatusLine as e:
        return 'ICY' in str(e)   # shoutcast
    except Exception:
        return False


def norm_name(n):
    return re.sub(r'[^\w\u0600-\u06ff]+', '', (n or '').lower())


def norm_country(s):
    s = (s or '').lower().strip()
    s = re.sub(r'^the\s+', '', s)
    return re.sub(r'[^a-z0-9]+', ' ', s).strip()


def country_matches(prefix, cand):
    p = norm_country(prefix)
    if not p:
        return False
    code = (cand.get('countrycode') or '').lower()
    mapped = COUNTRY_CODE.get(p)
    if mapped and code == mapped.lower():
        return True
    if len(p) == 2 and code == p:
        return True
    name = norm_country(cand.get('country'))
    if not name:
        return False
    target = norm_country(COUNTRY_ALIASES.get(p, p))
    return name == target


def find_replacement(name, prefix):
    """Highest-votes radio-browser station with matching name+country that probes alive."""
    try:
        q = urllib.parse.quote(name)
        api = ('https://de1.api.radio-browser.info/json/stations/byname/'
               + q + '?limit=10&order=votes&reverse=true')
        with urllib.request.urlopen(urllib.request.Request(api, headers=UA), timeout=6) as r:
            cands = json.loads(r.read().decode())
        nn = norm_name(name)
        for c in cands:
            if norm_name(c.get('name', '')) != nn:
                continue
            if not country_matches(prefix, c):
                continue
            u = c.get('url_resolved') or c.get('url')
            if u and probe(u):
                return u
    except Exception:
        pass
    return None


def load_stations():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, encoding='utf-8') as f:
            return json.load(f)
    if not os.path.exists(DATA_GZ):
        die('bundled dataset missing (%s / %s)' % (DATA_FILE, DATA_GZ))
    with gzip.open(DATA_GZ, 'rt', encoding='utf-8') as f:
        return json.load(f)


def load_overlay():
    if not os.path.exists(OVERLAY):
        die('%s not found - refusing to run' % OVERLAY)
    with open(OVERLAY, encoding='utf-8') as f:
        overlay = json.load(f)
    missing = [k for k in REQUIRED_KEYS if k not in overlay]
    if missing:
        die('overlay.json is missing required keys %s - refusing to run' % missing)
    if not isinstance(overlay['replace'], list) or not isinstance(overlay['remove'], list) \
            or not isinstance(overlay['counts'], dict):
        die('overlay.json has unexpected types - refusing to run')
    return overlay


def read_version_json():
    try:
        with open(VERSION_FILE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def verify_safe(before, after, add_ids):
    """Every key this script does not own must survive byte-identical."""
    for k in before:
        if k in OWNED_KEYS:
            continue
        if k not in after or dump(before[k]) != dump(after[k]):
            die('internal guard: key %r would change - nothing written' % k)
    if set(after) - set(before):
        die('internal guard: unexpected new overlay keys %s - nothing written'
            % sorted(set(after) - set(before)))
    if not set(before['remove']) <= set(after['remove']):
        die('internal guard: an existing removal would be dropped - nothing written')
    if set(before['counts']) != set(after['counts']):
        die('internal guard: counts keys would change - nothing written')
    newly_removed = set(after['remove']) - set(before['remove'])
    if newly_removed & add_ids:
        die('internal guard: would remove manually added stations %s - nothing written'
            % sorted(newly_removed & add_ids))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--dry-run', action='store_true',
                    help='probe and report the planned changes, write nothing')
    ap.add_argument('--limit', type=int, default=0,
                    help='probe only the first N stations (testing only)')
    ap.add_argument('--report', metavar='PATH',
                    help='write a JSON summary of this run to PATH')
    ap.add_argument('--quiet', action='store_true', help='only print the summary')
    ap.add_argument('--max-dead-fraction', type=float, default=MAX_DEAD_FRACTION,
                    help='abort without writing if more than this share of probed stations '
                         'comes back dead (default %(default)s); raise it only for tiny test sets')
    args = ap.parse_args()
    say = (lambda *a, **k: None) if args.quiet else print

    stations = load_stations()
    overlay = load_overlay()
    prior_replace = {r['id']: r for r in overlay['replace'] if isinstance(r, dict) and r.get('id')}
    prior_remove = list(overlay['remove'])
    remove_set = set(prior_remove)
    add_ids = {a.get('id') for a in overlay['add'] if isinstance(a, dict)}
    counts = dict(overlay['counts'])

    v_overlay = overlay['version']
    v_file = read_version_json().get('version')
    if not isinstance(v_overlay, int):
        die('overlay.json version is not an integer')
    if v_file is not None and v_file != v_overlay:
        say('WARNING: version mismatch overlay=%s version.json=%s - healing to %s'
            % (v_overlay, v_file, max(v_overlay, v_file)))
    version = max(v_overlay, v_file or 0)

    try:
        with open(HEALTH_FILE, encoding='utf-8') as f:
            health = json.load(f)
        if not isinstance(health, dict):
            health = {}
    except Exception:
        health = {}
    health_before = dict(health)

    # current effective view
    for s in stations:
        r = prior_replace.get(s['id'])
        if r and r.get('stream_url'):
            s['eff_url'] = r['stream_url']
            s['eff_meta'] = (r.get('resolver') or {}).get('metadata_url')
            s['eff_alts'] = r.get('alt_urls') or []
        else:
            s['eff_url'] = s['url']
            s['eff_meta'] = (s.get('resolver') or {}).get('metadata_url')
            s['eff_alts'] = s.get('alt_urls') or []

    def is_geo(s):
        return any(h in s['eff_url'] for h in GEO_HOSTS)

    skipped_removed = 0
    skipped_added = 0
    geo = 0
    probables = []
    for s in stations:
        if s['id'] in remove_set:
            skipped_removed += 1
            continue
        if s['id'] in add_ids:
            skipped_added += 1
            continue
        if is_geo(s):
            geo += 1
            continue
        probables.append(s)
    if args.limit:
        probables = probables[:args.limit]

    say('probing %d stations (%d geo-managed skipped, %d already removed, %d manually added skipped)'
        % (len(probables), geo, skipped_removed, skipped_added))

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        results = list(ex.map(lambda s: probe(s['eff_url'], s.get('eff_meta')), probables))
    dead = []
    alive = 0
    for s, ok in zip(probables, results):
        if ok:
            alive += 1
            health[s['id']] = 0
            continue
        time.sleep(0.05)
        if probe(s['eff_url'], s.get('eff_meta')):
            alive += 1
            health[s['id']] = 0
        else:
            health[s['id']] = health.get(s['id'], 0) + 1
            dead.append(s)
    say('probed in %ds: %d alive, %d dead this run' % (time.time() - t0, alive, len(dead)))

    if probables and len(dead) / len(probables) > args.max_dead_fraction:
        die('circuit breaker: %d of %d probed stations came back dead (%.0f%%) - '
            'that looks like a network fault, not dead links. Nothing written.'
            % (len(dead), len(probables), 100.0 * len(dead) / len(probables)))

    def resolve(s):
        """Alternate link first, then a radio-browser lookup. Runs concurrently."""
        for a in s.get('eff_alts') or []:
            if probe(a):
                return s['id'], a
        if s['eff_url'].startswith('dynamic:'):
            return s['id'], None
        rid = s['id']
        return rid, find_replacement(rid.split('|', 1)[1], rid.split('|', 1)[0])

    if dead:
        say('looking for replacements for %d dead stations...' % len(dead))
        with ThreadPoolExecutor(max_workers=REPLACE_WORKERS) as ex:
            fixed_by_id = dict(ex.map(resolve, dead))
    else:
        fixed_by_id = {}

    new_replace = {rid: dict(r) for rid, r in prior_replace.items()}
    replacements = []
    to_remove = []
    for s in dead:
        rid = s['id']
        fixed = fixed_by_id.get(rid)
        if fixed:
            entry = new_replace.get(rid)
            entry = dict(entry) if entry else {'id': rid}
            entry['stream_url'] = fixed
            alts = []
            for a in [s['eff_url']] + list(s.get('eff_alts') or []):
                if a and a != fixed and a not in alts:
                    alts.append(a)
            if alts:
                entry['alt_urls'] = alts[:3]
            else:
                entry.pop('alt_urls', None)
            new_replace[rid] = entry
            health[rid] = 0
            replacements.append({'id': rid, 'from': s['eff_url'], 'to': fixed})
        elif health[rid] >= REMOVE_AFTER:
            if rid in remove_set:
                continue
            remove_set.add(rid)
            to_remove.append(rid)
            new_replace.pop(rid, None)

    new_counts = dict(counts)
    counts_changes = []
    for rid in to_remove:
        prefix = rid.split('|', 1)[0]
        if prefix in new_counts:
            new_counts[prefix] = max(0, new_counts[prefix] - 1)
            counts_changes.append({'section': prefix, 'count': new_counts[prefix]})

    new_health = {k: v for k, v in health.items() if v and k not in remove_set and k not in add_ids}

    after = dict(overlay)
    after['replace'] = list(new_replace.values())
    after['remove'] = prior_remove + to_remove
    after['counts'] = new_counts
    verify_safe(overlay, after, add_ids)

    changed = (dump(list(new_replace.values())) != dump(overlay['replace'])
               or bool(to_remove))
    new_version = version + 1 if changed else version
    after['version'] = new_version

    health_changed = (dump(new_health) != dump(health_before))

    print('')
    print('== summary ==')
    print('mode: %s' % ('DRY RUN (nothing written)' if args.dry_run else 'write'))
    print('probed: %d  alive: %d  dead: %d' % (len(probables), alive, len(dead)))
    print('replacements found: %d' % len(replacements))
    print('stations to remove: %d' % len(to_remove))
    print('overlay changed: %s   version: %d -> %d' % (changed, version, new_version))
    print('health.json changed: %s' % health_changed)
    print('carried through untouched: add(%d) counts(%d keys) parts(%d) names_index=%s'
          % (len(overlay['add']), len(overlay['counts']), len(overlay['parts']), overlay['names_index']))
    for r in replacements[:40]:
        print('  REPLACE %s\n      -> %s' % (r['id'], r['to']))
    if len(replacements) > 40:
        print('  ... %d more replacements' % (len(replacements) - 40))
    for rid in to_remove:
        print('  REMOVE %s' % rid)
    for c in counts_changes:
        print('  counts[%s] -> %d' % (c['section'], c['count']))

    if args.report:
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump({'mode': 'dry-run' if args.dry_run else 'write',
                       'probed': len(probables), 'alive': alive, 'dead': len(dead),
                       'replacements': replacements, 'removed': to_remove,
                       'dead': [{'id': s['id'], 'url': s['eff_url'],
                                 'health': health.get(s['id'], 0)} for s in dead],
                       'counts_changes': counts_changes,
                       'overlay_changed': changed, 'health_changed': health_changed,
                       'version_before': version, 'version_after': new_version,
                       'add_count': len(overlay['add']),
                       'remove_total': len(after['remove']),
                       'replace_total': len(after['replace']),
                       'counts_total': sum(new_counts.values())}, f, ensure_ascii=False, indent=1)

    if args.dry_run:
        print('\nDRY RUN: nothing written.')
        return

    if health_changed:
        with open(HEALTH_FILE, 'w', encoding='utf-8') as f:
            json.dump(new_health, f, ensure_ascii=False, sort_keys=True, separators=(',', ':'))

    if not changed:
        print('no list changes; overlay stays at version %d' % version)
        return

    with open(OVERLAY, 'w', encoding='utf-8') as f:
        json.dump(after, f, ensure_ascii=False, separators=(',', ':'))
    with open(VERSION_FILE, 'w', encoding='utf-8') as f:
        json.dump({'version': new_version,
                   'updated': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())},
                  f, separators=(',', ':'))
    print('wrote overlay.json + version.json at v%d' % new_version)


if __name__ == '__main__':
    main()
