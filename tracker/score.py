"""Turn a snapshot into answers: is each sound growing, and do new names get in?

Everything here is plain arithmetic on a snapshot, so it can be tested without the internet.
Every estimate from a sample comes with a range, because small scenes give small numbers.
"""
import math
import random
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from statistics import median

NEWCOMER_YEARS = 3    # first release at most this long ago
RECENT_DAYS = 180     # "recent" playlist adds
KEEPER_DAYS = 455     # a playlist that still holds songs this old does not throw old songs away
MIN_PLAYLISTS = 8     # fewer than this and we say so instead of scoring
PER_PLAYLIST = 40     # adds counted per playlist, so one huge playlist cannot speak for a scene
MIN_NEW = 3           # with fewer new names than this among the artists people play, their share says nothing
MIN_LISTENERS = 60    # fewest listeners, added up over the artists of a sound, before we compare periods
SAME_PEOPLE = 3       # one listener turned up with two to three artists of a scene in the scenes we checked
WIDE = 2.0            # a range whose top is more than this many times its bottom answers nothing
WEEKS = 13            # weeks of Wikipedia reading compared with the same number of weeks before
MIN_READERS = 300     # fewest article views in either stretch before we compare them
MIN_YARDSTICKS = 8    # other articles needed to know what an ordinary change looks like
ANY_TEMPO = (80, 125) # where to look for the beat of a sound whose usual tempo we do not know


def years_before(day, years):
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


def day_of(timestamp):
    return datetime.fromtimestamp(timestamp, timezone.utc).date()


def song_date(track, today):
    """Best guess at when a song first came out.

    Reissues and compilations carry a late release date. The recording code (ISRC) holds the year it was
    registered, so when that is earlier we trust it instead. Songs due next year already carry next year's code.
    """
    released = _parse(track.get("released"))
    code = (track.get("isrc") or "").replace("-", "")
    if len(code) == 12 and code[5:7].isdigit():
        yy = int(code[5:7])
        year = 2000 + yy if yy <= today.year % 100 + 1 else 1900 + yy
        if year >= 1950 and (released is None or year < released.year):
            return date(year, 7, 1)
    return released


def _parse(text):
    try:
        found = date.fromisoformat((text or "")[:10])
    except ValueError:
        return None
    return found if found.year >= 1900 else None


def is_newcomer(first_release, today):
    first = _parse(first_release)
    return first is not None and first >= years_before(today, NEWCOMER_YEARS)


def recent_spots(playlists, today):
    """[(playlist index, song)]: each playlist's newest songs, as long as they went in within RECENT_DAYS.

    Songs that went in at the same moment are taken in a fixed but random order. Deezer's own numbers would not do:
    they grow with time, so the oldest songs would always come first.
    """
    since = today - timedelta(days=RECENT_DAYS)
    shuffled = lambda track: track * 2654435761 % 2**32
    out = []
    for i, p in enumerate(playlists):
        fresh = [s for s in p["songs"] if s["added"] and day_of(s["added"]) >= since]
        out += [(i, s) for s in sorted(fresh, key=lambda s: (-s["added"], shuffled(s["track"])))[:PER_PLAYLIST]]
    return out


def share_with_range(groups, rounds=1000, seed=7):
    """Share of hits over groups [(hits, total)], with a 90% range from redrawing whole groups.

    Songs in one playlist are chosen by one person, so whole playlists are redrawn, not single songs.
    """
    groups = [g for g in groups if g[1]]
    total = sum(t for _, t in groups)
    if not total:
        return None
    value = sum(h for h, _ in groups) / total
    rng = random.Random(seed)
    draws = []
    for _ in range(rounds):
        pick = [groups[rng.randrange(len(groups))] for _ in groups]
        draws.append(sum(h for h, _ in pick) / sum(t for _, t in pick))
    draws.sort()
    return {"value": value, "low": draws[int(0.05 * rounds)], "high": draws[int(0.95 * rounds) - 1], "n": total}


def newcomer_share(sample, first_release, today):
    """Share of recent playlist spots held by artists whose first release is under three years old.

    sample: [(playlist index, song)]; artists we could not date are left out and counted.
    """
    groups, unknown, names = {}, 0, set()
    for i, s in sample:
        first = first_release.get(s["artist"])
        if not first:
            unknown += 1
            continue
        h, t = groups.get(i, (0, 0))
        groups[i] = (h + is_newcomer(first, today), t + 1)
        names |= {s["artist"]} if is_newcomer(first, today) else set()
    out = share_with_range(list(groups.values()))
    if out:
        out.update(unknown=unknown, names=len(names))
    return out


