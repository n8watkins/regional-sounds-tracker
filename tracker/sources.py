"""The free sites the tracker reads. None of them needs an account or a key.

Deezer        playlists, songs, artists. Closes to outside tools in January 2027.
MusicBrainz   matches an artist to the ID ListenBrainz uses
ListenBrainz  how often people played an artist, by period, and what just came out
Wikipedia     how many people open the article about a sound, day by day
Apple Music   the 100 most played songs in each country
"""
import unicodedata
from datetime import date
from urllib.parse import quote

from .net import Site


def plain(name):
    """Lower case, no accents, no punctuation: for comparing names."""
    text = unicodedata.normalize("NFKD", name or "")
    return "".join(c for c in text.lower() if c.isalnum())


def full_date(text):
    """"2024" and "2024-05" become the first day they could mean."""
    text = text or ""
    return text + "-01-01"[len(text) - 4 :] if len(text) in (4, 7) else text[:10] or None


def _deezer_state(body):
    error = body.get("error") if isinstance(body, dict) else None
    if not error:
        return "ok"
    if error.get("code") in (4, 700):  # too many requests, or the service is busy
        return "retry"
    return "missing"


class Deezer:
    def __init__(self, site=None):
        self.site = site or Site("https://api.deezer.com", per_second=8, inspect=_deezer_state)

    def find_artist(self, name):
        """The most followed artist whose name matches exactly, or None."""
        body = self.site.get("/search/artist", {"q": name, "limit": 25}) or {}
        same = [a for a in body.get("data", []) if plain(a["name"]) == plain(name)]
        best = max(same, key=lambda a: a.get("nb_fan") or 0, default=None)
        return best and {"id": best["id"], "name": best["name"], "fans": best.get("nb_fan") or 0}

    def search_playlists(self, query, limit=100):
        body = self.site.get("/search/playlist", {"q": query, "limit": limit}) or {}
        return [
            {
                "id": p["id"],
                "title": p.get("title") or "",
                "size": p.get("nb_tracks") or 0,
                "created": (p.get("creation_date") or "")[:10],
                "maker": (p.get("user") or {}).get("id"),
            }
            for p in body.get("data", [])
        ]

    def playlist(self, playlist_id):
        body = self.site.get(f"/playlist/{playlist_id}")
        if not body:
            return None
        songs = []
        for t in (body.get("tracks") or {}).get("data", []):
            artist = t.get("artist") or {}
            if artist.get("id") and t.get("id", 0) > 0:
                songs.append(
                    {
                        "track": t["id"],
                        "title": t.get("title") or "",
                        "artist": artist["id"],
                        "name": artist.get("name") or "",
                        "added": t.get("time_add") or 0,
                        "rank": t.get("rank") or 0,
                    }
                )
        return {"id": body["id"], "title": body.get("title") or "", "fans": body.get("fans") or 0, "songs": songs}

    def track(self, track_id):
        t = self.site.get(f"/track/{track_id}")
        return t and {
            "title": t.get("title") or "",
            "released": t.get("release_date") or "",
            "isrc": t.get("isrc") or "",
            "bpm": t.get("bpm") or 0,
            "secs": t.get("duration") or 0,
        }

    def fans(self, artist_id):
        a = self.site.get(f"/artist/{artist_id}")
        return a and {"name": a.get("name") or "", "fans": a.get("nb_fan") or 0}

    def first_release(self, artist_id, cutoff):
        """Earliest release date on the artist's page. Stops early once one is older than cutoff."""
        earliest, index = None, 0
        while index < 500:
            body = self.site.get(f"/artist/{artist_id}/albums", {"limit": 100, "index": index}) or {}
            page = body.get("data", [])
            dates = [a["release_date"] for a in page if (a.get("release_date") or "0000") > "1900"]
            if dates:
                earliest = min([earliest] + dates) if earliest else min(dates)
            if earliest and earliest < cutoff:
                return earliest
            if not body.get("next") or not page:
                break
            index += len(page)
        return earliest


class MusicBrainz:
    def __init__(self, site=None):
        self.site = site or Site("https://musicbrainz.org/ws/2", per_second=0.9)

    def ids_from_deezer(self, artist_ids):
        """{Deezer artist id: MusicBrainz id} for artists MusicBrainz links to Deezer."""
        out = {}
        ids = list(artist_ids)
        for i in range(0, len(ids), 50):
            links = [f"https://www.deezer.com/artist/{a}" for a in ids[i : i + 50]]
            body = self.site.get("/url", {"resource": links, "inc": "artist-rels", "fmt": "json"}) or {}
            for url in body.get("urls", [body] if body.get("resource") else []):
                for rel in url.get("relations", []):
                    if rel.get("artist") and not rel.get("ended"):
                        out[int(url["resource"].rstrip("/").split("/")[-1])] = rel["artist"]["id"]
        return out

    def id_from_name(self, name, countries, tag):
        """An exact name match that is also from the right country or carries the genre tag."""
        quoted = name.replace("\\", " ").replace('"', " ")
        body = self.site.get("/artist", {"query": f'artist:"{quoted}" OR alias:"{quoted}"', "limit": 10, "fmt": "json"}) or {}
        fits = []
        for a in body.get("artists", []):
            names = [a.get("name")] + [x.get("name") for x in a.get("aliases") or []]
            if plain(name) not in map(plain, names):
                continue
            tags = {t["name"].lower() for t in a.get("tags") or []}
            if a.get("country") in countries or (tag and tag.lower() in tags):
                fits.append(a["id"])
        return fits[0] if len(fits) == 1 else None

    def artist(self, mbid, cutoff):
        """Name and earliest release date. Stops early once one is older than cutoff."""
        who = self.site.get(f"/artist/{mbid}", {"fmt": "json"})
        if not who:
            return None
        earliest, offset = None, 0
        while True:
            body = self.site.get("/release-group", {"artist": mbid, "limit": 100, "offset": offset, "fmt": "json"}) or {}
            page = body.get("release-groups", [])
            dates = [full_date(g.get("first-release-date")) for g in page]
            earliest = min([d for d in dates + [earliest] if d], default=None)
            offset += len(page)
            if not page or offset >= body.get("release-group-count", 0) or (earliest and earliest < cutoff):
                return {"name": who["name"], "first": earliest}


