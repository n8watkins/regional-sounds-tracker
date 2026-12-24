"""This week's numbers, from sources that stay open: ListenBrainz, Wikipedia and Apple Music's charts.

The artists of each sound come from the playlist snapshot, plus the new names found here along the way.
"""
import re
from collections import defaultdict
from datetime import date, timedelta

from . import countries, score
from .sources import plain

LISTENED = 40      # artists per sound whose plays are read
MIN_PEOPLE = 20    # an artist with fewer listeners than this cannot show a trend
LAG = 2            # Wikipedia's counts arrive a day or two late
HISTORY = date(2019, 1, 1)
CHARTED = 3        # people who must playlist an artist before a chart entry under that name counts
SPLIT = re.compile(r"\s*[,&×]\s*|\s+\(?(?:feat\.?|ft\.?|featuring|with|x)\s+", re.I)


def read_week(sounds, scenes, arrivals, today, listenbrainz, musicbrainz, wikipedia, apple, cache, days=30, say=print):
    """arrivals: new names from earlier weeks. Returns this week's record, with the new arrivals in it."""
    here = {s["id"]: scenes["sounds"][s["id"]]["artists"] for s in sounds if s["id"] in scenes["sounds"]}
    fresh = find_arrivals(here, arrivals, today, listenbrainz, musicbrainz, cache, days, say)
    week = {
        "date": today.isoformat(),
        "arrivals": fresh,
        "listening": read_listening(here, arrivals + fresh, today, listenbrainz, say),
        "readers": read_wikipedia(sounds, today, wikipedia, cache, say),
        "charts": read_charts(here, apple, say),
    }
    cache.save()
    return week


def find_arrivals(here, arrivals, today, listenbrainz, musicbrainz, cache, days, say):
    """New names: people who just released music with someone who already belongs to the sound."""
    belongs = defaultdict(dict)
    for sound, artists in here.items():
        for a in artists:
            if a.get("mbid"):
                belongs[a["mbid"]][sound] = a["name"]
    for a in arrivals:
        belongs[a["mbid"]].setdefault(a["sound"], a["name"])
    cutoff = score.years_before(today, score.NEWCOMER_YEARS).isoformat()
    out = {}
    for r in listenbrainz.new_releases(today, days):
        known, new = [m for m in r["artists"] if m in belongs], [m for m in r["artists"] if m not in belongs]
        if not known or not new or len(r["artists"]) > 5 or r["kind"] in ("Compilation", "Remix", "DJ-mix"):
            continue
        for mbid in new:
            who = cache.remember("musicbrainz_artist", mbid, lambda: musicbrainz.artist(mbid, cutoff))
            if not who or not score.is_newcomer(who["first"], today):
                continue
            for sound, partner in belongs[known[0]].items():
                out.setdefault(
                    (sound, mbid),
                    {"sound": sound, "name": who["name"], "mbid": mbid, "first": who["first"], "with": partner, "title": r["title"], "date": r["date"]},
                )
    say(f"  {len(out)} new names on recent releases")
    return list(out.values())


def read_listening(here, arrivals, today, listenbrainz, say):
    chosen = {}
    for sound, artists in here.items():
        # Half from who is playlisted now and half from who was playlisted before, so that the group holds
        # artists on their way out as well as on their way in. Only today's favourites would always "grow".
        now = sorted(artists, key=lambda a: -a["past_year"])
        then = sorted(artists, key=lambda a: -a["earlier"])
        both = [a["mbid"] for pair in zip(now, then) for a in pair if a.get("mbid")]
        came = [a["mbid"] for a in arrivals if a["sound"] == sound]
        chosen[sound] = list(dict.fromkeys(both))[:LISTENED] + list(dict.fromkeys(came))[-LISTENED:]
    everyone = [a["mbid"] for artists in here.values() for a in artists if a.get("mbid")] + [a["mbid"] for a in arrivals]
    totals = listenbrainz.totals(everyone) if everyone else {}
    periods = score.periods_to_compare(today)
    plays = {}
    for mbid in dict.fromkeys(m for who in chosen.values() for m in who):
        if totals.get(mbid, (0, 0))[1] >= MIN_PEOPLE:
            plays[mbid] = {p: listenbrainz.artist_plays(mbid, p) for p in periods}
    say(f"  read the plays of {len(plays)} artists")
    return {"periods": periods, "site": listenbrainz.all_plays(), "chosen": chosen, "plays": plays, "totals": totals}


def read_wikipedia(sounds, today, wikipedia, cache, say):
    end = today - timedelta(days=LAG)
    start = end - timedelta(days=7 * score.WEEKS - 1)
    back = timedelta(days=364)  # the same weekdays a year earlier

    def by_week(days, first):
        return [sum(days.get(first + timedelta(days=7 * w + d), 0) for d in range(7)) for w in range(score.WEEKS)]

    whole = {}

    def shift(language):
        """How much the whole language edition grew or shrank between the two quarters."""
        if language not in whole:
            days = wikipedia.all_readers(language, start - back, end)
            before = sum(by_week(days, start - back))
            whole[language] = sum(by_week(days, start)) / before if before else None
        return whole[language]

    out = {}
    for s in sounds:
        if not s.get("wikipedia"):
            continue
        language, title = s["wikipedia"]["language"], s["wikipedia"]["title"]
        pages = cache.remember("wikipedia", f"{language}:{title}", lambda: wikipedia.languages(language, title))
        now, expected, months, used = [0] * score.WEEKS, [0.0] * score.WEEKS, defaultdict(int), []
        for language, title in pages.items():
            for day, n in wikipedia.readers(language, title, HISTORY, end, "monthly").items():
                months[day.isoformat()[:7]] += n
            days = wikipedia.readers(language, title, start - back, end)
            before = by_week(days, start - back)
            if sum(before) < score.WEEKS or not shift(language):
                continue  # no article back then, or nobody read it: nothing to compare with
            used.append(language)
            now = [a + b for a, b in zip(now, by_week(days, start))]
            expected = [a + b * shift(language) for a, b in zip(expected, before)]
        out[s["id"]] = {"languages": used, "now": now, "expected": [round(x, 1) for x in expected], "months": dict(sorted(months.items()))}
    say(f"  read Wikipedia for {len(out)} sounds")
    return out


def read_charts(here, apple, say):
    """{country: [[sound, artist, song, place]]} for every country with a chart."""
    who = {}
    for sound, artists in here.items():
        for a in artists:
            if a["playlisters"] >= CHARTED and len(plain(a["name"])) >= 3:
                who.setdefault(plain(a["name"]), (a["name"], []))[1].append(sound)
    out = {}
    for code in countries.NAMES:
        songs = apple.top_songs(code)
        if songs:
            out[code] = [
                [sound, who[key][0], song["title"], place]
                for place, song in enumerate(songs, 1)
                for key in sorted(credited(song["artist"]) & who.keys())
                for sound in who[key][1]
            ]
    say(f"  read {len(out)} country charts")
    return out


def credited(text):
    """Every name a credit line may hold: "A, B & C" gives A, B and C, and also "B & C" in case that is a duo."""
    parts = [p for p in SPLIT.split(text) if p]
    return {plain(text)} | {plain(p) for p in parts} | {plain(a + b) for a, b in zip(parts, parts[1:])}
