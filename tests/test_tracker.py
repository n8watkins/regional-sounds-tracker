import io
import json
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path

from tests.world import TODAY, Apple, Brainz, Wiki, World, stamp
from tracker import countries, playlists, report, scene, score, weekly
from tracker.net import Site, SourceError
from tracker.playlists import Cache
from tracker.sources import AppleMusic, Deezer, ListenBrainz, MusicBrainz, Wikipedia, _deezer_state, plain

quiet = lambda *_: None


def raw_snapshot():
    with tempfile.TemporaryDirectory() as folder:
        return playlists.fetch(World().sounds, TODAY, World(), Cache(folder + "/cache.json"), say=quiet)


def everything(today=TODAY):
    """The whole run on the made-up world: playlists once, then one week."""
    sounds, brainz = World().sounds, Brainz()
    with tempfile.TemporaryDirectory() as folder:
        cache = Cache(folder + "/cache.json")
        scenes = playlists.match(playlists.measure(raw_snapshot(), sounds), sounds, brainz, cache, say=quiet)
        week = weekly.read_week(sounds, scenes, [], today, brainz, brainz, Wiki(), Apple(), cache, Cache(folder + "/today.json"), say=quiet)
    return sounds, scenes, week


class Collecting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = raw_snapshot()

    def test_keeps_real_playlists_and_drops_party_mix_and_single_artist(self):
        for s in ("open", "closed"):
            self.assertEqual(len(self.snap["sounds"][s]["playlists"]), 30)

    def test_a_star_playlisted_everywhere_belongs_to_no_sound(self):
        for s in ("open", "closed"):
            self.assertNotIn(World.STAR, self.snap["sounds"][s]["own"])

    def test_reports_known_artists_it_could_not_find(self):
        self.assertEqual(self.snap["sounds"]["open"]["anchors_missing"], ["Nobody Known"])

    def test_snapshot_holds_no_account_numbers(self):
        makers = {p["maker"] for p in self.snap["sounds"]["open"]["playlists"]}
        self.assertEqual(makers, set(range(30)))

    def test_snapshot_survives_json(self):
        self.assertEqual(json.loads(json.dumps(self.snap)), self.snap)


class BadLuck(unittest.TestCase):
    """A few questions that keep failing cost a few answers. A site that is down stops the run."""

    def fail(self, *_):
        raise SourceError("broken")

    def test_a_snapshot_survives_a_broken_playlist_and_a_broken_artist(self):
        world, playlist, first = World(), World.playlist, World.first_release
        world.playlist = lambda pid: self.fail() if pid == 100000 else playlist(world, pid)
        world.first_release = lambda a, cutoff: self.fail() if a == 151 else first(world, a, cutoff)
        with tempfile.TemporaryDirectory() as folder:
            cache = Cache(folder + "/cache.json")
            snap = playlists.fetch(world.sounds, TODAY, world, cache, say=quiet)
        self.assertEqual(len(snap["sounds"]["open"]["playlists"]), 29)
        self.assertNotIn("151", cache.data["first_release"])  # to be asked again next time

    def test_a_site_that_is_down_stops_the_run(self):
        world = World()
        world.first_release = self.fail
        with tempfile.TemporaryDirectory() as folder, self.assertRaises(SourceError):
            playlists.fetch(world.sounds, TODAY, world, Cache(folder + "/cache.json"), say=quiet)

    def test_an_artist_we_could_not_read_is_left_out_not_counted_as_unplayed(self):
        sounds, scenes, _ = everything()
        brainz = Brainz()
        brainz.artist_plays = lambda mbid, period: self.fail() if (mbid, period) == ("mbid-100", "this_year") else Brainz.artist_plays(brainz, mbid, period)
        with tempfile.TemporaryDirectory() as folder:
            week = weekly.read_week(sounds, scenes, [], TODAY, brainz, brainz, Wiki(), Apple(), Cache(folder + "/cache.json"), Cache(folder + "/today.json"), say=quiet)
        self.assertNotIn("mbid-100", week["listening"]["plays"])
        self.assertIn("mbid-101", week["listening"]["plays"])


    def test_a_week_cut_short_picks_up_where_it_stopped(self):
        sounds, scenes, whole = everything()
        brainz, broken = Brainz(), Apple()
        broken.top_songs = self.fail
        with tempfile.TemporaryDirectory() as folder:
            read = lambda apple: weekly.read_week(sounds, scenes, [], TODAY, brainz, brainz, Wiki(), apple, Cache(folder + "/cache.json"), Cache(folder + "/today.json"), say=quiet)
            with self.assertRaises(SourceError):
                read(broken)
            brainz.artist_plays = self.fail  # must not be asked again
            self.assertEqual(json.loads(json.dumps(read(Apple()))), json.loads(json.dumps(whole)))