class ListenBrainz:
    def __init__(self, site=None):
        self.site = site or Site("https://api.listenbrainz.org/1", per_second=0.95)

    def artist_plays(self, mbid, period):
        """Plays of one artist in one period. Listener names are read only to count them, never kept."""
        body = self.site.get(f"/stats/artist/{mbid}/listeners", {"range": period})
        if not body:
            return None
        p = body["payload"]
        counts = sorted((x["listen_count"] for x in p.get("listeners", [])), reverse=True)
        return {
            "plays": p["total_listen_count"],
            "from": p["from_ts"],
            "to": p["to_ts"],
            "updated": p["last_updated"],
            "biggest_fan": counts[0] if counts else 0,
        }

    def all_plays(self):
        """[[from, to, plays]] for the whole site, month by month, this year and last."""
        body = self.site.get("/stats/sitewide/listening-activity", {"range": "this_year"})
        rows = body["payload"]["listening_activity"] if body else []
        return [[r["from_ts"], r["to_ts"], r["listen_count"]] for r in rows]

    def totals(self, mbids):
        """{MusicBrainz id: [plays ever, people who ever played the artist]}"""
        ids = list(dict.fromkeys(mbids))
        out = {}
        for i in range(0, len(ids), 100):
            for row in self.site.post("/popularity/artist", {"artist_mbids": ids[i : i + 100]}) or []:
                out[row["artist_mbid"]] = [row.get("total_listen_count") or 0, row.get("total_user_count") or 0]
        return out

    def new_releases(self, until, days):
        """Everything first released in the days up to a date, with every credited artist."""
        asked = {"release_date": until.isoformat(), "days": days, "past": "true", "future": "false"}
        body = self.site.get("/explore/fresh-releases/", asked)
        return [
            {
                "title": r["release_name"],
                "credit": r["artist_credit_name"],
                "artists": r["artist_mbids"],
                "date": r["release_date"],
                "kind": r.get("release_group_secondary_type") or r.get("release_group_primary_type") or "",
            }
            for r in (body["payload"]["releases"] if body else [])
        ]


class Wikipedia:
    NOT_A_LANGUAGE = {"commons", "species", "meta", "wikidata", "mediawiki", "sources", "outreach", "incubator", "foundation"}

    def __init__(self, views=None, links=None):
        self.views = views or Site("https://wikimedia.org/api/rest_v1/metrics/pageviews", per_second=5)
        self.links = links or Site("https://www.wikidata.org/w/api.php", per_second=2)

    def languages(self, language, title):
        """{language: title} for one article in every language that has it."""
        asked = {"action": "wbgetentities", "sites": f"{language}wiki", "titles": title, "props": "sitelinks", "format": "json"}
        found = {language: title}
        for item in ((self.links.get("", asked) or {}).get("entities") or {}).values():
            for site, link in (item.get("sitelinks") or {}).items():
                name = site[:-4].replace("_", "-")
                if site.endswith("wiki") and name not in self.NOT_A_LANGUAGE:
                    found[name] = link["title"]
        return found

    def readers(self, language, title, start, end, step="daily"):
        """{day: times opened by people}. Robots Wikipedia recognises are left out."""
        article = quote(title.replace(" ", "_"), safe="")
        return self._days(f"/per-article/{language}.wikipedia/all-access/user/{article}/{step}", start, end)

    def all_readers(self, language, start, end):
        return self._days(f"/aggregate/{language}.wikipedia/all-access/user/daily", start, end)

    def _days(self, path, start, end):
        body = self.views.get(f"{path}/{start:%Y%m%d}00/{end:%Y%m%d}00") or {}
        stamps = ((i["timestamp"], i["views"]) for i in body.get("items", []))
        return {date(int(s[:4]), int(s[4:6]), int(s[6:8])): views for s, views in stamps}


class AppleMusic:
    def __init__(self, site=None):
        self.site = site or Site("https://rss.marketingtools.apple.com/api/v2", per_second=2, tries=3)

    def top_songs(self, country):
        """Today's 100 most played songs in one country, best first. Empty where there is no chart."""
        body = self.site.get(f"/{country.lower()}/music/most-played/100/songs.json") or {}
        songs = (body.get("feed") or {}).get("results", [])
        return [{"title": s["name"], "artist": s["artistName"], "released": s.get("releaseDate") or ""} for s in songs]
