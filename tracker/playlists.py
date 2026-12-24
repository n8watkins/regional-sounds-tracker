"""The playlist snapshot: which artists people put in their playlists for each sound, from Deezer.

Deezer closes its data to outside tools in January 2027, so this is taken once and kept. fetch() reads the
site, measure() turns what it read into one small record per sound, and match() adds MusicBrainz IDs so the
weekly part can carry on without Deezer.
"""
import json
import random
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from . import scene, score
from .net import Patience

PLAYLISTS_PER_SOUND = 100  # playlists opened per sound, most relevant first
SAMPLE = 300               # recent playlist spots looked up per sound
MATCHED = 100              # artists per sound we try to find on MusicBrainz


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


def fetch(sounds, today, deezer, cache, say=print):
    pool = ThreadPoolExecutor(6)
    try:
        return _fetch(sounds, today, deezer, cache, say, pool)
    finally:
        pool.shutdown(cancel_futures=True)  # after a failure, do not go on asking what is still in line


def _fetch(sounds, today, deezer, cache, say, pool):
    patience = Patience()

    def each(get, keys):
        """{key: answer}, without the keys whose question kept failing."""
        keys = list(dict.fromkeys(keys))
        answers = pool.map(lambda key: patience(lambda: (get(key),)), keys)
        return {key: answer[0] for key, answer in zip(keys, answers) if answer}

    # 1. Playlists people made for each sound.
    wanted, found = {}, {}
    for s in sounds:
        lists = each(deezer.search_playlists, s["queries"])
        merged = {}
        for hit in _interleave(list(lists.values())):
            if hit["id"] not in merged and _plausible(hit, s):
                merged[hit["id"]] = hit
        found[s["id"]] = len(merged)
        wanted[s["id"]] = dict(list(merged.items())[:PLAYLISTS_PER_SOUND])
    opened = each(deezer.playlist, [pid for w in wanted.values() for pid in w])
    cache.save()

    # 2. Keep the ones that really are this sound, judging by the artists we know are in it.
    scenes, missing = {}, {}
    for s in sounds:
        candidates = []
        for pid, hit in wanted[s["id"]].items():
            if opened.get(pid):
                candidates.append(dict(opened[pid], maker=hit["maker"], created=hit["created"]))
        known = scene.recognise(candidates, s["anchors"])
        missing[s["id"]] = [name for name in s["anchors"] if name not in known.values()]
        scenes[s["id"]] = scene.build_scene(candidates, known)
        say(f"  {s['id']}: {found[s['id']]} playlists found, {len(candidates)} opened, {len(scenes[s['id']][0])} kept")
        if missing[s["id"]]:
            say(f"    in none of them: {', '.join(missing[s['id']])}")
    own = scene.own_artists(scenes, {s["id"]: set(s.get("related", [])) for s in sounds})

    # 3. Look up when every artist of a scene started, and a fair sample of what was added lately.
    samples = {}
    for sid, (playlists, _) in scenes.items():
        spots = score.recent_spots(playlists, today)
        samples[sid] = random.Random(f"{today}{sid}").sample(spots, min(SAMPLE, len(spots)))
    cutoff = score.years_before(today, score.NEWCOMER_YEARS + 1).isoformat()
    people = [song["artist"] for sample in samples.values() for _, song in sample] + [a for who in own.values() for a in sorted(who)]
    first = each(lambda a: cache.remember("first_release", a, lambda: deezer.first_release(a, cutoff)), people)
    cache.save()
    songs = each(
        lambda t: cache.remember("track", t, lambda: deezer.track(t)),
        [song["track"] for sample in samples.values() for _, song in sample],
    )
    cache.save()
    say(f"  looked up {len(first)} artists and {len(songs)} songs")
    patience.report(say)

    return {
        "date": today.isoformat(),
        "sounds": {
            sid: {
                "playlists_found": found[sid],
                "anchors_missing": missing[sid],
                "playlists": [
                    {"id": p["id"], "maker": n, "songs": [[x["track"], x["artist"], x["added"]] for x in p["songs"]]}
                    for n, p in _numbered_makers(playlists)
                ],
                "sample": [[i, x["track"], x["artist"]] for i, x in samples[sid]],
                "own": sorted(own[sid]),
            }
            for sid, (playlists, _) in scenes.items()
        },
        "names": {str(x["artist"]): x["name"] for playlists, _ in scenes.values() for p in playlists for x in p["songs"]},
        "first_release": {str(a): d for a, d in first.items() if d},
        "tracks": {str(t): d for t, d in songs.items() if d},
    }


