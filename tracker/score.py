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
MIN_PLAYS = 300       # fewest plays in the shorter period before we compare periods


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
    """[(playlist index, song)] for songs added in the last RECENT_DAYS."""
    since = today - timedelta(days=RECENT_DAYS)
    return [(i, s) for i, p in enumerate(playlists) for s in p["songs"] if s["added"] and day_of(s["added"]) >= since]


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


def periods_to_compare(today):
    """This year against last year, once this year is long enough to mean something."""
    return ("this_year", "year") if today.month >= 4 else ("month", "year")


def plays_growth(artists, now_key, before_key, site_rows, rounds=1000, seed=13):
    """Daily plays now against before, divided by the same change across all of ListenBrainz.

    artists: [{now_key: {"plays", "from", "to", "updated", "biggest_fan"}, before_key: {...}}].
    site_rows: [[from, to, plays]], everyone's plays month by month.
    Each artist's single biggest fan is taken out of both periods, so one devoted listener cannot make a
    trend. The range comes from redrawing artists, so one hit does not pass for a whole scene growing.
    """
    rows, spans = [], None
    for a in artists:
        n, b = a.get(now_key), a.get(before_key)
        if n and b:
            rows.append((_rate(n), _rate(b), n["plays"] - n["biggest_fan"], b["plays"] - b["biggest_fan"]))
            spans = (n, b)
    if len(rows) < 5 or min(sum(r[2] for r in rows), sum(r[3] for r in rows)) < MIN_PLAYS:
        return None
    site_now, site_before = (_site_rate(site_rows, span) for span in spans)
    if not site_now or not site_before:
        return None
    baseline = site_now / site_before
    rng = random.Random(seed)

    def ratio(pick):
        before = sum(r[1] for r in pick)
        return sum(r[0] for r in pick) / before / baseline if before else None

    draws = sorted(x for x in (ratio([rows[rng.randrange(len(rows))] for _ in rows]) for _ in range(rounds)) if x is not None)
    return {
        "value": ratio(rows),
        "low": draws[int(0.05 * len(draws))],
        "high": draws[int(0.95 * len(draws)) - 1],
        "n": len(rows),
        "plays": sum(r[2] for r in rows),
    }


def _end(period):
    """A period still running is stamped with its future end, so stop at the last update."""
    return min(period["to"], period["updated"])


def _rate(period):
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
