"""A made-up music world with known answers, standing in for the real sites."""
import random
from datetime import date, datetime, timedelta, timezone

from tracker.sources import plain

TODAY = date(2026, 12, 24)


def stamp(days_ago):
    return int(datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp()) - days_ago * 86400


class World:
    """Sound "open": half of recent spots go to newcomers, adds have doubled. "usual": three in ten, level. "closed": one in ten, level."""

    STAR = 9999      # on every list there is
    VISITOR = 9998   # a pop star whom people also put on lists for "open", and nowhere else we look
    LOCAL_HERO = 100 # known from the start for "open", and big enough by now for the lists of general hits

    def __init__(self, seed=1):
        rng = random.Random(seed)
        self.artists, self.lists, self.hits = {}, {}, {}
        self.artists[self.STAR] = {"name": "Global Star", "fans": 10_000_000, "first": "2005-01-01"}
        self.artists[self.VISITOR] = {"name": "Visitor", "fans": 10_000_000, "first": "2005-01-01"}
        plan = {"open": (100, 0.5, 2.0), "closed": (200, 0.1, 1.0), "usual": (300, 0.3, 1.0)}
        for sound, (base, new_share, growth) in plan.items():
            old = [base + i for i in range(30)]
            new = [base + 50 + i for i in range(30)]
            for a in old:
                self.artists[a] = {"name": f"{sound} old {a}", "fans": 5000, "first": "2015-05-01"}
            for a in new:
                self.artists[a] = {"name": f"{sound} new {a}", "fans": 100, "first": "2025-02-01"}
            hits = []
            for n in range(30):
                pid = base * 1000 + n
                songs = []
                for days, count, share in ((45, int(6 * growth), new_share), (230, 18, new_share), (500, 20, 0.0)):
                    for _ in range(count):
                        who = rng.choice(new) if rng.random() < share else rng.choice(old)
                        songs.append(self._song(who, days + rng.randint(-40, 40)))
                songs.append(self._song(self.STAR, 30))
                if sound == "open":
                    songs.append(self._song(self.VISITOR, 30))
                self.lists[pid] = {"id": pid, "title": f"{sound} {n}", "fans": n, "songs": songs}
                hits.append(self._hit(pid, maker=pid))
            for n in range(12):                           # the same list again, under a dozen other accounts
                pid = base * 1000 + 600 + n
                self.lists[pid] = {"id": pid, "title": f"{sound} 0", "fans": 0, "songs": self.lists[base * 1000]["songs"][n:]}
                hits.append(self._hit(pid, maker=pid))
            junk = base * 1000 + 500                      # mostly other music, but holds two known artists
            songs = [self._song(old[0], 20), self._song(old[1], 20)] + [self._song(7000 + i, 20) for i in range(40)]
            self.lists[junk] = {"id": junk, "title": f"{sound} party mix", "fans": 1, "songs": songs}
            solo = base * 1000 + 501                      # a playlist about a single artist
            songs = [self._song(old[2], 20) for _ in range(30)] + [self._song(old[3], 20), self._song(old[4], 20)]
            self.lists[solo] = {"id": solo, "title": f"best of {old[2]}", "fans": 1, "songs": songs}
            hits += [self._hit(junk, 1), self._hit(solo, 2)]
            self.hits[sound] = hits
        for i in range(40):
            self.artists[7000 + i] = {"name": f"other {i}", "fans": 50, "first": "2010-01-01"}
        self.mainstream, self.hits["top hits"] = ["top hits"], []
        for n in range(10):
            pid = 900_000 + n
            songs = [self._song(a, n) for a in (self.STAR, self.VISITOR, self.LOCAL_HERO)] + [self._song(7000 + i, 7 * n + i) for i in range(20)]
            self.lists[pid] = {"id": pid, "title": f"top hits {n}", "fans": n, "songs": songs}
            self.hits["top hits"].append(self._hit(pid, maker=pid))
        self.sounds = [
            {"id": s, "queries": [s], "anchors": [f"{s} old {plan[s][0] + i}" for i in range(12)] + ["Nobody Known"],
             "home": ["ZA"], "name": s, "tempo": [108, 116], "not_words": [], "about": s, "origin": s,
             "wikipedia": {"language": "en", "title": s}}
            for s in plan
        ]

    def _song(self, artist, days_ago):
        return {"track": artist * 100 + days_ago % 100, "artist": artist,
                "name": self.artists.get(artist, {}).get("name", str(artist)), "added": stamp(max(0, days_ago)),
                "title": f"Tune {artist} (feat. Someone)", "code": f"ZAABC26{artist:05d}" if artist % 3 == 1 else ""}

    def _hit(self, pid, maker):
        return {"id": pid, "title": self.lists[pid]["title"], "size": len(self.lists[pid]["songs"]), "created": "2025-01-01", "maker": maker}

    # what the snapshot asks Deezer for
    def search_playlists(self, query, limit=100):
        return self.hits[query]

    def playlist(self, pid):
        if pid == 1:
            return {"id": 1, "title": "Top South Africa", "fans": 0, "songs": [self._song(100, 1), self._song(self.STAR, 1)]}
        return self.lists.get(pid)

    def track(self, tid):
        return {"title": "song", "released": "2026-06-01", "isrc": "ZAABC2600001", "bpm": 56, "secs": 200}

    def first_release(self, artist, cutoff):
        return self.artists[artist]["first"]