class TheList(unittest.TestCase):
    """sounds.json is written by hand, so check it for slips."""

    sounds = json.loads((Path(__file__).parent.parent / "sounds.json").read_text())["sounds"]

    def test_every_sound_is_complete(self):
        ids = [s["id"] for s in self.sounds]
        self.assertEqual(len(ids), len(set(ids)))
        for s in self.sounds:
            with self.subTest(s["id"]):
                self.assertTrue(all(s[k] for k in ("name", "about", "origin", "queries")))
                self.assertGreaterEqual(len(s["anchors"]), 6)
                self.assertTrue(all(countries.name(c) != c for c in s["home"]))
                self.assertLessEqual(set(s.get("related", [])), set(ids))
                for r in s["reports"]:
                    self.assertTrue(r["url"].startswith("https://") and r["date"] and r["source"] and len(r["statement"]) <= 200)

    def test_no_sound_rejects_its_own_name_or_searches(self):
        for s in self.sounds:
            for title in [s["name"]] + s["queries"]:
                with self.subTest(s["id"], title=title):
                    self.assertTrue(playlists._plausible({"title": title, "size": 50, "maker": 1}, s))


class SceneRules(unittest.TestCase):
    def test_a_famous_namesake_is_not_mistaken_for_the_local_artist(self):
        song = lambda artist, name: {"track": artist, "artist": artist, "name": name, "added": 1}
        local = [{"id": i, "songs": [song(1, "Shannon"), song(5, "N'Ken")]} for i in range(3)]
        stray = [{"id": 9, "songs": [song(2, "SHANNON")] * 20}]
        self.assertEqual(scene.recognise(local + stray, ["Shannon", "N\u2019Ken", "Nobody"]), {1: "Shannon", 5: "N\u2019Ken"})

    def test_artist_common_in_one_sound_and_rare_in_another_belongs_to_the_first(self):
        song = lambda a: {"track": a, "artist": a, "added": 1}
        big = [{"id": i, "maker": i, "songs": [song(1)] * 10} for i in range(10)]
        some = [{"id": 100 + i, "maker": 100 + i, "songs": [song(1 if i < 2 else 2)] * 10} for i in range(10)]
        own = scene.own_artists({"a": (big, {1: 10}), "b": (some, {1: 2, 2: 8})})
        self.assertIn(1, own["a"])
        self.assertNotIn(1, own["b"])

    def test_related_sounds_can_share_an_artist(self):
        song = lambda a: {"track": a, "artist": a, "added": 1}
        lists = lambda base: [{"id": base + i, "maker": base + i, "songs": [song(1)] * 10} for i in range(5)]
        scenes = {"a": (lists(0), {1: 5}), "b": (lists(50), {1: 5})}
        self.assertEqual(scene.own_artists(scenes), {"a": set(), "b": set()})
        both = scene.own_artists(scenes, {"a": {"b"}, "b": {"a"}})
        self.assertEqual(both, {"a": {1}, "b": {1}})

    def test_one_person_gets_at_most_two_playlists(self):
        lists = [{"id": i, "maker": 1, "fans": i, "songs": []} for i in range(5)]
        self.assertEqual([p["id"] for p in scene._cap_per_maker(lists)], [4, 3])


