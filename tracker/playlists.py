"""The playlist snapshot: which artists people put in their playlists for each sound, from Deezer.

Deezer closes its data to outside tools in January 2027, so this is taken once and kept. fetch() reads the
site, measure() turns what it read into one small record per sound, and match() adds MusicBrainz IDs so the
weekly part can carry on without Deezer.
"""
import json
import random
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import scene, score
from .net import Patience, side_by_side
from .sources import plain

PLAYLISTS_PER_SOUND = 400  # playlists opened per sound, most relevant first
MAINSTREAM = 50            # playlists opened per kind of general hits
SAMPLE = 300               # recently added songs looked up per sound, for their age and tempo
MATCHED = 100              # artists per sound we try to find on MusicBrainz
BLOCK = 1000               # questions between two saves
KEPT = 3                   # people who must playlist an artist outside that group for the name to be saved


class Cache:
    """A small JSON file of facts that do not change: release dates, song details, matched IDs."""

    def __init__(self, path):
        self.path = Path(path)
        self.data = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def remember(self, kind, key, fetch):
        shelf = self.data.setdefault(kind, {})
        if str(key) not in shelf:
            shelf[str(key)] = fetch()
        return shelf[str(key)]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp.replace(self.path)


def fetch(sounds, mainstream, today, deezer, cache, opened, say=print):
    """Read everything the snapshot needs.

    mainstream: searches that find playlists of general hits. opened: what was already read for this snapshot, in
    case it was cut short.
    """
    try:
        return _fetch(sounds, mainstream, today, deezer, cache, opened, say)
    finally:
        cache.save()
        opened.save()


def _fetch(sounds, mainstream, today, deezer, cache, opened, say):
    patience = Patience()

    def search(queries):  # no patience here: a search that fails would leave out a whole sound
        return side_by_side(lambda q: opened.remember("search", q, lambda: deezer.search_playlists(q)), queries)

    def each(shelf, kind, get, keys):
        """{key: answer}, without the keys whose question kept failing. Saved along the way, because it can take long."""
        keys, out = list(dict.fromkeys(keys)), {}
        for i in range(0, len(keys), BLOCK):
            answers = side_by_side(lambda key: patience(lambda: (shelf.remember(kind, key, lambda: get(key)),)), keys[i : i + BLOCK])
            out.update((key, answer[0]) for key, answer in answers.items() if answer)
            shelf.save()
            if len(keys) > BLOCK:
                say(f"    {min(i + BLOCK, len(keys))} of {len(keys)}")
        return out

    # 1. Playlists people made for each sound. Saved after every sound, because this is most of the work.
    wanted, found, contents = {}, {}, {}
    for s in sounds:
        merged = {}
        for hit in _interleave(list(search(s["queries"]).values())):
            if hit["id"] not in merged and _plausible(hit, s):
                merged[hit["id"]] = hit
        found[s["id"]] = len(merged)
        wanted[s["id"]] = dict(list(merged.items())[:PLAYLISTS_PER_SOUND])
        contents.update(each(opened, "playlist", deezer.playlist, wanted[s["id"]]))
        say(f"  {s['id']}: {found[s['id']]} playlists found")
    lists = {q: [hit for hit in hits if _plausible(hit, {})][:MAINSTREAM] for q, hits in search(mainstream).items()}
    contents.update(each(opened, "playlist", deezer.playlist, [hit["id"] for hits in lists.values() for hit in hits]))
    hits = [scene.each_once(dict(contents[h["id"]], maker=h["maker"]) for h in part if contents.get(h["id"])) for part in lists.values()]

    # 2. Keep the ones that really are this sound, judging by the artists we know are in it.
    scenes, missing, starters = {}, {}, {}
    for s in sounds:
        candidates = []
        for pid, hit in wanted[s["id"]].items():
            if contents.get(pid):
                candidates.append(dict(contents[pid], maker=hit["maker"], created=hit["created"]))
        known = scene.recognise(candidates, s["anchors"])
        missing[s["id"]] = [name for name in s["anchors"] if name not in known.values()]
        scenes[s["id"]] = scene.build_scene(candidates, known)
        say(f"  {s['id']}: kept {len(scenes[s['id']][0])} of {len(candidates)} playlists")
        if missing[s["id"]]:
            say(f"    in none of them: {', '.join(missing[s['id']])}")
        starters[s["id"]] = set(known)
    # From here on only the songs of artists who belong to the sound count, not the pop hits in between.
    strangers, own = scene.outsiders(scenes, hits, {s["id"]: set(s.get("related", [])) for s in sounds}), {}
    for sid, (playlists, _) in scenes.items():
        scenes[sid] = scene.without(playlists, strangers[sid] - starters[sid])
        own[sid] = {a for a, who in scene.makers_by_artist(scenes[sid]).items() if len(who) >= 2 or a in starters[sid]}
        say(f"  {sid}: {len(scenes[sid])} of {len(playlists)} playlists left without other music, {len(own[sid])} artists")

    # 3. Look up when everyone who matters started, and a fair sample of the songs added lately.
    recent = {sid: score.recent_spots(playlists, today) for sid, playlists in scenes.items()}
    samples = {sid: random.Random(f"{today}{sid}").sample(spots, min(SAMPLE, len(spots))) for sid, spots in recent.items()}
    cutoff = score.years_before(today, score.NEWCOMER_YEARS + 1).isoformat()
    people = [a for who in own.values() for a in sorted(who)] + [song["artist"] for spots in recent.values() for _, song in spots]
    say(f"  looking up {len(set(people))} artists")
    first = each(cache, "first_release", lambda a: deezer.first_release(a, cutoff), people)
    tracks = each(cache, "track", deezer.track, [song["track"] for sample in samples.values() for _, song in sample])
    say(f"  looked up {len(first)} artists and {len(tracks)} songs")
    patience.report(say)

    everything = [song for playlists in scenes.values() for p in playlists for song in p["songs"]]
    return {
        "date": today.isoformat(),
        "sounds": {
            sid: {
                "playlists_found": found[sid],
                "anchors_missing": missing[sid],
                "playlists": [
                    {"id": p["id"], "maker": n, "created": p["created"], "songs": [[x["track"], x["artist"], x["added"]] for x in p["songs"]]}
                    for n, p in _numbered_makers(playlists)
                ],
                "sample": [[i, x["track"], x["artist"]] for i, x in samples[sid]],
                "own": sorted(own[sid]),
            }
            for sid, playlists in scenes.items()
        },
        "names": {str(x["artist"]): x["name"] for x in everything},
        "songs": {str(x["track"]): [x["title"], x["code"]] for x in everything},
        "first_release": {str(a): d for a, d in first.items() if d},
        "tracks": {str(t): d for t, d in tracks.items() if d},
    }


