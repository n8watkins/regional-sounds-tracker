"""Snapshot in, table rows out: one row per sound, and the new names worth hearing in each."""
from collections import defaultdict
from datetime import date
from statistics import median

from . import score

NAMES_SHOWN = 8


def build(snapshot, sounds):
    today = date.fromisoformat(snapshot["date"])
    first = {int(a): d for a, d in snapshot["first_release"].items()}
    tracks = {int(t): d for t, d in snapshot["tracks"].items()}
    names, fans = snapshot["names"], snapshot["fans"]
    now_key, before_key = score.periods_to_compare(today)
    measured, people = {}, []

    for s in sounds:
        got = snapshot["sounds"].get(s["id"])
        if not got:
            continue
        playlists = [
            dict(p, songs=[dict(zip(("track", "artist", "added", "rank"), x)) for x in p["songs"]]) for p in got["playlists"]
        ]
        spots = score.recent_spots(playlists, today)
        sample = [(i, {"track": t, "artist": a}) for i, t, a in got["sample"]]
        enough = len(playlists) >= score.MIN_PLAYLISTS and len(sample) >= 50
        listened = [snapshot["plays"]["artists"][str(a)] for a in got["listened"] if str(a) in snapshot["plays"]["artists"]]
        site = snapshot["plays"]["site"]
        measured[s["id"]] = {
            "playlists": len(playlists),
            "people": len({p["maker"] for p in playlists}),
            "new": score.newcomer_share(sample, first, today) if enough else None,
            "top": score.top_share(spots) if enough else None,
            "age": score.song_age(sample, tracks, today) if enough else None,
            "tempo": score.tempo(sample, tracks, *s["tempo"]) if enough else None,
            "adds": score.playlist_adds(playlists, today),
            "plays": score.plays_growth(listened, now_key, before_key, site),
            "lately": score.plays_growth(listened, "month", now_key, site) if now_key != "month" else None,
            "charts": _charts(snapshot["charts"], set(got["own"]), s["home_names"]),
        }
        people += _new_names(s["id"], playlists, spots, got, first, names, fans, today)

    # Playlists lose old songs over time, which makes every sound look busier now than before.
    # Comparing each sound with all of them together takes that shared effect out.
    everyone = score.ratio_with_range([p for m in measured.values() for p in m["adds"]])
    typical_new = median([m["new"]["value"] for m in measured.values() if m["new"]] or [0])

    rows = []
    for s in sounds:
        m = measured.get(s["id"])
        if not m:
            continue
        adds = score.ratio_with_range(m["adds"])
        if adds and everyone:
            adds = {k: (v if k == "n" else v / everyone["value"]) for k, v in adds.items()}
        else:
            adds = None
        signals = [score.direction(m["plays"]), score.direction(adds)]
        row = {
            "sound": s["id"],
            "name": s["name"],
            "home": ", ".join(s["home_names"]),
            "growth": score.growth_verdict(signals),
            "room": score.room_verdict(m["new"], typical_new),
            "playlists": m["playlists"],
            "people": m["people"],
            "charts_home": m["charts"]["home"],
            "charts_abroad": len(m["charts"]["abroad"]),
            "chart_countries": ", ".join(m["charts"]["abroad"]),
        }
        _spread(row, "new", m["new"], percent=True)
        _spread(row, "top5", m["top"], percent=True)
        _spread(row, "plays", m["plays"], change=True)
        _spread(row, "lately", m["lately"], change=True)
        _spread(row, "adds", adds, change=True)
        row["top5_names"] = ", ".join(names.get(str(a), "?") for a in (m["top"] or {}).get("leaders", []))
        row["song_months"] = m["age"] and round(m["age"]["median_months"])
        row["songs_under_a_year"] = m["age"] and round(100 * m["age"]["under_a_year"])
        row["bpm"] = m["tempo"] and round(m["tempo"]["middle"])
        row["bpm_low"] = m["tempo"] and round(m["tempo"]["low"])
        row["bpm_high"] = m["tempo"] and round(m["tempo"]["high"])
        rows.append(row)
    return {"date": snapshot["date"], "typical_new": round(100 * typical_new), "sounds": rows, "people": people}


def _spread(row, key, m, percent=False, change=False):
    """Write value, low, high and n. percent: 0.31 becomes 31. change: a ratio of 1.2 becomes +20."""
    turn = (lambda v: round(100 * v)) if percent else (lambda v: round(100 * (v - 1)))
    for part in ("value", "low", "high"):
        row[key if part == "value" else f"{key}_{part}"] = turn(m[part]) if m else None
    row[f"{key}_n"] = m["n"] if m else None


def _charts(charts, own, home_names):
    counts = {country: sum(x["artist"] in own for x in songs) for country, songs in charts.items()}
    home = [counts[c] for c in home_names if c in counts]
    abroad = sorted((c for c, n in counts.items() if n and c not in home_names), key=lambda c: (-counts[c], c))
    return {"home": max(home) if home else None, "abroad": abroad}


def _new_names(sound, playlists, spots, got, first, names, fans, today):
    """Newcomers of this scene, by how many different people added them lately."""
    own, added = set(got["own"]), defaultdict(set)
    for i, song in spots:
        added[song["artist"]].add(playlists[i]["maker"])
    fresh = [a for a in got["named"] if a in own and score.is_newcomer(first.get(a), today)]
    fresh.sort(key=lambda a: (-len(added[a]), fans.get(str(a), 0)))
    return [
        {
            "sound": sound,
            "artist": names.get(str(a), "?"),
            "first_release": first[a][:7],
            "added_by": len(added[a]),
            "fans": fans.get(str(a)),
            "link": f"https://www.deezer.com/artist/{a}",
        }
        for a in fresh[:NAMES_SHOWN]
    ]
