"""The free sites the tracker reads. None of them needs an account or a key.

Deezer        playlists, songs, artists. Closes to outside tools in January 2027.
MusicBrainz   matches an artist to the ID ListenBrainz uses, and knows when they started
ListenBrainz  how many people played an artist, by period, and what just came out
Wikipedia     how many people open the article about a sound, day by day
Apple Music   the 100 most played songs in each country
"""
import unicodedata
from datetime import date
from urllib.parse import quote

from .net import Site, SourceError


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
    if error.get("code") == 800:  # there is no such playlist, artist or song
        return "missing"
    return "retry" if error.get("code") in (4, 700) else "refused"  # 4: too many requests, 700: busy


class Deezer:
    def __init__(self, site=None):
        self.site = site or Site("https://api.deezer.com", per_second=8, inspect=_deezer_state)

    def search_playlists(self, query, limit=100):
        body = self.site.get("/search/playlist", {"q": query, "limit": limit})
        if body is None:
            raise SourceError("Deezer's playlist search is gone")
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
        listed, songs = (body.get("tracks") or {}).get("data", []), []
        # Only the first 400 songs come along, and the newest ones are usually at the end.
        more = len(listed) >= 400
        while more:
            page = self.site.get(f"/playlist/{playlist_id}/tracks", {"index": len(listed), "limit": 400}) or {}
            listed += page.get("data", [])
            more = page.get("next") and page.get("data")
        for t in listed:
            artist = t.get("artist") or {}
            if artist.get("id") and t.get("id", 0) > 0:
                songs.append(
                    {
                        "track": t["id"],
                        "artist": artist["id"],
                        "name": artist.get("name") or "",
                        "added": t.get("time_add") or 0,
                        "title": t.get("title") or "",
                        "code": t.get("isrc") or "",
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
    """Often busy: it then turns everyone away for a second, so this one asks more often before giving up."""

    def __init__(self, site=None):
        self.site = site or Site("https://musicbrainz.org/ws/2", per_second=0.9, tries=12)

    def linked(self, artist_ids):
        """{Deezer artist id: MusicBrainz id} for artists whose MusicBrainz page links to Deezer. At most 50."""
        links = [f"https://www.deezer.com/artist/{a}" for a in artist_ids]
        body = self.site.get("/url", {"resource": links, "inc": "artist-rels", "fmt": "json"}) or {}
        out = {}
        for url in body.get("urls", [body] if body.get("resource") else []):
            for rel in url.get("relations", []):
                if rel.get("artist") and not rel.get("ended"):
                    out[int(url["resource"].rstrip("/").split("/")[-1])] = rel["artist"]["id"]
        return out

    def with_codes(self, codes):
        """Recordings that carry one of these recording codes (ISRC). At most 50."""
        return self._recordings(f"isrc:({' OR '.join(codes)})")

    def with_titles(self, wanted):
        """Recordings by any of these artists with one of these titles. wanted: [(artist name, [titles])], at most 12."""
        return self._recordings(
            " OR ".join(f"(artist:{_quoted(name)} AND recording:({' OR '.join(map(_quoted, titles))}))" for name, titles in wanted)
        )

    def _recordings(self, query):
        body = self.site.get("/recording", {"query": query, "limit": 100, "fmt": "json"}) or {}
        return [
            {
                "title": r.get("title") or "",
                "codes": r.get("isrcs") or [],
                "artists": [(c["artist"]["id"], {plain(c.get("name")), plain(c["artist"].get("name"))}) for c in r.get("artist-credit") or []],
            }
            for r in body.get("recordings", [])
        ]

    def starts(self, mbids, cutoff):
        """{id: {"name", "first"}}: first release of each artist, asked for many at once. At most 25.

        For artists who had anything out before the cutoff, "first" is just one of those early releases.
        """
        out, left = {}, list(mbids)
        while left:
            early = self._earliest(left, f" AND firstreleasedate:[1000-01-01 TO {cutoff}]")
            if not early:
                break
            out.update(early)
            left = [m for m in left if m not in early]
        offset, more = 0, bool(left)
        while more:
            found = self._earliest(left, "", offset)
            for m, who in (found or {}).items():
                if m not in out or who["first"] < out[m]["first"]:
                    out[m] = who
            offset, more = offset + 100, found is not None and offset < 900
        return out

    def _earliest(self, mbids, condition, offset=0):
        """The earliest dated release per artist on one page of results, or None past the last page."""
        asked = {"query": f"arid:({' OR '.join(mbids)}){condition}", "limit": 100, "offset": offset, "fmt": "json"}
        groups, out = (self.site.get("/release-group", asked) or {}).get("release-groups", []), {}
        for g in groups:
            day = full_date(g.get("first-release-date"))
            for credit in g.get("artist-credit") or []:
                mbid = credit["artist"]["id"]
                if day and mbid in mbids and (mbid not in out or day < out[mbid]["first"]):
                    out[mbid] = {"name": credit["artist"].get("name") or credit.get("name") or "", "first": day}
        return out if groups else None


def _quoted(text):
    return '"' + text.replace("\\", " ").replace('"', " ") + '"'


class ListenBrainz:
    PERIODS = ("year", "half_yearly", "quarter", "month")  # each means the last finished one

    def __init__(self, site=None):
        self.site = site or Site("https://api.listenbrainz.org/1", per_second=2.5)

    def listeners(self, mbid, period):
        """How many people played an artist in one period, and how often. The names it also sends are never kept."""
        body = self.site.get(f"/stats/artist/{mbid}/listeners", {"range": period})
        if not body:
            return None  # nobody played them
        p = body["payload"]
        return {"from": p["from_ts"], "to": p["to_ts"], "people": p.get("total_user_count") or 0, "plays": p["total_listen_count"]}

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
        self.views = views or Site("https://wikimedia.org/api/rest_v1/metrics/pageviews", per_second=2)
        self.links = links or Site("https://www.wikidata.org/w/api.php", per_second=2)

    def languages(self, language, titles):
        """[{language: title}]: each article that was found, in every language that has it. At most 50 titles."""
        asked = {"action": "wbgetentities", "sites": f"{language}wiki", "titles": "|".join(titles), "props": "sitelinks", "format": "json"}
        body, found = self.links.get("", asked) or {}, []
        if "entities" not in body:  # it reports its errors in an ordinary answer
            raise SourceError(f"Wikidata did not answer: {str(body)[:200]}")
        for item in body["entities"].values():
            pages = {site[:-4].replace("_", "-"): link["title"] for site, link in (item.get("sitelinks") or {}).items() if site.endswith("wiki")}
            found.append({name: title for name, title in pages.items() if name not in self.NOT_A_LANGUAGE})
        return [pages for pages in found if pages]

    def readers(self, language, title, start, end, step="daily"):
        """{day: times opened by people}. Robots Wikipedia recognises are left out."""
        path = f"/per-article/{language}.wikipedia/all-access/user/{quote(title.replace(' ', '_'), safe='')}/{step}"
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