def measure(raw, sounds):
    """One small record per sound: how open it is, how fast it is being playlisted, and who belongs to it."""
    today = date.fromisoformat(raw["date"])
    first = {int(a): d for a, d in raw["first_release"].items()}
    tracks = {int(t): d for t, d in raw["tracks"].items()}
    names, out = raw["names"], {}
    for s in sounds:
        got = raw["sounds"].get(s["id"])
        if not got:
            continue
        playlists = [dict(p, songs=[dict(zip(("track", "artist", "added"), x)) for x in p["songs"]]) for p in got["playlists"]]
        spots = score.recent_spots(playlists, today)
        sample = [(i, {"track": t, "artist": a}) for i, t, a in got["sample"]]
        enough = len(playlists) >= score.MIN_PLAYLISTS and len(sample) >= 50
        # who put each artist in a playlist: ever, in the last half year, in the last year, and before that
        ever, lately, past_year, earlier = scene.makers_by_artist(playlists), defaultdict(set), defaultdict(set), defaultdict(set)
        for p in playlists:
            for song in p["songs"]:
                days = (today - score.day_of(song["added"])).days if song["added"] else 9999
                (past_year if days <= 365 else earlier)[song["artist"]].add(p["maker"])
                if days <= score.RECENT_DAYS:
                    lately[song["artist"]].add(p["maker"])
        top = score.top_share(spots) if enough else None
        out[s["id"]] = {
            "playlists": len(playlists),
            "people": len({p["maker"] for p in playlists}),
            "new": score.newcomer_share(sample, first, today) if enough else None,
            "top": top and dict(top, leaders=[names[str(a)] for a in top["leaders"]]),
            "age": score.song_age(sample, tracks, today) if enough else None,
            "tempo": score.tempo(sample, tracks, *(s.get("tempo") or score.ANY_TEMPO)) if enough else None,
            "adds": score.playlist_adds(playlists, today),
            "artists": sorted(
                (
                    {
                        "name": names[str(a)],
                        "deezer": a,
                        "first": first.get(a),
                        "playlisters": len(ever[a]),
                        "lately": len(lately[a]),
                        "past_year": len(past_year[a]),
                        "earlier": len(earlier[a]),
                    }
                    for a in got["own"]
                ),
                key=lambda a: (-a["playlisters"], -a["lately"], a["deezer"]),
            ),
        }
    # Playlists lose old songs over time, which makes every sound look busier now than before.
    # Comparing each sound with all of them together takes that shared effect out.
    everyone = score.ratio_with_range([pair for m in out.values() for pair in m["adds"]])
    for m in out.values():
        adds = score.ratio_with_range(m["adds"])
        m["adds"] = {k: v if k == "n" else v / everyone["value"] for k, v in adds.items()} if adds and everyone else None
    return {"date": raw["date"], "sounds": out}


def match(scenes, sounds, musicbrainz, cache, say=print):
    """Add each artist's MusicBrainz ID where one can be found without guessing."""
    ids, patience = cache.data.setdefault("mbid", {}), Patience()
    wanted = {s["id"]: scenes["sounds"][s["id"]]["artists"] for s in sounds if s["id"] in scenes["sounds"]}
    linked = musicbrainz.ids_from_deezer(list(dict.fromkeys(a["deezer"] for who in wanted.values() for a in who if str(a["deezer"]) not in ids)))
    ids.update({str(a): m for a, m in linked.items()})
    for s in sounds:
        for a in wanted.get(s["id"], [])[:MATCHED]:
            if str(a["deezer"]) not in ids:
                answer = patience(lambda: (musicbrainz.id_from_name(a["name"], s["home"], s.get("musicbrainz_tag")),))
                if answer:
                    ids[str(a["deezer"])] = answer[0]
        cache.save()
    patience.report(say)
    claimed = defaultdict(set)
    for who in wanted.values():
        for a in who:
            a["mbid"] = ids.get(str(a["deezer"]))
            claimed[a["mbid"]].add(a["deezer"])
    for who in wanted.values():
        for a in who:
            if len(claimed[a["mbid"]]) > 1:  # two Deezer artists cannot both be the same person here
                a["mbid"] = None
    say(f"  matched {len(claimed) - (None in claimed)} artists to MusicBrainz")
    return scenes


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
