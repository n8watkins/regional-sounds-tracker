"""Fetch one snapshot of every sound. Facts that never change are remembered in data/cache.json."""
import json
import random
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import scene, score

PLAYLISTS_PER_SOUND = 60   # playlists opened per sound, most relevant first
SAMPLE = 300               # recent playlist spots looked up per sound
NAMED = 80                 # artists per sound we may want to name on the page
LISTENED = 25              # artists per sound checked on ListenBrainz
PERIODS = ("month", "this_year", "year")


class Cache:
    """A small JSON file of facts that do not change: release dates, song details, matched IDs."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {}

    def remember(self, kind, key, fetch):
        shelf = self.data.setdefault(kind, {})
        if str(key) not in shelf:
            shelf[str(key)] = fetch()
        return shelf[str(key)]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.data, ensure_ascii=False, separators=(",", ":")))
        temp.replace(self.path)


def collect(sounds, today, deezer, musicbrainz, listenbrainz, cache, say=print):
    pool = ThreadPoolExecutor(6)

    def each(fetch, keys):
        keys = list(dict.fromkeys(keys))
        return dict(zip(keys, pool.map(fetch, keys)))

    # 1. The artists we start from.
    anchors, missing = {}, {}
    for s in sounds:
        hits = each(lambda name: cache.remember("anchor", name, lambda: deezer.find_artist(name)), s["anchors"])
        anchors[s["id"]] = {hit["id"]: hit["name"] for hit in hits.values() if hit}
        missing[s["id"]] = [name for name, hit in hits.items() if not hit]
        if missing[s["id"]]:
            say(f"  {s['id']}: not found on Deezer: {', '.join(missing[s['id']])}")

    # 2. Playlists people made for each sound.
    wanted, found = {}, {}
    for s in sounds:
        lists = each(deezer.search_playlists, s["queries"])
        merged = {}
        for hits in _interleave(list(lists.values())):
            if hits["id"] not in merged and _plausible(hits, s):
                merged[hits["id"]] = hits
        found[s["id"]] = len(merged)
        wanted[s["id"]] = dict(list(merged.items())[:PLAYLISTS_PER_SOUND])
    opened = each(deezer.playlist, [pid for w in wanted.values() for pid in w])
    cache.save()

    # 3. Keep the ones that really are this sound.
    scenes = {}
    for s in sounds:
        candidates = []
        for pid, hit in wanted[s["id"]].items():
            if opened.get(pid):
                candidates.append(dict(opened[pid], maker=hit["maker"], created=hit["created"]))
        scenes[s["id"]] = scene.build_scene(candidates, anchors[s["id"]])
        say(f"  {s['id']}: {found[s['id']]} playlists found, {len(candidates)} opened, {len(scenes[s['id']][0])} kept")
    related = {s["id"]: set(s.get("related", [])) for s in sounds}
    own = scene.own_artists(scenes, related)

    # 4. Look up a fair sample of recent additions, plus the artists we may want to name.
    samples, named = {}, {}
    for sid, (playlists, makers) in scenes.items():
        spots = score.recent_spots(playlists, today)
        rng = random.Random(f"{today}{sid}")
        samples[sid] = rng.sample(spots, min(SAMPLE, len(spots)))
        recent_makers = defaultdict(set)
        for i, song in spots:
            recent_makers[song["artist"]].add(playlists[i]["maker"])
        ranked = sorted(own[sid], key=lambda a: (-len(recent_makers[a]), -makers[a], a))
        named[sid] = ranked[:NAMED]
    cutoff = score.years_before(today, score.NEWCOMER_YEARS + 1).isoformat()
    people = [song["artist"] for sample in samples.values() for _, song in sample] + [a for n in named.values() for a in n]
    first = each(lambda a: cache.remember("first_release", a, lambda: deezer.first_release(a, cutoff)), people)
    songs = each(
        lambda t: cache.remember("track", t, lambda: deezer.track(t)),
        [song["track"] for sample in samples.values() for _, song in sample],
    )
    fans = each(deezer.fans, [a for n in named.values() for a in n])
    cache.save()
    say(f"  looked up {len(first)} artists and {len(songs)} songs")

    # 5. What each country is playing.
    charts = {}
    for country, body in each(deezer.playlist, deezer.country_charts().values()).items():
        if body:
            charts[body["title"][4:].strip()] = [{k: x[k] for k in ("track", "title", "artist", "name")} for x in body["songs"]]
    say(f"  read {len(charts)} country charts")

    # 6. How often people played the best known artists, from a second, independent site.
    top = {
        sid: sorted(own[sid], key=lambda a: (-scenes[sid][1].get(a, 0), a))[:LISTENED]
        for sid in scenes
    }
    names = {song["artist"]: song["name"] for playlists, _ in scenes.values() for p in playlists for song in p["songs"]}
    plays = _listenbrainz(sounds, top, names, musicbrainz, listenbrainz, cache, say)
    cache.save()

    return {
        "date": today.isoformat(),
        "sounds": {
            sid: {
                "playlists_found": found[sid],
                "anchors_missing": missing[sid],
                "playlists": [
                    {
                        "id": p["id"],
                        "maker": n,
                        "fans": p["fans"],
                        "created": p["created"],
                        "songs": [[x["track"], x["artist"], x["added"], x["rank"]] for x in p["songs"]],
                    }
                    for n, p in _numbered_makers(playlists)
                ],
                "sample": [[i, x["track"], x["artist"]] for i, x in samples[sid]],
                "own": sorted(own[sid]),
                "named": named[sid],
                "listened": top[sid],
            }
            for sid, (playlists, _) in scenes.items()
        },
        "names": {str(a): n for a, n in names.items()},
        "fans": {str(a): f["fans"] for a, f in fans.items() if f},
        "first_release": {str(a): d for a, d in first.items() if d},
        "tracks": {str(t): d for t, d in songs.items() if d},
        "charts": charts,
        "plays": plays,
    }


def _interleave(lists):
    """Best result of every query first, then the second best, and so on."""
    for row in range(max(map(len, lists), default=0)):
        for hits in lists:
            if row < len(hits):
                yield hits[row]


def _plausible(hit, sound):
    title = hit["title"].lower()
    return 10 <= hit["size"] <= 1000 and hit["maker"] and not any(w.lower() in title for w in sound.get("not_words", []))


def _numbered_makers(playlists):
    """Replace account numbers with 0, 1, 2...: we only need to know that two makers differ."""
    numbers = {}
    for p in playlists:
        yield numbers.setdefault(p["maker"], len(numbers)), p


def _listenbrainz(sounds, top, names, musicbrainz, listenbrainz, cache, say):
    tags = {s["id"]: (s.get("musicbrainz_tag"), s["home"]) for s in sounds}
    ids = cache.data.setdefault("mbid", {})
    fresh = [a for a in dict.fromkeys(a for artists in top.values() for a in artists) if str(a) not in ids]
    linked = musicbrainz.ids_from_deezer(fresh) if fresh else {}
    for sid, artists in top.items():
        tag, home = tags[sid]
        for a in artists:
            if str(a) not in ids:
                ids[str(a)] = linked.get(a) or musicbrainz.id_from_name(names.get(a, ""), home, tag)
    matched = {a: ids[str(a)] for artists in top.values() for a in artists if ids.get(str(a))}
    twice = {m for m, n in Counter(matched.values()).items() if n > 1}
    matched = {a: m for a, m in matched.items() if m not in twice}
    say(f"  matched {len(matched)} artists to ListenBrainz")
    listeners = listenbrainz.listeners(matched.values()) if matched else {}
    artists = {}
    for a, mbid in matched.items():
        if listeners.get(mbid, 0) >= 20:  # too few people for a trend
            row = {period: listenbrainz.artist_plays(mbid, period) for period in PERIODS}
            artists[str(a)] = dict(row, mbid=mbid, listeners=listeners[mbid])
    return {"artists": artists, "site": listenbrainz.all_plays()}