def top_share(spots, k=5):
    """Share of recent spots held by the k most playlisted artists."""
    counts = Counter(s["artist"] for _, s in spots)
    leaders = {a for a, _ in counts.most_common(k)}
    groups = {}
    for i, s in spots:
        h, t = groups.get(i, (0, 0))
        groups[i] = (h + (s["artist"] in leaders), t + 1)
    out = share_with_range(list(groups.values()))
    if out:
        out["leaders"] = [a for a, _ in counts.most_common(k)]
    return out


def song_age(sample, tracks, today):
    """Median age in months of recently added songs, and the share released in the last year."""
    ages = []
    for _, s in sample:
        when = song_date(tracks.get(s["track"]) or {}, today)
        if when:
            ages.append(max(0, (today - when).days) / 30.44)
    if not ages:
        return None
    return {"median_months": median(ages), "under_a_year": sum(a <= 12 for a in ages) / len(ages), "n": len(ages)}


def tempo(sample, tracks, low, high):
    """Measured tempo. Counting software often hears half or double time, so fold toward the known range."""
    middle = (low + high) / 2
    values = []
    for t in {s["track"] for _, s in sample}:
        bpm = (tracks.get(t) or {}).get("bpm") or 0
        if bpm > 40:
            values.append(min((bpm / 2, bpm, bpm * 2), key=lambda b: abs(math.log(b / middle))))
    if len(values) < 15:
        return None
    values.sort()
    cut = lambda q: values[int(q * (len(values) - 1))]
    return {"middle": median(values), "low": cut(0.25), "high": cut(0.75), "n": len(values)}


def playlist_adds(playlists, today):
    """Songs added in the last 90 days and in the nine months before, per playlist.

    Only playlists that were there all along and still hold old songs are used. Others delete old songs, which
    would make every sound look as if it were growing. And many are copies that came with the dates of the list
    they were made from and then stood still, which would make a sound look as if it were dying.
    """
    there = (today - timedelta(days=KEEPER_DAYS)).isoformat()
    pairs = []
    for p in playlists:
        days = [(today - day_of(s["added"])).days for s in p["songs"] if s["added"]]
        if days and max(days) >= KEEPER_DAYS and "2000" < p["created"] <= there:
            now, before = sum(d <= 90 for d in days), sum(90 < d <= 365 for d in days)
            weight = min(1, PER_PLAYLIST / max(1, now + before))
            pairs.append((weight * now, weight * before))
    return pairs


def ratio_with_range(pairs, scale=275 / 90, rounds=1000, seed=11):
    """Rate now over rate before, with a 90% range from redrawing whole playlists."""
    pairs = [p for p in pairs if sum(p)]
    now, before = sum(a for a, _ in pairs), sum(b for _, b in pairs)
    if len(pairs) < MIN_PLAYLISTS or now + before < 60 or not before:
        return None
    rng = random.Random(seed)
    draws = []
    for _ in range(rounds):
        pick = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        a, b = sum(x for x, _ in pick), sum(y for _, y in pick)
        draws.append(a / max(1, b) * scale)
    draws.sort()
    return {
        "value": now / before * scale,
        "low": draws[int(0.05 * rounds)],
        "high": draws[int(0.95 * rounds) - 1],
        "n": len(pairs),
    }


def stretches(listening, past=()):
    """Which finished periods are compared: (names of the periods that make up "now", its span, the span before).

    ListenBrainz keeps the last finished year, half year and quarter up to date, but not the running year. So "now"
    is the half year and quarter that came after the last full year, and "before" is that year. In the first months
    of a year nothing has come after it yet: then it is compared with the year before, from our own records (past).
    """
    periods, parts = listening["periods"], []
    if "year" not in periods:
        return None
    start, end = periods["year"]
    for name in sorted({"half_yearly", "quarter"} & periods.keys(), key=lambda n: periods[n]):
        if periods[name][0] >= end:
            parts.append(name)
            end = periods[name][1]
    if parts:
        return parts, [periods[parts[0]][0], end], periods["year"]
    before = [w["periods"]["year"] for w in past if w["periods"].get("year", [0, 0])[1] == start]
    return (["year"], periods["year"], before[-1]) if before else None


def now_and_before(listening, past=()):
    """{artist: (listeners now, listeners before)} for every artist who was read."""
    found = stretches(listening, past)
    if not found:
        return {}
    parts, _, before = found
    count = lambda got, names: sum(got[n][0] for n in names if n in got)
    artists, kept = listening["artists"], {}
    if parts != ["year"]:
        return {m: (count(got, parts), count(got, ["year"])) for m, got in artists.items()}
    for week in past:
        if week["periods"].get("year") == before:
            kept.update({m: count(got, ["year"]) for m, got in week["artists"].items()})
    return {m: (count(got, ["year"]), kept[m]) for m, got in artists.items() if m in kept}


