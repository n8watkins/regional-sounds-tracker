"""This week's numbers, from sources that stay open: ListenBrainz, Wikipedia and Apple Music's charts.

The artists of each sound come from the playlist snapshot, plus the new names found here along the way.
"""
import re
from collections import defaultdict
from datetime import date, timedelta

from . import countries, score
from .net import Patience
from .sources import plain

LISTENED = 40      # artists per sound whose plays are read
MIN_PEOPLE = 20    # an artist with fewer listeners than this cannot show a trend
LAG = 2            # Wikipedia's counts arrive a day or two late
HISTORY = date(2019, 1, 1)
MAIN_LANGUAGE = 0.05  # share of an article's readers a language needs to be part of the comparison
# Other regional and dance styles, to know how reading about music changes anyway. Titles as on English Wikipedia.
YARDSTICK = [
    "Kwaito", "Kizomba", "Kuduro", "Coupé-décalé", "Soukous", "Highlife", "Mbalax", "Taarab", "Raï", "Afrobeat",
    "Soca music", "Calypso music", "Zouk (musical movement)", "Dancehall", "Ska", "Rocksteady", "Compas", "Merengue music",
    "Bachata (music)", "Salsa music", "Timba", "Cumbia", "Champeta", "Vallenato", "Mariachi", "Forró", "Lambada", "Samba",
    "Bossa nova", "Fado", "Flamenco", "Rebetiko", "Turbo-folk", "Klezmer", "Zydeco", "Miami bass", "Italo disco", "Dangdut",
    "Bhangra (music)", "Enka",
]
CHARTED = 3        # people who must playlist an artist before a chart entry under that name counts
SPLIT = re.compile(r"\s*[,&×]\s*|\s+\(?(?:feat\.?|ft\.?|featuring|with|x)\s+", re.I)


def read_week(sounds, scenes, earlier, today, listenbrainz, musicbrainz, wikipedia, apple, cache, draft, days=30, say=print):
    """Returns the record of this week.

    earlier: the records of past weeks, oldest first. cache: facts to keep. draft: a cache for today only, so
    that a run a site cut short picks up where it stopped when it is started again.
    """

    def part(name, read, *what):
        patience = Patience()
        try:
            return draft.remember("week", name, lambda: read(*what, patience, say))
        finally:
            patience.report(say)
            draft.save()

    arrivals = [a for week in earlier for a in week["arrivals"]]
    here = {s["id"]: scenes["sounds"][s["id"]]["artists"] for s in sounds if s["id"] in scenes["sounds"]}
    fresh = part("arrivals", find_arrivals, here, arrivals, today, listenbrainz, musicbrainz, cache, days)
    return {
        "date": today.isoformat(),
        "arrivals": fresh,
        "listening": part("listening", read_listening, here, arrivals + fresh, earlier, today, listenbrainz),
        "readers": part("readers", read_wikipedia, sounds, today, wikipedia, cache),
        "charts": part("charts", read_charts, here, apple),
    }


def find_arrivals(here, arrivals, today, listenbrainz, musicbrainz, cache, days, patience, say):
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
            who = patience(lambda: cache.remember("musicbrainz_artist", mbid, lambda: musicbrainz.artist(mbid, cutoff)))
            if not who or not score.is_newcomer(who["first"], today):
                continue
            for sound, partner in belongs[known[0]].items():
                out.setdefault(
                    (sound, mbid),
                    {"sound": sound, "name": who["name"], "mbid": mbid, "first": who["first"], "with": partner, "title": r["title"], "date": r["date"]},
                )
    say(f"  {len(out)} new names on recent releases")
    return list(out.values())


