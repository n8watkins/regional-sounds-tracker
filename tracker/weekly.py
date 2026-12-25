"""This week's numbers, from sources that stay open: ListenBrainz, Wikipedia and Apple Music's charts.

The artists of each sound come from the playlist snapshot, plus the new names found here along the way.
"""
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from . import countries, score
from .net import Patience, SourceError, side_by_side
from .sources import plain

LISTENED = 40      # artists per sound whose listeners are read
MIN_PEOPLE = 20    # an artist whom fewer people ever played cannot show a trend
ODD = 10           # with this many listeners in one period, none at all in another one is worth a second question
LAG = 2            # Wikipedia's counts arrive a day or two late
WIKIPEDIA_MINUTES = 20  # without a contact (see net.py) it can take hours, so we stop and carry on at the next start
HISTORY = date(2019, 1, 1)
MAIN_LANGUAGE = 0.05  # share of an article's readers a language needs to be part of the comparison
# Other regional and dance styles, to know how reading about music changes anyway. Titles as on English Wikipedia.
YARDSTICK = [
    "Kwaito", "Kizomba", "Kuduro", "Coupé-décalé", "Soukous", "Highlife", "Mbalax", "Taarab", "Raï", "Afrobeat",
    "Soca music", "Calypso music", "Zouk", "Dancehall", "Ska", "Rocksteady", "Compas", "Merengue music",
    "Bachata (music)", "Salsa music", "Timba", "Cumbia", "Champeta", "Vallenato", "Mariachi", "Forró", "Lambada (dance)", "Samba",
    "Bossa nova", "Fado", "Flamenco", "Rebetiko", "Turbo-folk", "Klezmer", "Zydeco", "Miami bass", "Italo disco", "Dangdut",
    "Bhangra (music)", "Enka",
]
CHARTED = 3        # people who must playlist an artist before a chart entry under that name counts
SPLIT = re.compile(r"\s*[,&×]\s*|\s+\(?(?:feat\.?|ft\.?|featuring|with|x)\s+", re.I)


def read_week(sounds, scenes, arrivals, today, listenbrainz, musicbrainz, wikipedia, apple, cache, draft, days=30, say=print):
    """Returns the record of this week. A part whose site was down stays empty and is named in "missing".

    arrivals: new names found in past weeks. cache: facts to keep. draft: a cache for today only, so that a run
    a site cut short picks up where it stopped when it is started again.
    """
    # Other sounds or another snapshot on the same day make another week: nothing of the first one may slip in.
    asked = json.dumps([scenes, [(s["id"], s["home"], s.get("wikipedia")) for s in sounds], arrivals], sort_keys=True)
    mark, missing = hashlib.sha256(asked.encode()).hexdigest()[:12], []

    def part(name, nothing, read, *what, minutes=None):
        patience = Patience(minutes=minutes)
        try:
            return draft.remember("week", f"{name} {mark}", lambda: read(*what, patience, say))
        except SourceError as err:
            say(f"  gave up on the {name}: {str(err)[:200]}")
            missing.append(name)
            return nothing
        finally:
            patience.report(say)
            draft.save()

    here = {s["id"]: scenes["sounds"][s["id"]]["artists"] for s in sounds if s["id"] in scenes["sounds"]}
    fresh = part("arrivals", [], find_arrivals, here, arrivals, today, listenbrainz, musicbrainz, cache, days)
    unheard = {"periods": {}, "chosen": {}, "artists": {}}
    return {
        "date": today.isoformat(),
        "arrivals": fresh,
        "listening": part("listening", unheard, read_listening, here, arrivals + fresh, listenbrainz, draft),
        "charts": part("charts", {}, read_charts, here, apple),
        "readers": part("readers", {}, read_wikipedia, sounds, today, wikipedia, cache, draft, minutes=WIKIPEDIA_MINUTES),
        "missing": missing,
    }


