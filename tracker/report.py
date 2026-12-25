"""Turn the playlist snapshot and one week's numbers into rows: one list for each part of the page."""
from calendar import monthrange
from datetime import date
from statistics import median

from . import countries, score, weekly

NAMES_SHOWN = 8
ADDS_LAST = 120       # days the playlist snapshot still says something about growth
PLAYLISTS_LAST = 270  # days it still says who gets in; after that, listeners are used instead


def build(scenes, week, sounds, past=()):
    """past: the records of the weeks before this one, oldest first."""
    today, taken = date.fromisoformat(week["date"]), date.fromisoformat(scenes["date"])
    age, arrivals = (today - taken).days, weekly.still_here([*past, week], scenes)
    listening, heard_before = week["listening"], [w["listening"] for w in past]
    pairs, measured = score.now_and_before(listening, heard_before), {}
    for s in sounds:
        got = scenes["sounds"].get(s["id"])
        if not got:
            continue
        chosen = listening["chosen"].get(s["id"], [])
        first = {a["mbid"]: a["first"] for a in got["artists"] if a.get("mbid") in chosen}
        first.update({a["mbid"]: a["first"] for a in arrivals if a["sound"] == s["id"] and a["mbid"] not in first})
        lately = lambda m: listening["artists"].get(m, {}).get("quarter", [0])[0]
        read = week["readers"].get(s["id"])
        measured[s["id"]] = {
            "listeners": score.listeners_growth([pairs[m] for m in chosen if m in pairs]),
            "readers": score.readers_growth(read["weeks"], read["others"]) if read else None,
            "adds": got["adds"] if age <= ADDS_LAST else None,
            "new": got["new"],
            "new_listeners": score.newcomer_listeners([(day, lately(m)) for m, day in first.items()], today),
        }
    for key in ("listeners", "adds"):
        for sound, m in score.against_typical({sound: m[key] for sound, m in measured.items()}).items():
            measured[sound][key] = m
    basis = "new" if age <= PLAYLISTS_LAST else "new_listeners"
    typical = median([m[basis]["value"] for m in measured.values() if m[basis]] or [0])

    rows = []
    for s in sounds:
        if s["id"] not in measured:
            continue
        m, got = measured[s["id"]], scenes["sounds"][s["id"]]
        abroad, home = _charts(week["charts"], s)
        heard = got["tempo"]
        tempo = s.get("tempo") or ([round(heard["low"]), round(heard["high"])] if heard else [None, None])
        row = {
            "sound": s["id"],
            "name": s["name"],
            "home": ", ".join(map(countries.name, s["home"])),
            "about": s["about"],
            "origin": s["origin"],
            "tempo_low": tempo[0],
            "tempo_high": tempo[1],
            "growth": score.growth_verdict([score.direction(m[k]) for k in ("listeners", "readers", "adds")]),
            "room": score.room_verdict(m[basis], typical),
            "playlists": got["playlists"],
            "people": got["people"],
            "charts_home": home,
            "charts_abroad": len(abroad) if week["charts"] else None,
            "chart_countries": ", ".join(abroad),
        }
        for key in ("listeners", "readers", "adds"):
            _spread(row, key, m[key], lambda v: round(100 * (v - 1)))
        for key, value in (("new", m[basis]), ("top5", got["top"]), ("new_listeners", m["new_listeners"])):
            _spread(row, key, value, lambda v: round(100 * v))
        row["new_names"] = m[basis] and m[basis]["names"]
        row["top5_names"] = ", ".join((got["top"] or {}).get("leaders", []))
        row["song_months"] = got["age"] and round(got["age"]["median_months"])
        row["songs_under_a_year"] = got["age"] and round(100 * got["age"]["under_a_year"])
        rows.append(row)
    _, now, before = score.stretches(listening, heard_before) or (None, None, None)
    first_and_last = lambda span: [score.day_of(span[0]).isoformat(), score.day_of(span[1] - 1).isoformat()] if span else [None, None]
    summary = {
        "date": week["date"],
        "playlists_date": scenes["date"],
        **dict(zip(("heard_from", "heard_to", "before_from", "before_to"), first_and_last(now) + first_and_last(before))),
        "sounds": len(rows),
        "measured": sum("not enough data" not in (r["growth"], r["room"]) for r in rows),
        "playlists": sum(r["playlists"] for r in rows),
        "adds_too_old": age > ADDS_LAST,
        "room_from": "playlists" if basis == "new" else "listeners",
        "typical_new": round(100 * typical),
    }
    return {
        "summary": [summary],
        "sounds": rows,
        "people": [p for s in sounds if s["id"] in measured for p in _new_names(s["id"], scenes, arrivals, today)],
        "interest": [
            {"sound": sound, "month": month, "readers": round(n / monthrange(int(month[:4]), int(month[5:]))[1], 1)}
            for sound, read in week["readers"].items()
            for month, n in read["months"].items()
        ],
        "reports": [dict(r, sound=s["id"]) for s in sounds if s["id"] in measured for r in s.get("reports", [])],
    }


def _spread(row, key, m, turn):
    for part in ("value", "low", "high"):
        row[key if part == "value" else f"{key}_{part}"] = turn(m[part]) if m else None
    row[f"{key}_n"] = m["n"] if m else None


def _charts(charts, sound):
    """Countries abroad with a song in the top 100, most songs first, and the number of songs at home."""
    count = {country: len({(song, place) for sid, _, song, place in hits if sid == sound["id"]}) for country, hits in charts.items()}
    home = [count[c] for c in sound["home"] if c in count]
    abroad = sorted((c for c, n in count.items() if n and c not in sound["home"]), key=lambda c: (-count[c], c))
    return [countries.name(c) for c in abroad], sum(home) if home else None


def _new_names(sound, scenes, arrivals, today):
    """Newcomers of a sound, and why each is listed: people adding them, or a release with someone known."""
    added = [a for a in scenes["sounds"][sound]["artists"] if a["lately"] and score.is_newcomer(a["first"], today)]
    added.sort(key=lambda a: (-a["lately"], -a["playlisters"], a["name"]))
    came = sorted((a for a in arrivals if a["sound"] == sound), key=lambda a: a["date"], reverse=True)
    shown = [
        {
            "sound": sound,
            "artist": a["name"],
            "first_release": a["first"][:7],
            "first_from": "Deezer",
            "why": f"added by {a['lately']} playlist makers" if a["lately"] > 1 else "added by 1 playlist maker",
            "link": f"https://www.deezer.com/artist/{a['deezer']}",
        }
        for a in added[:NAMES_SHOWN]
    ]
    return shown + [
        {
            "sound": sound,
            "artist": a["name"],
            "first_release": a["first"][:7],
            "first_from": "MusicBrainz",  # knows few releases of many sounds, so the real first one may be older
            "why": f"released \u201c{a['title']}\u201d with {a['with']}",
            "link": f"https://listenbrainz.org/artist/{a['mbid']}/",
        }
        for a in came[:NAMES_SHOWN]
    ]