class Scoring(unittest.TestCase):
    def test_newcomer_is_three_years(self):
        self.assertTrue(score.is_newcomer("2023-12-24", TODAY))
        self.assertFalse(score.is_newcomer("2023-12-23", TODAY))
        self.assertFalse(score.is_newcomer(None, TODAY))
        self.assertEqual(score.years_before(date(2028, 2, 29), 3), date(2025, 2, 28))

    def test_reissue_is_dated_by_its_recording_code(self):
        self.assertEqual(score.song_date({"released": "2025-03-01", "isrc": "JPVI08400123"}, TODAY).year, 1984)
        self.assertEqual(score.song_date({"released": "2001-03-07", "isrc": "GBDUW0000059"}, TODAY).year, 2000)
        self.assertEqual(score.song_date({"released": "2026-03-07", "isrc": "ZAABC2600059"}, TODAY), date(2026, 3, 7))
        self.assertIsNone(score.song_date({"released": "0000-00-00", "isrc": ""}, TODAY))

    def test_newcomer_share_finds_the_planted_answer(self):
        snap = raw_snapshot()
        for sound, truth in (("open", 0.5), ("closed", 0.1)):
            sample = [(i, {"track": t, "artist": a}) for i, t, a in snap["sounds"][sound]["sample"] if a != World.STAR]
            got = score.newcomer_share(sample, {int(a): d for a, d in snap["first_release"].items()}, TODAY)
            self.assertLess(got["low"], truth)
            self.assertGreater(got["high"], truth)

    def test_playlist_adds_ignore_playlists_that_delete_old_songs(self):
        rotating = {"songs": [{"added": stamp(10)}] * 50}
        keeper = {"songs": [{"added": stamp(10)}] * 9 + [{"added": stamp(200)}] * 27 + [{"added": stamp(600)}] * 5}
        self.assertEqual(score.playlist_adds([rotating, keeper], TODAY), [(9, 27)])

    def test_ratio_is_one_when_the_monthly_rate_is_level(self):
        got = score.ratio_with_range([(9, 27)] * 20)
        self.assertAlmostEqual(got["value"], 1.02, places=2)

    def test_too_little_data_gives_no_number(self):
        self.assertIsNone(score.ratio_with_range([(9, 27)] * 3))
        self.assertIsNone(score.share_with_range([]))
        self.assertIsNone(score.tempo([], {}, 100, 120))

    def period(self, plays, start, end, fan=0, updated=722):
        return {"plays": plays, "from": start * 86400, "to": end * 86400, "updated": updated * 86400, "biggest_fan": fan}

    def test_one_devoted_listener_does_not_make_a_trend(self):
        site = Brainz().all_plays()
        artist = {"now": self.period(357 * 10 + 8100, 365, 730, fan=8100), "before": self.period(365 * 10 + 100, 0, 365, fan=100)}
        self.assertAlmostEqual(score.plays_growth([artist] * 8, site)["value"], 1.0, places=2)

    def test_a_year_still_running_is_averaged_over_the_days_so_far(self):
        # ten days into the year, ten plays a day in both years: level, not a collapse
        site = [[0, 365 * 86400, 365000], [365 * 86400, 396 * 86400, 10000]]
        artist = {"now": self.period(100, 365, 730, updated=375), "before": self.period(3650, 0, 365, updated=375)}
        got = score.plays_growth([artist] * 8, site)
        self.assertAlmostEqual(got["value"], 1.0, places=2)

    def test_growth_is_measured_against_everyone_else(self):
        site = [[0, 365 * 86400, 365000], [365 * 86400, 730 * 86400, 2 * 357000]]  # the whole site doubled
        artist = {"now": self.period(357 * 20, 365, 730), "before": self.period(365 * 10, 0, 365)}
        self.assertAlmostEqual(score.plays_growth([artist] * 8, site)["value"], 1.0, places=2)

    def test_an_act_nobody_played_last_year_still_counts(self):
        site = Brainz().all_plays()
        level = {"now": self.period(357 * 10, 365, 730), "before": self.period(365 * 10, 0, 365)}
        fresh = {"now": self.period(357 * 80, 365, 730), "before": None}
        self.assertAlmostEqual(score.plays_growth([level] * 8 + [fresh], site)["value"], 2.0, places=2)

    def test_share_of_plays_that_go_to_new_acts(self):
        plays = lambda n: self.period(357 * n, 365, 730)
        acts = [("2025-01-01", plays(3))] * 10 + [("2010-01-01", plays(7))] * 10 + [(None, plays(500))]
        got = score.newcomer_plays(acts, TODAY)
        self.assertAlmostEqual(got["value"], 0.3, places=2)
        self.assertTrue(got["low"] < 0.3 < got["high"])

    def test_one_week_in_the_news_is_not_growth(self):
        level, news, usual = [100] * 13, [100] * 12 + [9000], [0.9, 1.0, 1.1] * 5
        self.assertAlmostEqual(score.readers_growth(level + news, usual)["value"], 1.0)
        self.assertEqual(score.direction(score.readers_growth(level + news, usual)), "flat")
        self.assertEqual(score.direction(score.readers_growth(level + [200] * 13, usual)), "up")
        self.assertIsNone(score.readers_growth([2] * 26, usual))

    def test_a_change_that_ordinary_articles_show_too_is_not_growth(self):
        level, more, wild = [100] * 13, [130] * 13, [0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.4, 1.5] * 2
        self.assertEqual(score.direction(score.readers_growth(level + more, [1.0] * 10)), "up")
        self.assertEqual(score.direction(score.readers_growth(level + more, wild)), "flat")
        self.assertEqual(score.direction(score.readers_growth(level + more, [1.3] * 10)), "flat")
        self.assertIsNone(score.readers_growth(level + more, [1.0] * 3))

    def test_one_huge_playlist_cannot_speak_for_a_scene(self):
        songs = [{"track": i, "artist": 1, "added": stamp(5 + i % 100)} for i in range(500)]
        got = score.recent_spots([{"songs": songs}], TODAY)
        self.assertEqual(len(got), score.PER_PLAYLIST)
        self.assertEqual(max(score.day_of(s["added"]) for _, s in got), score.day_of(stamp(5)))

    def test_tempo_folds_half_time(self):
        tracks = {i: {"bpm": 56} for i in range(20)}
        got = score.tempo([(0, {"track": i}) for i in range(20)], tracks, 108, 116)
        self.assertEqual(got["middle"], 112)

    def test_verdicts(self):
        self.assertEqual(score.growth_verdict(["up", "up", "flat"]), "growing")
        self.assertEqual(score.growth_verdict(["up", "flat"]), "maybe growing")
        self.assertEqual(score.growth_verdict(["up", "down"]), "mixed")
        self.assertEqual(score.growth_verdict(["unknown"]), "not enough data")
        self.assertEqual(score.direction({"low": 0.9, "high": 1.4}), "flat")
        self.assertEqual(score.room_verdict({"low": 0.4, "high": 0.6}, 0.3), "open")