def measure(raw, sounds, say=print):
    """One small record per sound: how open it is, how fast it is being playlisted, and who belongs to it."""
    today, names, out = date.fromisoformat(raw["date"]), raw["names"], {}
    started, tracks = _starts(raw, today), {int(t): d for t, d in raw["tracks"].items()}
    for s in sounds:
        got = raw["sounds"].get(s["id"])
        if not got:
            continue
        playlists = [dict(p, songs=[dict(zip(("track", "artist", "added"), x)) for x in p["songs"]]) for p in got["playlists"]]
        spots = score.recent_spots(playlists, today)
        sample = [(i, {"track": t, "artist": a}) for i, t, a in got["sample"]]
        enough = len({i for i, _ in spots}) >= score.MIN_PLAYLISTS and len(spots) >= 50
        # Some people have two pages on Deezer. Within one sound the same name is the same person.
        first, by_name = dict(started), {}
        for a in got["own"]:
            if a in first:
                by_name.setdefault(plain(names[str(a)]) or a, []).append(a)
        for pages in by_name.values():
            first.update(dict.fromkeys(pages, min(first[a] for a in pages)))
        # Some shaped a sound for years before they released anything officially. sounds.json says since when.
        began = {plain(name): f"{year}-01-01" for name, year in s.get("started", {}).items()}
        first.update({a: began[plain(names[str(a)])] for a in got["own"] if plain(names[str(a)]) in began})
        new = [name for name in s["anchors"] if any(score.is_newcomer(first.get(a), today) for a in by_name.get(plain(name), []))]
        if new:
            say(f"  {s['id']}: known from the start, yet counted as new names: {', '.join(new)}")
        # who put each artist in a playlist: ever, in the last half year, in the last year, and before that
        ever, lately, past_year, earlier = scene.makers_by_artist(playlists), defaultdict(set), defaultdict(set), defaultdict(set)
        for p in playlists:
            for song in p["songs"]:
                days = (today - score.day_of(song["added"])).days if song["added"] else 9999
                (past_year if days <= 365 else earlier)[song["artist"]].add(p["maker"])
                if days <= score.RECENT_DAYS:
                    lately[song["artist"]].add(p["maker"])
        ranked = sorted(got["own"], key=lambda a: (-len(ever[a]), -len(lately[a]), a))
        top = score.top_share(spots) if enough else None
        out[s["id"]] = {
            "playlists": len(playlists),
            "people": len({p["maker"] for p in playlists}),
            "new": score.newcomer_share(spots, first, today) if enough else None,
            "top": top and dict(top, leaders=[names[str(a)] for a in top["leaders"]]),
            "age": score.song_age(sample, tracks, today) if enough else None,
            "tempo": score.tempo(sample, tracks, *(s.get("tempo") or score.ANY_TEMPO)) if enough else None,
            "adds": score.ratio_with_range(score.playlist_adds(playlists, today)),
            "artists": [
                {
                    "name": names[str(a)],
                    "deezer": a,
                    "first": first.get(a),
                    "playlisters": len(ever[a]),
                    "lately": len(lately[a]),
                    "past_year": len(past_year[a]),
                    "earlier": len(earlier[a]),
                }
                for place, a in enumerate(ranked)
                if place < MATCHED or len(ever[a]) >= KEPT
            ],
        }
    return {"date": raw["date"], "sounds": out}


