"""Decide which playlists really belong to a sound, starting from a few artists we know are in it.

A playlist looks like: {"id", "maker", "songs": [{"track", "artist", "name", "added"}]}
"""
from collections import Counter, defaultdict

from .sources import plain

PER_MAKER = 2         # one person's playlists should not outvote everyone else's
ONE_ARTIST_MAX = 0.4  # above this share it is a playlist about an artist, not a scene
MIN_ANCHORS = 2       # known artists a playlist needs before we look at it at all
MIN_PURITY = 0.5      # share of its songs that must come from artists of the scene
COPY = 0.3            # two playlists that have more than this much of all their songs in common are one list
MOSTLY_HERE = 0.6     # share of an artist's playlisting that must happen in the scene to belong to it
SISTER = 0.67         # how often someone must be playlisted here, compared with a related sound, to belong here too


def top_artist_share(playlist):
    counts = Counter(s["artist"] for s in playlist["songs"])
    return max(counts.values()) / len(playlist["songs"]) if playlist["songs"] else 1.0


def purity(playlist, members):
    return sum(s["artist"] in members for s in playlist["songs"]) / len(playlist["songs"])


def makers_by_artist(playlists):
    makers = defaultdict(set)
    for p in playlists:
        for s in p["songs"]:
            makers[s["artist"]].add(p["maker"])
    return makers


def recognise(playlists, names):
    """{artist id: name} for the artists we start from, found inside the playlists made for their own sound.

    Many of them share a name with someone more famous elsewhere, so a search by name would often pick the
    wrong person. The one meant is the one most of these playlists hold.
    """
    seen = defaultdict(Counter)
    for p in playlists:
        for artist, name in {(s["artist"], plain(s["name"])) for s in p["songs"]}:
            seen[name][artist] += 1
    return {seen[plain(n)].most_common(1)[0][0]: n for n in names if plain(n) in seen}


def build_scene(playlists, anchors, rounds=5):
    """Return (accepted playlists, {artist: how many different people playlist them}).

    Round 1 keeps playlists with at least two known artists. Artists who turn up in several people's
    playlists then count as part of the scene, and playlists that are mostly other music drop out.
    Repeats until nothing changes.
    """
    anchors = set(anchors)
    pool = each_once(
        p
        for p in playlists
        if len(p["songs"]) >= 10
        and top_artist_share(p) <= ONE_ARTIST_MAX
        and len({s["artist"] for s in p["songs"]} & anchors) >= MIN_ANCHORS
    )
    accepted, makers = pool, {}
    for _ in range(rounds):
        makers = makers_by_artist(accepted)
        total = len({p["maker"] for p in accepted})
        needed = max(2, round(0.05 * total))
        members = anchors | {a for a, who in makers.items() if len(who) >= needed}
        kept = [p for p in pool if purity(p, members) >= MIN_PURITY]
        if {p["id"] for p in kept} == {p["id"] for p in accepted}:
            break
        accepted = kept
    makers = makers_by_artist(accepted)
    return accepted, {a: len(who) for a, who in makers.items()}


def each_once(playlists):
    """Drop near copies, and more than a few lists by one person, keeping the most followed ones.

    Some lists are posted again and again under many accounts to collect plays. Counted one by one, they would
    outvote everyone else and make the numbers look far more certain than they are.
    """
    seen, out, contents = Counter(), [], []
    for p in sorted(playlists, key=lambda p: -p.get("fans", 0)):
        songs = {s["track"] for s in p["songs"]}
        copy = any(len(songs & other) > COPY * len(songs | other) for other in contents)
        if not copy and seen[p["maker"]] < PER_MAKER:
            seen[p["maker"]] += 1
            out.append(p)
            contents.append(songs)
    return out


def outsiders(scenes, mainstream=(), related=None):
    """{sound: artists on its playlists who belong to other music}, like the pop stars on every party list.

    scenes: {sound: (accepted playlists, {artist: makers})}. mainstream: lists of playlists of general hits, one per
    kind of music. An artist belongs to a sound when most of their playlisting happens there, compared with the
    other sounds and with the kind of general hits they are in most. related: {sound: sounds that share artists with
    it}. Someone can belong to two related sounds, but not to the one where they are clearly less at home.
    """
    related, rate = related or {}, {}
    for sound, (playlists, makers) in scenes.items():
        total = len({p["maker"] for p in playlists}) or 1
        rate[sound] = {a: n / total for a, n in makers.items()}
    hits = Counter()
    for playlists in mainstream:
        total = len({p["maker"] for p in playlists}) or 1
        for artist, makers in makers_by_artist(playlists).items():
            hits[artist] = max(hits[artist], len(makers) / total)
    out = {}
    for sound, here in rate.items():
        sisters = related.get(sound, set())
        elsewhere = lambda a: hits[a] + sum(r.get(a, 0) for s, r in rate.items() if s != sound and s not in sisters)
        sister = lambda a: max((rate[s].get(a, 0) for s in sisters if s in rate), default=0)
        out[sound] = {a for a, r in here.items() if r < MOSTLY_HERE * (r + elsewhere(a)) or r < SISTER * sister(a)}
    return out


def without(playlists, strangers):
    """The playlists without the songs of these artists, and without the playlists that mostly held such songs."""
    out = []
    for p in playlists:
        songs = [s for s in p["songs"] if s["artist"] not in strangers]
        if len(songs) >= MIN_PURITY * len(p["songs"]):
            out.append(dict(p, songs=songs))
    return out