def read_listening(here, arrivals, earlier, today, listenbrainz, patience, say):
    """How often the artists of each sound were played in the latest year and in the one before.

    From April the latest year is the running one. Before that it is the last full year, and the year before
    comes from our own records: ListenBrainz only answers for the running year and the last one.
    """
    running = today.month >= 4
    years = [today.year, today.year - 1] if running else [today.year - 1, today.year - 2]
    kept, site = {}, {}
    for week in earlier:
        old = week["listening"]
        site.update({row[0]: row for row in old["site"]})
        for side, year in zip(("now", "before"), old["years"]):
            if year == years[1]:
                kept.update({mbid: plays[side] for mbid, plays in old["plays"].items()})
    site.update({row[0]: row for row in listenbrainz.all_plays()})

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
    ask, plays = listenbrainz.artist_plays, {}
    for mbid in dict.fromkeys(m for who in chosen.values() for m in who):
        if totals.get(mbid, (0, 0))[1] < MIN_PEOPLE or not (running or mbid in kept):
            continue
        both = patience(lambda: {"now": ask(mbid, "this_year"), "before": ask(mbid, "year")} if running else {"now": ask(mbid, "year"), "before": kept[mbid]})
        if both:  # an artist we could not read is left out: counting them as unplayed would look like a fall
            plays[mbid] = both
    say(f"  read the plays of {len(plays)} artists")
    return {"years": years, "site": [site[start] for start in sorted(site)], "chosen": chosen, "plays": plays, "totals": totals}


def read_wikipedia(sounds, today, wikipedia, cache, patience, say):
    """Readers of each sound's article: week by week for half a year, and month by month since 2019.

    Wikipedia began leaving out more robots on 20 June 2026, so weeks are never compared with a year earlier.
    """
    end = today - timedelta(days=LAG)
    start = end - timedelta(days=2 * 7 * score.WEEKS - 1)
    seen = {}

    def by_week(pages, languages):
        """Readers per week, oldest first, of one article in some of its languages."""
        total = [0] * (2 * score.WEEKS)
        for language in languages:
            page = language, pages.get(language)
            if page[1] and page not in seen:
                days = patience(lambda: wikipedia.readers(*page, start, end)) or {}
                seen[page] = [sum(days.get(start + timedelta(days=7 * w + d), 0) for d in range(7)) for w in range(2 * score.WEEKS)]
            total = [a + b for a, b in zip(total, seen.get(page, [0] * len(total)))]
        return total

    def pages_of(language, titles):
        return patience(lambda: cache.remember("wikipedia", f"{language}:{'|'.join(titles)}", lambda: wikipedia.languages(language, titles))) or []

    others, out = pages_of("en", YARDSTICK), {}
    for s in sounds:
        if not s.get("wikipedia"):
            continue
        language, title = s["wikipedia"]["language"], s["wikipedia"]["title"]
        pages = (pages_of(language, [title]) or [{}])[0] | {language: title}
        months, lately = defaultdict(int), {}
        for page in pages.items():
            history = patience(lambda: wikipedia.readers(*page, HISTORY, end, "monthly")) or {}
            lately[page[0]] = sum(n for day, n in history.items() if day >= start)
            for day, n in history.items():
                if (day.year, day.month) < (end.year, end.month):  # the running month is not complete yet
                    months[day.isoformat()[:7]] += n
        # Small languages only add noise, and an article written lately has nothing to be compared with.
        main = [l for l, n in lately.items() if n and n >= MAIN_LANGUAGE * sum(lately.values())]
        main = [l for l in main if sum(by_week(pages, [l])[: score.WEEKS]) >= score.WEEKS]
        changes = [score.readers_change(by_week(other, main)) for other in others]
        out[s["id"]] = {
            "languages": main,
            "weeks": by_week(pages, main),
            "others": [round(c, 3) for c in changes if c is not None],
            "months": dict(sorted(months.items())),
        }
    say(f"  read Wikipedia for {len(out)} sounds")
    return out


def read_charts(here, apple, patience, say):
    """{country: [[sound, artist, song, place]]} for every country with a chart."""
    who = {}
    for sound, artists in here.items():
        for a in artists:
            if a["playlisters"] >= CHARTED and len(plain(a["name"])) >= 3:
                who.setdefault(plain(a["name"]), (a["name"], []))[1].append(sound)
    out = {}
    for code in countries.NAMES:
        songs = patience(lambda: apple.top_songs(code))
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