def still_here(weeks, scenes):
    """The new names found in these weeks, oldest first, without those who no longer have a way in.

    Each came in through a release with someone of the sound. When a sound's list of artists is corrected, the
    names that came in through a wrong one go too. So do names that playlists already know: MusicBrainz often has
    just one release of someone who has been around for years, or a second page for them.
    """
    playlisted = {plain(a["name"]) for got in scenes["sounds"].values() for a in got["artists"]}
    belongs = {sound: {a["mbid"] for a in got["artists"] if a.get("mbid")} for sound, got in scenes["sounds"].items()}
    kept = []
    for a in (a for week in weeks for a in week["arrivals"]):
        if a["through"] in belongs.get(a["sound"], ()) and plain(a["name"]) not in playlisted:
            belongs[a["sound"]].add(a["mbid"])
            kept.append(a)
    return kept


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
    joint = []
    for r in listenbrainz.new_releases(today, days):
        known, new = [m for m in r["artists"] if m in belongs], [m for m in r["artists"] if m not in belongs]
        if known and new and len(r["artists"]) <= 5 and r["kind"] not in ("Compilation", "Remix", "DJ-mix"):
            joint.append((r, known[0], new))
    known_starts = cache.data.setdefault("musicbrainz_artist", {})
    ask = [m for m in dict.fromkeys(m for _, _, new in joint for m in new) if m not in known_starts]
    for i in range(0, len(ask), 25):
        known_starts.update(patience(lambda: musicbrainz.starts(ask[i : i + 25], cutoff)) or {})
    out = {}
    for r, partner, new in joint:
        for mbid in new:
            who = known_starts.get(mbid)
            if who and score.is_newcomer(who["first"], today):
                for sound, name in belongs[partner].items():
                    out.setdefault(
                        (sound, mbid),
                        {
                            "sound": sound,
                            "name": who["name"],
                            "mbid": mbid,
                            "first": who["first"],
                            "with": name,
                            "through": partner,
                            "title": r["title"],
                            "date": r["date"],
                        },
                    )
    say(f"  {len(out)} new names on recent releases")
    return list(out.values())


def read_listening(here, arrivals, listenbrainz, draft, patience, say):
    """How many people played the artists of each sound in the last finished year, half year, quarter and month.

    {"periods": {name: [from, to]}, "chosen": {sound: [artist]}, "artists": {artist: {name: [people, plays]}}}
    The month is not used yet. A year from now it allows the fairest comparison of all: the same month a year apart.
    """
    totals = listenbrainz.totals([a["mbid"] for artists in here.values() for a in artists if a.get("mbid")] + [a["mbid"] for a in arrivals])
    heard = {m for m, (_, people) in totals.items() if people >= MIN_PEOPLE}
    chosen, new = {}, {}
    for sound, artists in here.items():
        # Half from who is playlisted now and half from who was playlisted before, so that the group holds
        # artists on their way out as well as on their way in. Only today's favourites would always "grow".
        now = sorted(artists, key=lambda a: -a["past_year"])
        then = sorted(artists, key=lambda a: -a["earlier"])
        chosen[sound] = list(dict.fromkeys(a["mbid"] for pair in zip(now, then) for a in pair if a.get("mbid") in heard))[:LISTENED]
        new[sound] = list(dict.fromkeys(a["mbid"] for a in arrivals if a["sound"] == sound and a["mbid"] in heard))[-LISTENED:]
    ask = lambda mbid: {name: listenbrainz.listeners(mbid, name) for name in listenbrainz.PERIODS}
    answers = side_by_side(
        lambda mbid: patience(lambda: draft.remember("listeners", mbid, lambda: ask(mbid))),
        [m for who in [*chosen.values(), *new.values()] for m in who],
    )
    # An artist we could not read is left out: counting them as unplayed would look like a fall.
    answers = {mbid: got for mbid, got in answers.items() if got}
    # The site answers the same when nobody played an artist and when it has a problem of its own. Where the
    # rest of the answer makes "nobody" unlikely, we ask once more.
    most = {mbid: max((p["people"] for p in got.values() if p), default=ODD) for mbid, got in answers.items()}
    odd = [mbid for mbid, got in answers.items() if None in got.values() and most[mbid] >= ODD]
    again = side_by_side(lambda mbid: patience(lambda: draft.remember("asked again", mbid, lambda: ask(mbid))), odd)
    for mbid, got in again.items():
        answers[mbid] = {name: p or (got or {}).get(name) for name, p in answers[mbid].items()}
    # When nobody played an artist in a period, the site may still hand out their numbers for an older one.
    periods = {}
    for name in listenbrainz.PERIODS:
        spans = Counter((got[name]["from"], got[name]["to"]) for got in answers.values() if got[name])
        if spans:
            periods[name] = list(spans.most_common(1)[0][0])
    fits = lambda p, name: p and [p["from"], p["to"]] == periods[name]
    say(f"  read the listeners of {len(answers)} artists")
    return {
        "periods": periods,
        "chosen": chosen,
        "artists": {m: {name: [p["people"], p["plays"]] for name, p in got.items() if fits(p, name)} for m, got in answers.items()},
    }