def finished(period, today):
    """First day of the last finished period and the first day after it."""
    size = {"year": 12, "half_yearly": 6, "quarter": 3, "month": 1}[period]
    end = today.year * 12 + (today.month - 1) // size * size
    return tuple(date(m // 12, m % 12 + 1, 1) for m in (end - size, end))


class Brainz:
    """Stands in for MusicBrainz and ListenBrainz. "open" artists have twice as many listeners since 2026."""

    NEWS = {"mbid-900": {"name": "Fresh Face", "first": "2026-02-01"}, "mbid-901": {"name": "Old Hand", "first": "2009-01-01"}}

    def __init__(self, today=TODAY):
        self.today, self.names = today, {plain(a["name"]): i for i, a in World().artists.items()}

    # a third of the artists can be found by a link, a third by a recording code and a third by a song title
    def linked(self, ids):
        return {a: f"mbid-{a}" for a in ids if a % 3 == 0}

    def with_codes(self, codes):
        return [{"title": "?", "codes": [c], "artists": [(f"mbid-{int(c[-5:])}", {"adifferentspelling"})]} for c in codes]

    def with_titles(self, wanted):
        return [
            {"title": titles[0] + " ft. Someone", "codes": [], "artists": [("mbid-0", {"someoneelse"}), (f"mbid-{self.names[plain(name)]}", {plain(name)})]}
            for name, titles in wanted
        ]

    def starts(self, mbids, cutoff):
        return {m: self.NEWS[m] for m in mbids}

    def new_releases(self, until, days):
        song = lambda artists, kind="Single": {"title": "New Song", "credit": "", "artists": artists, "date": "2026-12-01", "kind": kind}
        return [
            song(["mbid-100", "mbid-900"]),
            song(["mbid-100", "mbid-901"]),                  # not new to music
            song(["mbid-200", "mbid-900"], "Compilation"),   # shares a disc, did not make music together
            song(["mbid-900"]),                              # nobody we know
        ]

    def totals(self, mbids):
        return {m: [5000, 500] for m in mbids}

    PERIODS = ("year", "half_yearly", "quarter", "month")

    def listeners(self, mbid, period):
        start, end = finished(period, self.today)
        months = (end.year - start.year) * 12 + end.month - start.month
        monthly = 20 if int(mbid.split("-")[1]) < 200 and start.year >= 2026 else 10
        seconds = lambda day: int(datetime(day.year, day.month, 1, tzinfo=timezone.utc).timestamp())
        return {"from": seconds(start), "to": seconds(end), "people": monthly * months, "plays": 900 * months}


class Wiki:
    """In the last 13 weeks articles about music lost a tenth of their readers. "open" doubled anyway, "closed"
    shrank along with the rest. The Portuguese article about "open" is from that time too."""

    TURN = date(2026, 9, 23)

    def languages(self, language, titles):
        return [{"en": t, "pt": t} if t == "open" else {"en": t} for t in titles]

    def readers(self, language, title, start, end, step="daily"):
        if step == "monthly":
            return {date(2026, 10, 1): 3100, date(2026, 11, 1): 3000, date(2026, 12, 1): 40}  # December is still running
        level = (100, 200) if title == "open" else (100, 90)
        days = (start + timedelta(days=i) for i in range((end - start).days + 1))
        return {d: level[d >= self.TURN] for d in days if language == "en" or d >= self.TURN}


class Apple:
    def top_songs(self, country):
        song = lambda artist: {"title": "Hit", "artist": artist, "released": "2026-06-01"}
        return {
            "ZA": [song("open old 100 & Global Star"), song("Someone Else")],
            "NA": [song("Global Star feat. open old 101"), song("open old 100")],
            "US": [song("Global Star")],
        }.get(country, [])