def _starts(raw, today):
    """{artist: when they started}: their first release on Deezer, or earlier if one of their songs is older.

    Old catalogues reach streaming late and would pass for new acts. The recording codes give them away.
    """
    first = {int(a): d for a, d in raw["first_release"].items()}
    for track, artist in {(x[0], x[1]) for got in raw["sounds"].values() for p in got["playlists"] for x in p["songs"]}:
        if artist in first:
            made = score.song_date({"released": first[artist], "isrc": raw["songs"][str(track)][1]}, today)
            first[artist] = min(first[artist], made.isoformat()) if made else first[artist]
    return first


def match(scenes, raw, musicbrainz, cache, say=print):
    """Add each artist's MusicBrainz ID: from a link to their Deezer page, or through their own songs.

    Never by name alone, because many of them share a name with someone else.
    """
    ids, patience = cache.data.setdefault("mbid", {}), Patience()
    people = {a["deezer"]: a["name"] for got in scenes["sounds"].values() for a in got["artists"][:MATCHED]}
    favourites = defaultdict(Counter)
    for got in raw["sounds"].values():
        for p in got["playlists"]:
            for track, artist, _ in p["songs"]:
                favourites[artist][track] += 1
    songs = {a: [raw["songs"][str(t)] for t, _ in favourites[a].most_common(3)] for a in people}

    def by_code(part):
        whose, votes = {code: a for a in part for _, code in songs[a] if code}, defaultdict(Counter)
        for r in musicbrainz.with_codes(whose) if whose else ():
            for a in {whose[c] for c in r["codes"] if c in whose}:
                named = [mbid for mbid, names in r["artists"] if plain(people[a]) in names]
                votes[a].update(named[:1] or [r["artists"][0][0]] if named or len(r["artists"]) == 1 else [])
        return votes

    def by_title(part):
        votes = defaultdict(Counter)
        for r in musicbrainz.with_titles([(people[a], [_bare(title) for title, _ in songs[a]]) for a in part]):
            for a in part:
                if plain(_bare(r["title"])) in {plain(_bare(title)) for title, _ in songs[a]} - {""}:
                    votes[a].update([mbid for mbid, names in r["artists"] if plain(people[a]) in names][:1])
        return votes

    for how, size in ((musicbrainz.linked, 50), (by_code, 15), (by_title, 12)):
        left = [a for a in people if str(a) not in ids]
        for i in range(0, len(left), size):
            part = left[i : i + size]
            for a, got in (patience(lambda: how(part)) or {}).items():
                if got:
                    ids[str(a)] = got if isinstance(got, str) else got.most_common(1)[0][0]
        cache.save()
    patience.report(say)

    pages = defaultdict(list)
    for got in scenes["sounds"].values():
        for a in got["artists"]:
            a["mbid"] = ids.get(str(a["deezer"]))
            pages[a["mbid"]].append(a)
    pages.pop(None, None)
    for same in pages.values():  # one person with two pages started when the older page did
        first = min((a["first"] for a in same if a["first"]), default=None)
        for a in same:
            a["first"] = first
    say(f"  matched {len(pages)} artists to MusicBrainz")
    return scenes


def _bare(title):
    """A song title without the guests: "Up To (feat. Gwada G)" is "Up To"."""
    return re.split(r"\s*[(\[]?\b(?:feat|ft|featuring)\b\.?", title, maxsplit=1, flags=re.I)[0].strip() or title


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