def read_wikipedia(sounds, today, wikipedia, cache, draft, patience, say):
    """Readers of each sound's article: week by week for half a year, and month by month since 2019.

    Wikipedia began leaving out more robots on 20 June 2026, so weeks are never compared with a year earlier.
    """
    end = today - timedelta(days=LAG)
    start = end - timedelta(days=2 * 7 * score.WEEKS - 1)
    seen = {}

    def views(page, since, step):
        """{day: readers}. None if the question failed. Answers are kept for today, in case we have to stop halfway."""
        ask = lambda: {day.isoformat(): n for day, n in wikipedia.readers(*page, since, end, step).items()}
        got = patience(lambda: draft.remember("views", " ".join((step, *page)), ask))
        return got if got is None else {date.fromisoformat(day): n for day, n in got.items()}

    def by_week(pages, languages):
        """Readers per week, oldest first, of one article in some of its languages. None if a question failed."""
        total = [0] * (2 * score.WEEKS)
        for page in ((language, pages[language]) for language in languages if language in pages):
            if page not in seen:
                days = views(page, start, "daily")
                in_week = lambda w: sum(days.get(start + timedelta(days=7 * w + d), 0) for d in range(7))
                seen[page] = None if days is None else [in_week(w) for w in range(2 * score.WEEKS)]
            if seen[page] is None:
                return None
            total = [a + b for a, b in zip(total, seen[page])]
        return total

    def pages_of(language, titles):
        """Each article in every language that has it. None if the question failed."""
        known, key = cache.data.setdefault("wikipedia", {}), f"{language}:{'|'.join(titles)}"
        if not known.get(key):  # an article without other languages may get some later
            known[key] = patience(lambda: wikipedia.languages(language, titles))
        return known[key]

    others, out = pages_of("en", YARDSTICK) or [], {}
    say(f"  comparing with {len(others)} other articles")
    for s in sounds:
        if not s.get("wikipedia"):
            continue
        language, title = s["wikipedia"]["language"], s["wikipedia"]["title"]
        found = pages_of(language, [title])
        pages = (found or [{}])[0] | {language: title}
        histories = {page: views(page, HISTORY, "monthly") for page in pages.items()}
        months, lately = defaultdict(int), {}
        for page, history in histories.items():
            lately[page[0]] = sum(n for day, n in (history or {}).items() if day >= start)
            for day, n in (history or {}).items():
                if (day.year, day.month) < (end.year, end.month):  # the running month is not complete yet
                    months[day.isoformat()[:7]] += n
        # Small languages only add noise, and an article written lately has nothing to be compared with.
        weekly = {l: by_week(pages, [l]) for l, n in lately.items() if n and n >= MAIN_LANGUAGE * sum(lately.values())}
        if found is None or None in [*histories.values(), *weekly.values()]:
            say(f"  {s['id']}: Wikipedia left a question open, and half the readers would show a false trend, so none this time")
            continue
        main = [l for l, weeks in weekly.items() if sum(weeks[: score.WEEKS]) >= score.WEEKS]
        changes = [score.readers_change(weeks) for weeks in (by_week(other, main) for other in others) if weeks]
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