class Report(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sounds, cls.scenes, cls.week = everything()
        cls.result = report.build(cls.scenes, cls.week, cls.sounds, cls.week["arrivals"])
        cls.rows = {r["sound"]: r for r in cls.result["sounds"]}

    def test_the_planted_winner_wins(self):
        self.assertEqual(self.rows["open"]["growth"], "growing")
        self.assertEqual(self.rows["open"]["room"], "open")
        self.assertEqual(self.rows["closed"]["room"], "hard to enter")
        self.assertNotIn(self.rows["closed"]["growth"], ("growing", "maybe growing"))

    def test_each_source_finds_the_planted_growth(self):
        self.assertAlmostEqual(self.rows["open"]["plays"], 100, delta=3)
        self.assertAlmostEqual(self.rows["closed"]["plays"], 0, delta=3)
        self.assertAlmostEqual(self.rows["open"]["readers"], 122, delta=1)  # doubled while others lost a tenth
        self.assertAlmostEqual(self.rows["closed"]["readers"], 0, delta=1)

    def test_an_article_written_lately_does_not_look_like_growth(self):
        self.assertEqual(self.week["readers"]["open"]["languages"], ["en"])

    def test_new_names_are_newcomers_of_the_right_sound_with_a_reason(self):
        people = [p for p in self.result["people"] if p["sound"] == "open"]
        self.assertEqual(len(people), report.NAMES_SHOWN + 1)
        self.assertTrue(all(p["artist"].startswith("open new") and "playlist maker" in p["why"] for p in people[:-1]))
        self.assertEqual((people[-1]["artist"], people[-1]["why"]), ("Fresh Face", "released \u201cNew Song\u201d with open old 100"))

    def test_only_true_newcomers_arrive_and_only_through_music_made_together(self):
        self.assertEqual([(a["sound"], a["mbid"]) for a in self.week["arrivals"]], [("open", "mbid-900")])

    def test_an_arrival_is_listened_to_from_then_on(self):
        self.assertIn("mbid-900", self.week["listening"]["chosen"]["open"])

    def test_charts_count_home_and_abroad_and_leave_the_star_out(self):
        self.assertEqual((self.rows["open"]["charts_home"], self.rows["open"]["chart_countries"]), (1, "Namibia"))
        self.assertEqual((self.rows["closed"]["charts_home"], self.rows["closed"]["charts_abroad"]), (0, 0))

    def test_in_january_last_year_is_compared_with_the_year_we_saved(self):
        january, brainz = date(2027, 1, 15), Brainz(day=379)
        with tempfile.TemporaryDirectory() as folder:
            cache = Cache(folder + "/cache.json")
            read = lambda earlier: weekly.read_week(self.sounds, self.scenes, earlier, january, brainz, brainz, Wiki(), Apple(), cache, Cache(folder + "/today.json"), say=quiet)
            week = read([self.week])
        with tempfile.TemporaryDirectory() as folder:
            first_ever = read([])
        rows = {r["sound"]: r for r in report.build(self.scenes, week, self.sounds)["sounds"]}
        self.assertEqual(week["listening"]["years"], [2026, 2025])
        self.assertAlmostEqual(rows["open"]["plays"], 100, delta=3)
        self.assertAlmostEqual(rows["closed"]["plays"], 0, delta=3)
        self.assertIsNone(report.build(self.scenes, first_ever, self.sounds)["sounds"][0]["plays"])

    def test_old_playlists_stop_deciding_and_plays_take_over(self):
        late = dict(self.week, date="2027-11-01")
        got = report.build(self.scenes, late, self.sounds)
        self.assertEqual(got["summary"][0]["room_from"], "plays")
        self.assertTrue(all(r["adds"] is None for r in got["sounds"]))

    def test_tempo_is_the_measured_one_when_there_is_one(self):
        self.assertGreater(self.rows["open"]["tempo_songs"], 14)
        silent = json.loads(json.dumps(self.scenes))
        silent["sounds"]["open"]["tempo"] = None
        row = report.build(silent, self.week, self.sounds)["sounds"][0]
        self.assertEqual((row["tempo_low"], row["tempo_high"], row["tempo_songs"]), (108, 116, 0))

    def test_song_age_and_reading_history(self):
        self.assertEqual(self.rows["open"]["songs_under_a_year"], 100)
        self.assertIn({"sound": "closed", "month": "2026-10", "readers": 100.0}, self.result["interest"])
        self.assertEqual({row["month"] for row in self.result["interest"]}, {"2026-10", "2026-11"})  # not the running month

    def test_everything_saved_survives_json(self):
        for part in (self.scenes, self.week, self.result):
            json.loads(json.dumps(part))

    def test_what_goes_in_the_repository_names_no_playlist_or_its_maker(self):
        def keys(x):
            if isinstance(x, dict):
                return set(x).union(*map(keys, x.values()))
            return set().union(*map(keys, x)) if isinstance(x, list) else set()

        self.assertFalse({"id", "maker", "songs"} & keys([self.scenes, self.week, self.result]))


class Answer:
    def __init__(self, body, status=200):
        self.raw, self.status = json.dumps(body).encode(), status

    def read(self):
        return self.raw

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


class Network(unittest.TestCase):
    def site(self, answers, inspect=None):
        queue = list(answers)

        def opener(req):
            item = queue.pop(0)
            if isinstance(item, Exception):
                raise item
            return item

        return Site("https://example.test", 1000, inspect=inspect, opener=opener, sleep=lambda _: None)

    def error(self, code):
        return urllib.error.HTTPError("https://example.test/x", code, "no", {}, io.BytesIO())

    def test_waits_and_retries_when_told_to_slow_down(self):
        busy = {"error": {"code": 4, "message": "Quota limit exceeded"}}
        self.assertEqual(self.site([Answer(busy), Answer({"id": 1})], _deezer_state).get("/x"), {"id": 1})
        site = self.site([self.error(429), Answer({"id": 2})])
        gap = site.gap
        self.assertEqual(site.get("/x"), {"id": 2})
        self.assertGreater(site.gap, gap)  # and stays slower afterwards

    def test_missing_is_none_and_refusal_is_an_error(self):
        self.assertIsNone(self.site([Answer({"error": {"code": 800}})], _deezer_state).get("/x"))
        self.assertIsNone(self.site([self.error(404)]).get("/x"))
        with self.assertRaises(SourceError):
            self.site([self.error(401)]).get("/x")
        with self.assertRaises(SourceError):
            self.site([self.error(503)] * 6).get("/x")

    def test_first_release_stops_early_and_reads_every_page_otherwise(self):
        page = lambda dates, more: Answer({"data": [{"release_date": d} for d in dates], "next": "more" if more else None})
        deezer = Deezer(self.site([page(["2024-01-01", "2010-01-01"], True)], _deezer_state))
        self.assertEqual(deezer.first_release(1, "2022-01-01"), "2010-01-01")
        deezer = Deezer(self.site([page(["2025-01-01"], True), page(["2024-05-01", "0000-00-00"], False)], _deezer_state))
        self.assertEqual(deezer.first_release(1, "2022-01-01"), "2024-05-01")

    def asked(self, answers):
        """A site that also notes down every address it was asked for."""
        seen, queue = [], list(answers)

        def opener(req):
            seen.append(req)
            return queue.pop(0)

        return Site("https://example.test", 1000, opener=opener, sleep=lambda _: None), seen

    def test_wikipedia_addresses_and_languages(self):
        links, _ = self.asked([Answer({"entities": {"Q1": {"sitelinks": {
            "enwiki": {"title": "Funk carioca"}, "zh_min_nanwiki": {"title": "X"}, "commonswiki": {"title": "Y"}, "enwikiquote": {"title": "Z"}}}}})])
        views, seen = self.asked([Answer({"items": [{"timestamp": "2026120100", "views": 7}]})])
        wiki = Wikipedia(views, links)
        self.assertEqual(wiki.languages("en", ["Funk carioca"]), [{"en": "Funk carioca", "zh-min-nan": "X"}])
        self.assertEqual(wiki.readers("pt", "Funk/ç a", date(2026, 12, 1), date(2026, 12, 2)), {date(2026, 12, 1): 7})
        self.assertEqual(
            seen[0].full_url,
            "https://example.test/per-article/pt.wikipedia/all-access/user/Funk%2F%C3%A7_a/daily/2026120100/2026120200",
        )

    def test_an_article_nobody_linked_is_not_found(self):
        links, _ = self.asked([Answer({"entities": {"-1": {"missing": ""}}})])
        self.assertEqual(Wikipedia(links, links).languages("id", ["Hipdut"]), [])

    def test_earliest_release_reads_partial_dates_and_every_page(self):
        groups = lambda dates: Answer({"release-group-count": 3, "release-groups": [{"first-release-date": d} for d in dates]})
        site, seen = self.asked([Answer({"name": "A"}), groups(["2025-03-02", ""]), groups(["2024"])])
        self.assertEqual(MusicBrainz(site).artist("m", "2023-12-24"), {"name": "A", "first": "2024-01-01"})
        self.assertIn("offset=2", seen[-1].full_url)

    def test_listener_totals_are_asked_for_once_each(self):
        site, seen = self.asked([Answer([{"artist_mbid": "a", "total_listen_count": 9, "total_user_count": 3}, {"artist_mbid": "b", "total_listen_count": None, "total_user_count": None}])])
        self.assertEqual(ListenBrainz(site).totals(["a", "b", "a"]), {"a": [9, 3], "b": [0, 0]})
        self.assertEqual(json.loads(seen[0].data), {"artist_mbids": ["a", "b"]})

    def test_a_country_without_a_chart_is_empty(self):
        self.assertEqual(AppleMusic(self.site([self.error(404)])).top_songs("CU"), [])

    def test_credit_lines_give_every_name(self):
        names = weekly.credited("Wisin & Yandel, Karol G feat. DJ X")
        self.assertTrue({"wisinyandel", "wisin", "karolg", "djx"} <= names)
        self.assertNotIn("x", names)

    def test_names_compare_without_accents_or_punctuation(self):
        self.assertEqual(plain("Beéle & Ovy-On"), plain("beele ovy on"))


if __name__ == "__main__":
    unittest.main()
