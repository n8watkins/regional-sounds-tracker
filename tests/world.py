"""A made-up music world with known answers, standing in for the real sites."""
import random
from datetime import date, datetime, timedelta, timezone

TODAY = date(2026, 12, 24)


def stamp(days_ago):
    return int(datetime(2026, 12, 24, 12, tzinfo=timezone.utc).timestamp()) - days_ago * 86400


class World:
    """Sound "open": half of recent spots go to newcomers, adds have doubled. Sound "closed": one spot in ten, flat."""

    STAR = 9999

    def __init__(self, seed=1):
        rng = random.Random(seed)
        self.artists, self.lists, self.hits = {}, {}, {}
        self.artists[self.STAR] = {"name": "Global Star", "fans": 10_000_000, "first": "2005-01-01"}
        plan = {"open": (100, 0.5, 2.0), "closed": (200, 0.1, 1.0)}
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
                self.lists[pid] = {"id": pid, "title": f"{sound} {n}", "fans": n, "songs": songs}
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
        self.sounds = [
            {"id": s, "queries": [s], "anchors": [f"{s} old {plan[s][0] + i}" for i in range(12)] + ["Nobody Known"],
             "home": ["ZA"], "name": s, "tempo": [108, 116], "musicbrainz_tag": s, "not_words": [], "about": s, "origin": s,
             "wikipedia": {"language": "en", "title": s}}
            for s in plan
        ]

    def _song(self, artist, days_ago):
        return {"track": artist * 100 + days_ago % 100, "title": "song", "artist": artist,
                "name": self.artists.get(artist, {}).get("name", str(artist)), "added": stamp(max(0, days_ago)), "rank": 5}

    def _hit(self, pid, maker):
        return {"id": pid, "title": self.lists[pid]["title"], "size": len(self.lists[pid]["songs"]), "created": "2025-01-01", "maker": maker}

    # what the collector asks Deezer for
    def find_artist(self, name):
        return next(({"id": a, "name": d["name"], "fans": d["fans"]} for a, d in self.artists.items() if d["name"] == name), None)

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


class Brainz:
    """Stands in for MusicBrainz and ListenBrainz: "open" artists doubled their plays, "closed" stayed level."""

    NEWS = {"mbid-900": {"name": "Fresh Face", "first": "2026-02-01"}, "mbid-901": {"name": "Old Hand", "first": "2009-01-01"}}

    def ids_from_deezer(self, ids):
        return {a: f"mbid-{a}" for a in ids}

    def id_from_name(self, name, countries, tag):
        return None

    def artist(self, mbid, cutoff):
        return self.NEWS[mbid]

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

    def artist_plays(self, mbid, period):
        artist = int(mbid.split("-")[1])
        start, end = {"this_year": (365, 730), "year": (0, 365)}[period]
        days = min(end, 365 + 357) - start
        daily = 4 if (artist < 200 and period != "year") else 2
        return {"plays": daily * days + 90, "from": start * 86400, "to": end * 86400, "updated": (365 + 357) * 86400, "biggest_fan": 90}

    def all_plays(self):
        """1000 plays a day, every day, up to the last update."""
        edges = [round(i * 365 / 12) for i in range(25)]
        return [[a * 86400, b * 86400, 1000 * max(0, min(b, 365 + 357) - a)] for a, b in zip(edges, edges[1:])]


class Wiki:
    """Wikipedia lost a tenth of its readers. "open" doubled anyway, "closed" shrank along with everything else.
    The Portuguese article about "open" was only written this year."""

    TURN = date(2026, 6, 1)

    def languages(self, language, title):
        return {"en": title, "pt": title} if title == "open" else {"en": title}

    def readers(self, language, title, start, end, step="daily"):
        if step == "monthly":
            return {date(2026, 10, 1): 3100, date(2026, 11, 1): 3000}
        level = {"open": (100, 200), "closed": (100, 90)}[title]
        return {d: level[d > self.TURN] for d in self._days(start, end) if language == "en" or d > self.TURN}

    def all_readers(self, language, start, end):
        return {d: 900 if d > self.TURN else 1000 for d in self._days(start, end)}

    def _days(self, start, end):
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]


class Apple:
    def top_songs(self, country):
        song = lambda artist: {"title": "Hit", "artist": artist, "released": "2026-06-01"}
        return {
            "ZA": [song("open old 100 & Global Star"), song("Someone Else")],
            "NA": [song("Global Star feat. open old 101"), song("open old 100")],
            "US": [song("Global Star")],
        }.get(country, [])
