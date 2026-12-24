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
PER_PLAYLIST = 40     # newest adds counted per playlist, so one huge playlist cannot speak for a scene
MIN_PLAYS = 300       # fewest plays in the shorter period before we compare periods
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
    registered, so when that is earlier we trust it instead.
    """
    released = _parse(track.get("released"))
    code = (track.get("isrc") or "").replace("-", "")
    if len(code) == 12 and code[5:7].isdigit():
        yy = int(code[5:7])
        year = 2000 + yy if 2000 + yy <= today.year else 1900 + yy
        if released is None or year < released.year:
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
    """[(playlist index, song)]: each playlist's newest songs, as long as they went in within RECENT_DAYS."""
    since = today - timedelta(days=RECENT_DAYS)
    out = []
    for i, p in enumerate(playlists):
        fresh = [s for s in p["songs"] if s["added"] and day_of(s["added"]) >= since]
        out += [(i, s) for s in sorted(fresh, key=lambda s: (-s["added"], s["track"]))[:PER_PLAYLIST]]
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
    groups, unknown = {}, 0
    for i, s in sample:
        first = first_release.get(s["artist"])
        if not first:
            unknown += 1
            continue
        h, t = groups.get(i, (0, 0))
        groups[i] = (h + is_newcomer(first, today), t + 1)
    out = share_with_range(list(groups.values()))
    if out:
        out["unknown"] = unknown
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
    """Songs added per month: last 90 days against the nine months before, per playlist.

    Only playlists that keep their old songs are used. Others delete old adds, which would make
    every sound look as if it were growing.
    """
    pairs = []
    for p in playlists:
        days = [(today - day_of(s["added"])).days for s in p["songs"] if s["added"]]
        if days and max(days) >= KEEPER_DAYS:
            pairs.append((sum(d <= 90 for d in days), sum(90 < d <= 365 for d in days)))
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
        draws.append((a + 0.5) / (b + 0.5) * scale)
    draws.sort()
    return {
        "value": now / before * scale,
        "low": draws[int(0.05 * rounds)],
        "high": draws[int(0.95 * rounds) - 1],
        "n": len(pairs),
    }


def plays_growth(artists, site_rows, rounds=1000, seed=13):
    """Daily plays now against before, divided by the same change across all of ListenBrainz.

    artists: [{"now": {"plays", "from", "to", "updated", "biggest_fan"} or None, "before": the same}].
    None means nobody played them then, which counts as zero: new acts and fading ones both belong in the sum.
    site_rows: [[from, to, plays]], everyone's plays month by month.
    Each artist's single biggest fan is taken out of both periods, so one devoted listener cannot make a
    trend. The range comes from redrawing artists, so one hit does not pass for a whole scene growing.
    """
    now, before = ([a[side] for a in artists] for side in ("now", "before"))
    if not any(now) or not any(before):
        return None
    site_now, site_before = (_site_rate(site_rows, next(p for p in side if p)) for side in (now, before))
    counted = [sum(p["plays"] - p["biggest_fan"] for p in side if p) for side in (now, before)]
    rows = [(_rate(n), _rate(b)) for n, b in zip(now, before) if n or b]
    if len(rows) < 5 or min(counted) < MIN_PLAYS or not site_now or not site_before:
        return None
    baseline = site_now / site_before
    rng = random.Random(seed)

    def ratio(pick):
        total = sum(b for _, b in pick)
        return sum(n for n, _ in pick) / total / baseline if total else None

    draws = sorted(x for x in (ratio([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(rounds)) if x is not None)
    return {
        "value": ratio(rows),
        "low": draws[int(0.05 * len(draws))],
        "high": draws[int(0.95 * len(draws)) - 1],
        "n": len(rows),
        "plays": counted[0],
    }


def newcomer_plays(artists, today, rounds=1000, seed=19):
    """Share of a sound's plays that go to artists whose first release is under three years old.

    artists: [(first release, period or None)]. Same idea as newcomer_share, but measured by what people
    listen to instead of what they put in playlists, and it can be repeated every week.
    """
    rows = [(is_newcomer(first, today), _rate(period)) for first, period in artists if first and period]
    if len(rows) < 10 or not sum(r for _, r in rows):
        return None
    share = lambda pick: sum(r for new, r in pick if new) / (sum(r for _, r in pick) or 1)
    rng = random.Random(seed)
    draws = sorted(share([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(rounds))
    return {"value": share(rows), "low": draws[int(0.05 * rounds)], "high": draws[int(0.95 * rounds) - 1], "n": len(rows)}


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


def _end(period):
    """A period still running is stamped with its future end, so stop at the last update."""
    return min(period["to"], period["updated"])


def _rate(period):
    if not period:
        return 0.0
    return (period["plays"] - period["biggest_fan"]) / max(1.0, (_end(period) - period["from"]) / 86400)


def _site_rate(site_rows, period):
    start, end = period["from"], _end(period)
    inside = [r for r in site_rows or [] if r[0] >= start and r[0] < end]
    return sum(r[2] for r in inside) / max(1.0, (end - start) / 86400) if inside else None


def direction(measure, line=1.0):
    """"up" or "down" only when the whole range is on one side of the line."""
    if not measure:
        return "unknown"
    if measure["low"] > line:
        return "up"
    if measure["high"] < line:
        return "down"
    return "flat"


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
    return "steady"


def room_verdict(share, typical):
    """Compare the newcomer share with the typical one across all sounds."""
    if not share:
        return "not enough data"
    if share["low"] > typical:
        return "open"
    if share["high"] < typical:
        return "hard to enter"
    return "average"
