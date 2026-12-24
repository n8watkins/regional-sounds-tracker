"""Decide which playlists really belong to a sound, starting from a few artists we know are in it.

A playlist looks like: {"id", "maker", "songs": [{"track", "artist", "name", "added"}]}
"""
from collections import Counter, defaultdict

from .sources import plain

PER_MAKER = 2         # one person's playlists should not outvote everyone else's
ONE_ARTIST_MAX = 0.4  # above this share it is a playlist about an artist, not a scene
MIN_ANCHORS = 2       # known artists a playlist needs before we look at it at all
MIN_PURITY = 0.5      # share of its songs that must come from artists of the scene
MOSTLY_HERE = 0.6     # share of an artist's playlisting that must happen in the scene to count as its own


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
    pool = [
        p
        for p in playlists
        if len(p["songs"]) >= 10
        and top_artist_share(p) <= ONE_ARTIST_MAX
        and len({s["artist"] for s in p["songs"]} & anchors) >= MIN_ANCHORS
    ]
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
    accepted = _cap_per_maker(accepted)
    makers = makers_by_artist(accepted)
    return accepted, {a: len(who) for a, who in makers.items()}


def _cap_per_maker(playlists):
    seen, out = Counter(), []
    for p in sorted(playlists, key=lambda p: -p.get("fans", 0)):
        if seen[p["maker"]] < PER_MAKER:
            seen[p["maker"]] += 1
            out.append(p)
    return out


def own_artists(scenes, related=None):
    """For each sound, the artists who belong to it rather than to pop music in general.

    scenes: {sound: (accepted playlists, {artist: makers})}. An artist counts for a sound when at least two
    people playlist them there and most of their playlisting happens there. Someone who turns up everywhere
    at the same rate belongs to no sound. related: {sound: set of sounds that share artists with it},
    which do not count against each other.
    """
    related = related or {}
    rate = {}
    for sound, (playlists, makers) in scenes.items():
        total = len({p["maker"] for p in playlists}) or 1
        rate[sound] = {a: n / total for a, n in makers.items()}
    own = {}
    for sound, (_, makers) in scenes.items():
        others = [r for s, r in rate.items() if s != sound and s not in related.get(sound, ())]
        own[sound] = {
            a
            for a, r in rate[sound].items()
            if makers[a] >= 2 and r >= MOSTLY_HERE * (r + sum(o.get(a, 0) for o in others))
        }
    return own