def listeners_growth(artists, rounds=1000, seed=13):
    """Listeners now over listeners before, added up over artists: [(now, before)].

    People, not plays: in small scenes one devoted fan can make most of an artist's plays. The two periods differ in
    length, so the number only means something next to the same number for other sounds (see against_typical).
    The range comes from redrawing artists, so one hit does not pass for a scene growing, and is widened because
    the same few people often listen to several artists of a scene.
    """
    rows = [r for r in artists if sum(r)]
    now, before = sum(n for n, _ in rows), sum(b for _, b in rows)
    if len(rows) < 5 or min(now, before) < MIN_LISTENERS:
        return None
    rng, draws = random.Random(seed), []
    luck = math.sqrt(SAME_PEOPLE * (1 / now + 1 / before))
    for _ in range(rounds):
        pick = [rows[rng.randrange(len(rows))] for _ in rows]
        draws.append(sum(n for n, _ in pick) / max(1, sum(b for _, b in pick)) * math.exp(rng.gauss(0, luck)))
    draws.sort()
    return {"value": now / before, "low": draws[int(0.05 * rounds)], "high": draws[int(0.95 * rounds) - 1], "n": len(rows)}


def against_typical(measures):
    """Divide every sound's change by the one in the middle, so 1 means "like the typical sound here".

    This takes out what they all share: periods of different length, a site that grows, playlists that lose old songs.
    """
    values = [m["value"] for m in measures.values() if m]
    middle = median(values) if values else 1
    return {k: m and {part: v if part == "n" else v / middle for part, v in m.items()} for k, m in measures.items()}


def newcomer_listeners(artists, today, rounds=1000, seed=19):
    """Share of a sound's listeners who go to artists whose first release is under three years old.

    artists: [(first release, listeners)]. Same idea as newcomer_share, but measured by what people listen to
    instead of what they put in playlists, and it can be repeated every week.
    """
    rows = [(is_newcomer(first, today), people) for first, people in artists if first and people]
    if len(rows) < 10 or sum(n for _, n in rows) < MIN_LISTENERS or sum(new for new, _ in rows) < MIN_NEW:
        return None
    share = lambda pick: sum(n for new, n in pick if new) / sum(n for _, n in pick)
    rng = random.Random(seed)
    draws = sorted(share([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(rounds))
    spread = {"low": draws[int(0.05 * rounds)], "high": draws[int(0.95 * rounds) - 1]}
    return {"value": share(rows), **spread, "n": len(rows), "names": sum(new for new, _ in rows)}


def readers_change(weeks):
    """A typical week of the last 13 over a typical week of the 13 before. None if hardly anyone read it.

    The middle week is used, not the sum, so one week in the news does not pass for growth.
    """
    before, now = weeks[:WEEKS], weeks[WEEKS:]
    if min(sum(before), sum(now)) < MIN_READERS or not median(before):
        return None
    return median(now) / median(before)


def readers_growth(weeks, others, rounds=1000, seed=17):
    """readers_change of one article, divided by what is normal for articles about music at that time.

    others: readers_change of each article we compare with. They carry the season, and whatever else touches
    all of Wikipedia. The range holds both how much this article jumps from week to week and how much
    ordinary articles differ from each other, so an article has to beat nearly all of them to count as up.
    """
    change = readers_change(weeks)
    if change is None or len(others) < MIN_YARDSTICKS:
        return None
    before, now, rng, draws = weeks[:WEEKS], weeks[WEEKS:], random.Random(seed), []
    for _ in range(rounds):
        a, b = ([side[rng.randrange(WEEKS)] for _ in side] for side in (now, before))
        draws.append(median(a) / max(1, median(b)) / rng.choice(others))
    draws.sort()
    return {
        "value": change / median(others),
        "low": draws[int(0.05 * rounds)],
        "high": draws[int(0.95 * rounds) - 1],
        "n": sum(now),
    }


def direction(measure, line=1.0):
    """"up" or "down" only when the whole range is on one side of the line, "flat" when it is narrow and around it."""
    if not measure:
        return "unknown"
    if measure["low"] > line:
        return "up"
    if measure["high"] < line:
        return "down"
    return "flat" if measure["high"] <= WIDE * measure["low"] else "unknown"


def growth_verdict(signals):
    """signals: list of "up" / "down" / "flat" / "unknown" from independent sources."""
    known = [s for s in signals if s != "unknown"]
    if not known:
        return "not enough data"
    ups, downs = known.count("up"), known.count("down")
    if ups and downs:
        return "mixed"
    if ups:
        return "growing" if ups >= 2 else "maybe growing"
    if downs:
        return "cooling" if downs >= 2 else "maybe cooling"
    return "no clear change"


def room_verdict(share, typical):
    """Compare the newcomer share with the typical one across all sounds."""
    words = {"up": "open", "down": "hard to enter", "flat": "in between", "unknown": "not enough data"}
    return words[direction(share, typical)]
