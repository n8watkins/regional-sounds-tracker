import contextlib
import io
import json
import tempfile
import time
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import track
from tests.world import TODAY, Apple, Brainz, Wiki, World, stamp
from tracker import countries, playlists, report, scene, score, weekly
from tracker.net import Patience, Site, SourceError
from tracker.playlists import Cache
from tracker.sources import AppleMusic, Deezer, ListenBrainz, MusicBrainz, Wikipedia, _deezer_state, plain

quiet = lambda *_: None


def raw_snapshot(world=None):
    world = world or World()
    with tempfile.TemporaryDirectory() as folder:
        return playlists.fetch(world.sounds, world.mainstream, TODAY, world, Cache(folder + "/cache.json"), Cache(folder + "/opened.json"), say=quiet)


def matched(raw, sounds, brainz):
    with tempfile.TemporaryDirectory() as folder:
        return playlists.match(playlists.measure(raw, sounds), raw, brainz, Cache(folder + "/cache.json"), say=quiet)


def a_week(sounds, scenes, brainz, apple=None, arrivals=(), today=TODAY, folder=None, wiki=None):
    if not folder:
        with tempfile.TemporaryDirectory() as folder:
            return a_week(sounds, scenes, brainz, apple, arrivals, today, folder, wiki)
    caches = Cache(folder + "/cache.json"), Cache(folder + "/today.json")
    return weekly.read_week(sounds, scenes, list(arrivals), today, brainz, brainz, wiki or Wiki(), apple or Apple(), *caches, say=quiet)


def everything():
    """The whole run on the made-up world: playlists once, then one week."""
    sounds, brainz = World().sounds, Brainz()
    scenes = matched(raw_snapshot(), sounds, brainz)
    return sounds, scenes, a_week(sounds, scenes, brainz)


class Collecting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = raw_snapshot()

    def test_keeps_real_playlists_and_drops_party_mixes_single_artists_and_copies(self):
        for s in ("open", "closed"):
            self.assertEqual(len(self.snap["sounds"][s]["playlists"]), 30)

    def test_pop_stars_on_the_lists_belong_to_no_sound_and_their_songs_do_not_count(self):
        for got in self.snap["sounds"].values():
            counted = {artist for p in got["playlists"] for _, artist, _ in p["songs"]}
            for star in (World.STAR, World.VISITOR):
                self.assertNotIn(star, got["own"])
                self.assertNotIn(star, counted)

    def test_a_local_hero_who_made_it_into_the_hits_still_belongs(self):
        self.assertIn(World.LOCAL_HERO, self.snap["sounds"]["open"]["own"])

    def test_reports_known_artists_it_could_not_find(self):
        self.assertEqual(self.snap["sounds"]["open"]["anchors_missing"], ["Nobody Known"])

    def test_snapshot_holds_no_account_numbers(self):
        makers = {p["maker"] for p in self.snap["sounds"]["open"]["playlists"]}
        self.assertEqual(makers, set(range(30)))

    def test_snapshot_survives_json(self):
        self.assertEqual(json.loads(json.dumps(self.snap)), self.snap)

    def test_a_snapshot_cut_short_carries_on_without_asking_twice(self):
        world, asked = World(), []
        world.playlist = lambda pid: asked.append(pid) or World.playlist(world, pid)
        with tempfile.TemporaryDirectory() as folder:
            caches = lambda: (Cache(folder + "/cache.json"), Cache(folder + "/opened.json"))
            world.track = lambda t: (_ for _ in ()).throw(SourceError("down"))
            with self.assertRaises(SourceError):
                playlists.fetch(world.sounds, world.mainstream, TODAY, world, *caches(), say=quiet)
            once, world.track = len(asked), World().track
            again = playlists.fetch(world.sounds, world.mainstream, TODAY, world, *caches(), say=quiet)
        self.assertEqual(len(asked), once)
        self.assertEqual(again, self.snap)

    def test_every_sound_is_saved_as_soon_as_it_is_read(self):
        world, saved = World(), []
        with tempfile.TemporaryDirectory() as folder:
            opened = Cache(folder + "/opened.json")
            opened.save = lambda: saved.append(len(opened.data.get("playlist", {})))
            playlists.fetch(world.sounds, world.mainstream, TODAY, world, Cache(folder + "/cache.json"), opened, say=quiet)
        self.assertEqual(saved[:4], [44, 88, 132, 142])


class Belonging(unittest.TestCase):
    """Who an artist is and when they started."""

    @classmethod
    def setUpClass(cls):
        cls.sounds, cls.snap = World().sounds, raw_snapshot()

    def start_of(self, scenes, sound, artist):
        return next(a["first"] for a in scenes["sounds"][sound]["artists"] if a["deezer"] == artist)

    def test_everyone_is_matched_by_a_link_a_recording_code_or_a_song_title(self):
        scenes = matched(self.snap, self.sounds, Brainz())
        for got in scenes["sounds"].values():
            self.assertTrue(got["artists"])
            for a in got["artists"]:
                self.assertEqual(a["mbid"], f"mbid-{a['deezer']}")

    def test_an_old_catalogue_new_to_streaming_is_not_a_new_act(self):
        snap = json.loads(json.dumps(self.snap))
        for track in snap["songs"]:
            if int(track) // 100 == 150:
                snap["songs"][track][1] = "JPSR07712640"
        self.assertEqual(self.start_of(playlists.measure(self.snap, self.sounds), "open", 150), "2025-02-01")
        self.assertEqual(self.start_of(playlists.measure(snap, self.sounds), "open", 150), "1977-07-01")

    def test_who_was_there_before_releasing_anything_is_not_a_new_act(self):
        told, sounds = [], [dict(s, anchors=["open new-150"]) for s in self.sounds]
        self.assertEqual(self.start_of(playlists.measure(self.snap, sounds, told.append), "open", 150), "2025-02-01")
        self.assertIn("open new-150", told[0])
        sounds = [dict(s, started={"Open New 150": 2008}) for s in sounds]
        self.assertEqual(self.start_of(playlists.measure(self.snap, sounds, self.fail), "open", 150), "2008-01-01")

    def test_a_second_page_of_the_same_person_is_not_a_new_act(self):
        snap = json.loads(json.dumps(self.snap))
        snap["names"]["150"] = "OPEN old-100"
        self.assertEqual(self.start_of(playlists.measure(snap, self.sounds), "open", 150), "2015-05-01")

    def test_songs_are_compared_without_their_guests(self):
        for title in ("Up To (feat. A & B)", "Up To ft. A", "Up To [Featuring A]", "Up To"):
            self.assertEqual(playlists._bare(title), "Up To")
        self.assertEqual(playlists._bare("Left Soft Features"), "Left Soft Features")


class BadLuck(unittest.TestCase):
    """A few questions that keep failing cost a few answers. A site that is down costs its part of the week."""

    def fail(self, *_):
        raise SourceError("broken")

    def test_a_snapshot_survives_a_broken_playlist_and_a_broken_artist(self):
        world, playlist, first = World(), World.playlist, World.first_release
        world.playlist = lambda pid: self.fail() if pid == 100001 else playlist(world, pid)
        world.first_release = lambda a, cutoff: self.fail() if a == 151 else first(world, a, cutoff)
        with tempfile.TemporaryDirectory() as folder:
            cache = Cache(folder + "/cache.json")
            snap = playlists.fetch(world.sounds, world.mainstream, TODAY, world, cache, Cache(folder + "/opened.json"), say=quiet)
        self.assertEqual(len(snap["sounds"]["open"]["playlists"]), 29)
        self.assertNotIn("151", cache.data["first_release"])  # to be asked again next time

    def test_a_site_that_is_down_stops_the_snapshot(self):
        for question in ("first_release", "search_playlists"):
            world = World()
            setattr(world, question, self.fail)
            with self.assertRaises(SourceError):
                raw_snapshot(world)

    def test_one_search_that_fails_stops_the_snapshot_before_it_loses_a_sound(self):
        world = World()
        world.search_playlists = lambda q: self.fail() if q == "closed" else World.search_playlists(world, q)
        with self.assertRaises(SourceError):
            raw_snapshot(world)

    def test_a_long_run_tolerates_scattered_failures_but_not_a_mostly_broken_site(self):
        ask = lambda patience, broken: patience(self.fail if broken else lambda: 1)
        patience = Patience()
        for i in range(5000):  # one question in fifty fails
            ask(patience, i % 50 == 0)
        self.assertEqual(len(patience.failed), 100)
        with self.assertRaises(SourceError):
            patience = Patience()
            for i in range(200):  # one in three
                ask(patience, i % 3 == 0)
        with self.assertRaises(SourceError):
            for _ in range(10):  # ten in a row
                ask(Patience() if _ == 0 else patience, True)

    def test_an_artist_we_could_not_read_is_left_out_not_counted_as_unplayed(self):
        sounds, scenes, _ = everything()
        brainz = Brainz()
        brainz.listeners = lambda mbid, period: self.fail() if (mbid, period) == ("mbid-100", "quarter") else Brainz.listeners(brainz, mbid, period)
        week = a_week(sounds, scenes, brainz)
        self.assertNotIn("mbid-100", week["listening"]["artists"])
        self.assertIn("mbid-101", week["listening"]["artists"])

    def test_numbers_of_an_older_period_mean_nobody_listened_since(self):
        sounds, scenes, _ = everything()
        brainz, older = Brainz(), Brainz(date(2026, 8, 1))
        brainz.listeners = lambda mbid, period: Brainz.listeners(older if (mbid, period) == ("mbid-100", "quarter") else brainz, mbid, period)
        got = a_week(sounds, scenes, brainz)["listening"]["artists"]
        self.assertNotIn("quarter", got["mbid-100"])
        self.assertIn("year", got["mbid-100"])
        self.assertIn("quarter", got["mbid-101"])

    def test_a_week_cut_short_picks_up_where_it_stopped(self):
        sounds, scenes, whole = everything()
        brainz, broken = Brainz(), Apple()
        broken.top_songs = self.fail
        with tempfile.TemporaryDirectory() as folder:
            first = a_week(sounds, scenes, brainz, broken, folder=folder)
            self.assertEqual((first["missing"], first["charts"], first["readers"]), (["charts"], {}, whole["readers"]))
            brainz.listeners = self.fail  # must not be asked again
            again = a_week(sounds, scenes, brainz, folder=folder)
        self.assertEqual(json.loads(json.dumps(again)), json.loads(json.dumps(whole)))

    def test_a_week_without_one_of_its_parts_can_still_be_shown(self):
        sounds, scenes, whole = everything()
        for part, column in (("listening", "listeners"), ("readers", "readers"), ("charts", "charts_abroad")):
            nothing = {"periods": {}, "chosen": {}, "artists": {}} if part == "listening" else {}
            rows = report.build(scenes, dict(whole, **{part: nothing}, missing=[part]), sounds)["sounds"]
            self.assertTrue(all(r[column] is None for r in rows))
            self.assertEqual(rows[0]["room"], "open")

    def test_a_part_cut_short_keeps_the_answers_it_had(self):
        sounds, scenes, whole = everything()
        brainz, asked = Brainz(), []
        def listeners(mbid, period, down_after=100):
            asked.append((mbid, period))
            return self.fail() if len(asked) > down_after else Brainz.listeners(brainz, mbid, period)
        brainz.listeners = listeners
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(a_week(sounds, scenes, brainz, folder=folder)["missing"], ["listening"])
            before, brainz.listeners = set(asked[:100]), lambda mbid, period: asked.append((mbid, period)) or Brainz.listeners(brainz, mbid, period)
            asked.clear()
            again = a_week(sounds, scenes, brainz, folder=folder)
        self.assertFalse(before & set(asked))
        self.assertEqual(json.loads(json.dumps(again)), json.loads(json.dumps(whole)))


    def test_a_snapshot_corrected_the_same_day_starts_the_week_afresh(self):
        sounds, scenes, _ = everything()
        fixed = json.loads(json.dumps(scenes))
        fixed["sounds"]["open"]["artists"] = fixed["sounds"]["closed"]["artists"]
        with tempfile.TemporaryDirectory() as folder:
            a_week(sounds, scenes, Brainz(), folder=folder)
            got = a_week(sounds, fixed, Brainz(), folder=folder)["listening"]["chosen"]
        self.assertEqual(got["open"], got["closed"])

    def test_an_empty_answer_that_looks_odd_is_asked_again(self):
        sounds, scenes, whole = everything()
        brainz, asked = Brainz(), []

        def listeners(mbid, period):  # everything about one artist and one period of another come back empty the first time
            asked.append((mbid, period))
            hiccup = mbid == "mbid-100" or (mbid, period) == ("mbid-101", "quarter")
            return None if hiccup and asked.count((mbid, period)) == 1 else Brainz.listeners(brainz, mbid, period)

        brainz.listeners = listeners
        self.assertEqual(a_week(sounds, scenes, brainz), whole)
        self.assertEqual(asked.count(("mbid-102", "quarter")), 1)

    def test_half_an_answer_from_wikipedia_is_no_answer(self):
        sounds, scenes, whole = everything()
        for step in ("daily", "monthly"):
            wiki = Wiki()
            wiki.readers = lambda language, title, start, end, how="daily": (
                self.fail() if (title, language, how) == ("open", "en", step) else Wiki.readers(wiki, language, title, start, end, how)
            )
            got = a_week(sounds, scenes, Brainz(), wiki=wiki)["readers"]
            self.assertNotIn("open", got)
            self.assertEqual(got["closed"], whole["readers"]["closed"])

    def test_wikipedia_gets_a_time_limit_and_carries_on_at_the_next_start(self):
        sounds, scenes, whole = everything()
        wiki, asked = Wiki(), []
        wiki.readers = lambda *question: asked.append(question) or Wiki.readers(wiki, *question)
        clock = mock.patch("tracker.net.time.monotonic", lambda: 60.0 * len(asked))  # a minute for each answer
        with tempfile.TemporaryDirectory() as folder:
            with clock:
                first = a_week(sounds, scenes, Brainz(), wiki=wiki, folder=folder)
            self.assertEqual((first["missing"], first["charts"]), (["readers"], whole["charts"]))
            self.assertEqual(a_week(sounds, scenes, Brainz(), wiki=wiki, folder=folder), whole)
        self.assertEqual(len(asked), len(set(asked)))

    def test_a_comparison_article_with_a_gap_is_left_out(self):
        sounds, scenes, whole = everything()
        wiki = Wiki()
        wiki.readers = lambda language, title, *when: self.fail() if title == "Kwaito" else Wiki.readers(wiki, language, title, *when)
        got = a_week(sounds, scenes, Brainz(), wiki=wiki)["readers"]
        self.assertEqual(len(got["open"]["others"]), len(whole["readers"]["open"]["others"]) - 1)


class Command(unittest.TestCase):
    """track.py itself, from start to finish, with stand-ins for the sites."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home, self.world = Path(folder.name), World()
        self.write_list(self.world.sounds)
        for name, value in (("HERE", self.home), ("Deezer", lambda: self.world), ("ListenBrainz", Brainz), ("MusicBrainz", Brainz), ("Wikipedia", Wiki), ("AppleMusic", Apple)):
            patch = mock.patch.object(track, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def write_list(self, sounds):
        (self.home / "sounds.json").write_text(json.dumps({"mainstream": self.world.mainstream, "sounds": sounds}), encoding="utf-8")

    def run_it(self, *words):
        said = io.StringIO()
        with mock.patch("sys.argv", ["track.py", *words]), contextlib.redirect_stdout(said):
            track.main()
        return said.getvalue()

    def latest(self, part="sounds", data="data"):
        return json.loads((self.home / data / "latest" / f"{part}.json").read_text(encoding="utf-8"))

    def test_a_whole_run_and_the_same_table_again_without_the_internet(self):
        self.assertIn("open", self.run_it("--playlists"))
        rows = self.latest()
        self.assertEqual([r["room"] for r in rows], ["open", "hard to enter", "in between"])
        self.world.playlist = self.world.search_playlists = self.fail
        for how in ("--offline", "--recount"):
            self.run_it(how)
            self.assertEqual(self.latest(), rows)

    def test_an_emptier_snapshot_never_replaces_a_good_one(self):
        self.run_it("--playlists")
        good = (self.home / "data" / "playlists.json").read_bytes()
        (self.home / "data" / "raw" / "opened.json").unlink()
        self.world.playlist = lambda pid: None
        with self.assertRaises(SystemExit):
            self.run_it("--playlists")
        self.assertEqual((self.home / "data" / "playlists.json").read_bytes(), good)

    def test_trying_one_sound_after_another(self):
        for sound in ("open", "closed"):
            self.run_it("--only", sound)
            self.assertEqual([r["sound"] for r in self.latest(data="data/try")], [sound])
        self.assertFalse((self.home / "data" / "latest").exists())


class TheList(unittest.TestCase):
    """sounds.json is written by hand, so check it for slips."""

    sounds = json.loads((Path(__file__).parent.parent / "sounds.json").read_text(encoding="utf-8"))["sounds"]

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
        self.assertEqual(scene.outsiders({"a": (big, {1: 10}), "b": (some, {1: 2, 2: 8})}), {"a": set(), "b": {1}})

    def test_related_sounds_can_share_an_artist(self):
        song = lambda a: {"track": a, "artist": a, "added": 1}
        lists = lambda base: [{"id": base + i, "maker": base + i, "songs": [song(1)] * 10} for i in range(5)]
        scenes = {"a": (lists(0), {1: 5, 2: 2}), "b": (lists(50), {1: 5, 2: 5})}
        self.assertEqual(scene.outsiders(scenes), {"a": {1, 2}, "b": {1}})
        # someone at home in both belongs to both, someone who mostly belongs to one does not
        self.assertEqual(scene.outsiders(scenes, related={"a": {"b"}, "b": {"a"}}), {"a": {2}, "b": set()})

    def test_who_is_at_home_in_any_kind_of_general_hits_is_an_outsider(self):
        song = lambda a: {"track": a, "artist": a, "added": 1}
        lists = lambda base, a: [{"id": base + i, "maker": base + i, "songs": [song(a)]} for i in range(5)]
        rap, house = lists(200, 1), lists(300, 3)
        self.assertEqual(scene.outsiders({"a": (lists(0, 1), {1: 5, 2: 5})}, [rap, house]), {"a": {1}})

    def test_a_playlist_that_was_mostly_other_music_goes_with_it(self):
        lists = [{"id": i, "songs": [{"artist": a} for a in artists]} for i, artists in enumerate(([1, 1, 9], [1, 9, 9]))]
        self.assertEqual(scene.without(lists, {9}), [{"id": 0, "songs": [{"artist": 1}, {"artist": 1}]}])

    def test_one_person_gets_at_most_two_playlists(self):
        lists = [{"id": i, "maker": 1, "fans": i, "songs": [{"track": i}]} for i in range(5)]
        self.assertEqual([p["id"] for p in scene.each_once(lists)], [4, 3])

    def test_a_list_posted_under_many_accounts_counts_once(self):
        songs = lambda *tracks: [{"track": t} for t in tracks]
        lists = [{"id": i, "maker": i, "fans": 9 - i, "songs": songs(*range(i, i + 20))} for i in range(4)]
        lists.append({"id": 8, "maker": 8, "fans": 0, "songs": songs(*range(15, 45))})  # shares a few hits with the first
        self.assertEqual([p["id"] for p in scene.each_once(lists)], [0, 8])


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
        self.assertEqual(score.song_date({"released": "2026-12-20", "isrc": "FR9W12700460"}, TODAY), date(2026, 12, 20))  # next year's code, not 1927
        self.assertEqual(score.song_date({"released": "2026-12-20", "isrc": "FR9W13500460"}, TODAY), date(2026, 12, 20))  # nonsense

    def test_newcomer_share_finds_the_planted_answer(self):
        snap = raw_snapshot()
        for sound, truth in (("open", 0.5), ("closed", 0.1)):
            sample = [(i, {"track": t, "artist": a}) for i, t, a in snap["sounds"][sound]["sample"] if a != World.STAR]
            got = score.newcomer_share(sample, {int(a): d for a, d in snap["first_release"].items()}, TODAY)
            self.assertLess(got["low"], truth)
            self.assertGreater(got["high"], truth)

    def test_playlist_adds_ignore_playlists_that_delete_old_songs(self):
        rotating = {"created": "2024-01-01", "songs": [{"added": stamp(10)}] * 50}
        keeper = {"created": "2024-01-01", "songs": [{"added": stamp(10)}] * 9 + [{"added": stamp(200)}] * 27 + [{"added": stamp(600)}] * 5}
        self.assertEqual(score.playlist_adds([rotating, keeper], TODAY), [(9, 27)])

    def test_playlist_adds_ignore_copies_that_came_with_old_dates(self):
        songs = [{"added": stamp(200)}] * 27 + [{"added": stamp(600)}] * 5
        copy, unknown = {"created": "2026-08-01", "songs": songs}, {"created": "", "songs": songs}
        self.assertEqual(score.playlist_adds([copy, unknown], TODAY), [])

    def test_one_playlist_filled_by_the_hundred_does_not_decide_about_growth(self):
        full = {"created": "2024-01-01", "songs": [{"added": stamp(10)}] * 300 + [{"added": stamp(200)}] * 100 + [{"added": stamp(600)}]}
        self.assertEqual(score.playlist_adds([full], TODAY), [(30, 10)])

    def test_ratio_is_one_when_the_monthly_rate_is_level(self):
        got = score.ratio_with_range([(9, 27)] * 20)
        self.assertAlmostEqual(got["value"], 1.02, places=2)

    def test_too_little_data_gives_no_number(self):
        self.assertIsNone(score.ratio_with_range([(9, 27)] * 3))
        self.assertIsNone(score.share_with_range([]))
        self.assertIsNone(score.tempo([], {}, 100, 120))

    def test_growth_is_measured_against_the_other_sounds(self):
        change = lambda *artists: score.listeners_growth(list(artists))
        level, up = change(*[(75, 100)] * 10), change(*[(150, 100)] * 10)
        got = score.against_typical({"a": up, "b": level, "c": level, "d": None})
        self.assertEqual([score.direction(got[k]) for k in "abcd"], ["up", "flat", "flat", "unknown"])
        self.assertAlmostEqual(got["a"]["value"], 2.0)
        self.assertAlmostEqual(got["b"]["value"], 1.0)

    def test_an_act_nobody_played_last_year_still_counts(self):
        self.assertAlmostEqual(score.listeners_growth([(75, 100)] * 8 + [(600, 0)])["value"], 1.5)

    def test_one_hit_does_not_pass_for_a_scene(self):
        got = score.listeners_growth([(100, 100)] * 15 + [(3000, 100)])
        self.assertGreater(got["value"], 2)
        self.assertNotEqual(score.direction(got), "up")

    def test_a_handful_of_listeners_shows_no_trend(self):
        self.assertIsNone(score.listeners_growth([(9, 3)] * 6))
        self.assertIsNone(score.listeners_growth([(500, 100)] * 4))
        self.assertEqual(score.direction({"value": 1.1, "low": 0.6, "high": 1.9, "n": 5}), "unknown")  # could be anything

    def test_what_is_compared_depends_on_the_season(self):
        day = lambda *d: int(stamp(0) + (date(*d) - TODAY).days * 86400) // 86400
        year = lambda y: [day(y, 1, 1), day(y + 1, 1, 1)]
        read = lambda periods, got: {"periods": periods, "artists": {"m": got}}
        first_half, last_half = [day(2026, 1, 1), day(2026, 7, 1)], [day(2026, 7, 1), day(2027, 1, 1)]
        summer, autumn, spring = [day(2026, 7, 1), day(2026, 10, 1)], [day(2026, 10, 1), day(2027, 1, 1)], [day(2027, 1, 1), day(2027, 4, 1)]
        numbers = {"year": [100, 0], "half_yearly": [60, 0], "quarter": [30, 0]}
        december = read({"year": year(2025), "half_yearly": first_half, "quarter": summer}, numbers)
        self.assertEqual(score.now_and_before(december), {"m": (90, 100)})
        new_year = read({"year": year(2025), "half_yearly": last_half, "quarter": autumn}, numbers)  # the quarter lies inside the half
        self.assertEqual(score.now_and_before(new_year), {"m": (60, 100)})
        january = read({"year": year(2026), "half_yearly": last_half, "quarter": autumn}, dict(numbers, year=[140, 0]))
        self.assertEqual(score.now_and_before(january), {})
        self.assertEqual(score.now_and_before(january, [december]), {"m": (140, 100)})
        april = read({"year": year(2026), "half_yearly": last_half, "quarter": spring}, dict(numbers, year=[140, 0]))
        self.assertEqual(score.now_and_before(april, [december]), {"m": (30, 140)})

    def test_share_of_listeners_who_go_to_new_acts(self):
        acts = [("2025-01-01", 30)] * 10 + [("2010-01-01", 70)] * 10 + [(None, 5000)]
        got = score.newcomer_listeners(acts, TODAY)
        self.assertAlmostEqual(got["value"], 0.3, places=2)
        self.assertTrue(got["low"] < 0.3 < got["high"])
        self.assertIsNone(score.newcomer_listeners([("2010-01-01", 70)] * 12, TODAY))  # not one new name: nothing to go by

    def test_one_week_in_the_news_is_not_growth(self):
        level, news, usual = [100] * 13, [100] * 12 + [9000], [0.9, 1.0, 1.1] * 5
        self.assertAlmostEqual(score.readers_growth(level + news, usual)["value"], 1.0)
        self.assertEqual(score.direction(score.readers_growth(level + news, usual)), "flat")
        self.assertEqual(score.direction(score.readers_growth(level + [200] * 13, usual)), "up")
        self.assertIsNone(score.readers_growth([2] * 26, usual))

    def test_a_change_that_ordinary_articles_show_too_is_not_growth(self):
        level, more, wild = [100] * 13, [130] * 13, [0.7, 0.8, 0.9, 1.0, 1.1, 1.25, 1.4, 1.5] * 2
        self.assertEqual(score.direction(score.readers_growth(level + more, [1.0] * 10)), "up")
        self.assertNotIn(score.direction(score.readers_growth(level + more, wild)), ("up", "down"))
        self.assertEqual(score.direction(score.readers_growth(level + more, [1.3] * 10)), "flat")
        self.assertIsNone(score.readers_growth(level + more, [1.0] * 3))

    def test_songs_added_in_one_go_are_not_sorted_by_age(self):
        songs = [{"track": 1000 + i, "artist": i, "added": stamp(5)} for i in range(400)]  # the higher the number, the newer
        got = [s["track"] - 1000 for _, s in score.recent_spots([{"songs": songs}], TODAY)]
        self.assertTrue(120 < sum(got) / len(got) < 280)
        self.assertEqual(got, [s["track"] - 1000 for _, s in score.recent_spots([{"songs": songs[::-1]}], TODAY)])

    def test_one_hit_act_is_told_from_many_new_names(self):
        spots = lambda artists: [(i, {"artist": artists[i % len(artists)]}) for i in range(100)]
        first = {1: "2025-01-01", 2: "2025-01-01", 3: "2025-01-01", 9: "2010-01-01"}
        self.assertEqual([score.newcomer_share(spots(who), first, TODAY)["names"] for who in ([1, 9], [1, 2, 3, 9, 9, 9])], [1, 3])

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
        cls.result = report.build(cls.scenes, cls.week, cls.sounds)
        cls.rows = {r["sound"]: r for r in cls.result["sounds"]}

    def test_the_planted_winner_wins(self):
        self.assertEqual(self.rows["open"]["growth"], "growing")
        self.assertEqual(self.rows["open"]["room"], "open")
        self.assertEqual(self.rows["closed"]["room"], "hard to enter")
        self.assertEqual(self.rows["usual"]["room"], "in between")
        for level in ("closed", "usual"):
            self.assertEqual(self.rows[level]["growth"], "no clear change")
        self.assertEqual(self.result["summary"][0]["measured"], 3)

    def test_each_source_finds_the_planted_growth(self):
        self.assertAlmostEqual(self.rows["open"]["listeners"], 100, delta=3)
        self.assertAlmostEqual(self.rows["closed"]["listeners"], 0, delta=3)
        self.assertAlmostEqual(self.rows["open"]["adds"], 100, delta=15)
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

    def test_an_arrival_counts_as_a_new_act_but_not_as_growth(self):
        self.assertIn("mbid-900", self.week["listening"]["artists"])
        self.assertNotIn("mbid-900", self.week["listening"]["chosen"]["open"])
        without = report.build(self.scenes, dict(self.week, arrivals=[]), self.sounds)["sounds"][0]
        self.assertEqual(without["listeners"], self.rows["open"]["listeners"])
        self.assertEqual(self.rows["open"]["new_listeners_n"], without["new_listeners_n"] + 1)

    def test_names_that_came_in_through_the_wrong_artist_leave_with_them(self):
        later = dict(self.week["arrivals"][0], name="Friend", mbid="mbid-950", through="mbid-900")
        weeks = [self.week, dict(self.week, arrivals=[later])]
        self.assertEqual([a["mbid"] for a in weekly.still_here(weeks, self.scenes)], ["mbid-900", "mbid-950"])
        fixed = json.loads(json.dumps(self.scenes))
        fixed["sounds"]["open"]["artists"] = [a for a in fixed["sounds"]["open"]["artists"] if a["mbid"] != "mbid-100"]
        self.assertEqual(weekly.still_here(weeks, fixed), [])

    def test_a_name_that_playlists_already_know_is_not_a_new_arrival(self):
        known = next(iter(self.scenes["sounds"].values()))["artists"][0]["name"]
        same = dict(self.week["arrivals"][0], name=known.upper(), mbid="mbid-second-page")
        kept = weekly.still_here([dict(self.week, arrivals=[*self.week["arrivals"], same])], self.scenes)
        self.assertEqual([a["mbid"] for a in kept], ["mbid-900"])

    def test_charts_count_home_and_abroad_and_leave_the_star_out(self):
        self.assertEqual((self.rows["open"]["charts_home"], self.rows["open"]["chart_countries"]), (1, "Namibia"))
        self.assertEqual((self.rows["closed"]["charts_home"], self.rows["closed"]["charts_abroad"]), (0, 0))

    def test_in_january_last_year_is_compared_with_the_year_we_saved(self):
        january = date(2027, 1, 15)
        week = a_week(self.sounds, self.scenes, Brainz(january), arrivals=self.week["arrivals"], today=january)
        rows = {r["sound"]: r for r in report.build(self.scenes, week, self.sounds, [self.week])["sounds"]}
        self.assertAlmostEqual(rows["open"]["listeners"], 100, delta=3)
        self.assertAlmostEqual(rows["closed"]["listeners"], 0, delta=3)
        self.assertIsNone(report.build(self.scenes, week, self.sounds)["sounds"][0]["listeners"])

    def test_the_page_can_say_which_months_are_compared(self):
        s = self.result["summary"][0]
        self.assertEqual([s[k] for k in ("heard_from", "heard_to", "before_from", "before_to")], ["2026-01-01", "2026-09-30", "2025-01-01", "2025-12-31"])

    def test_old_playlists_stop_deciding_and_listeners_take_over(self):
        self.assertFalse(self.result["summary"][0]["adds_too_old"])
        self.assertNotEqual(self.rows["open"]["new"], self.rows["open"]["new_listeners"])
        late = dict(self.week, date="2027-11-01")
        got = report.build(self.scenes, late, self.sounds)
        self.assertEqual(got["summary"][0]["room_from"], "listeners")
        self.assertTrue(got["summary"][0]["adds_too_old"])
        for r in got["sounds"]:  # what is shown is what the verdict was based on
            self.assertIsNone(r["adds"])
            self.assertEqual(r["new"], r["new_listeners"])

    def test_no_charts_read_is_not_the_same_as_charting_nowhere(self):
        got = report.build(self.scenes, dict(self.week, charts={}), self.sounds)["sounds"]
        self.assertTrue(all(r["charts_abroad"] is None for r in got))

    def test_a_share_that_could_be_anything_gets_no_verdict(self):
        verdict = lambda low, high: score.room_verdict({"value": 0.3, "low": low, "high": high, "n": 90}, 0.3)
        self.assertEqual([verdict(0.35, 0.5), verdict(0.1, 0.2), verdict(0.25, 0.35), verdict(0.15, 0.45)], ["open", "hard to enter", "in between", "not enough data"])

    def test_the_known_tempo_is_shown_and_the_measured_one_only_without_it(self):
        row = self.rows["open"]
        self.assertEqual((row["tempo_low"], row["tempo_high"]), (108, 116))
        unknown = [dict(s, tempo=None) for s in self.sounds]
        row = report.build(self.scenes, self.week, unknown)["sounds"][0]
        self.assertEqual((row["tempo_low"], row["tempo_high"]), (112, 112))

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
        self.assertGreater(site.gap, gap)  # and stays slower for a while

    def test_slows_down_once_for_all_that_was_on_its_way_and_speeds_up_again(self):
        site = self.site([Answer({"id": 1})] * 60)
        usual, sent = site.gap, time.monotonic()
        for _ in range(6):
            site._too_fast(sent)
        self.assertAlmostEqual(site.gap, 1.5 * usual)
        for _ in range(60):
            site.get("/x")
        self.assertAlmostEqual(site.gap, usual)

    def test_missing_is_none_and_refusal_is_an_error(self):
        self.assertIsNone(self.site([Answer({"error": {"code": 800}})], _deezer_state).get("/x"))
        self.assertIsNone(self.site([self.error(404)]).get("/x"))
        for closed in (Answer({"error": {"code": 200, "type": "OAuthException"}}), Answer({"error": {"code": 300}}), self.error(401)):
            with self.assertRaises(SourceError):
                self.site([closed], _deezer_state).get("/x")
        for gone in (Answer({"error": {"code": 800}}), self.error(404)):  # a search always has an answer, even if it is an empty one
            with self.assertRaises(SourceError):
                Deezer(self.site([gone], _deezer_state)).search_playlists("x")
        with self.assertRaises(SourceError):
            self.site([self.error(503)] * 6).get("/x")

    def test_long_playlists_are_read_to_the_end(self):
        song = lambda i: {"id": i, "artist": {"id": 1, "name": "A"}, "time_add": i, "title": "T"}
        first = Answer({"id": 7, "title": "Long", "nb_tracks": 850, "tracks": {"data": [song(i) for i in range(1, 401)]}})
        rest = [Answer({"data": [song(i) for i in range(401, 801)], "next": "more"}), Answer({"data": [song(i) for i in range(801, 851)]})]
        site, seen = self.asked([first, *rest])
        self.assertEqual([s["track"] for s in Deezer(site).playlist(7)["songs"]], list(range(1, 851)))
        self.assertIn("/playlist/7/tracks?index=800&", seen[2].full_url)
        site, seen = self.asked([Answer({"id": 7, "nb_tracks": 900, "tracks": {"data": [song(1)] * 300}})])  # 600 are not available here
        self.assertEqual(len(Deezer(site).playlist(7)["songs"]), 300)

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

    def test_an_error_from_wikidata_is_not_an_empty_answer(self):
        links, _ = self.asked([Answer({"error": {"code": "maxlag"}})])
        with self.assertRaises(SourceError):
            Wikipedia(links, links).languages("en", ["Singeli"])

    def test_an_article_nobody_linked_is_not_found(self):
        links, _ = self.asked([Answer({"entities": {"-1": {"missing": ""}}})])
        self.assertEqual(Wikipedia(links, links).languages("id", ["Hipdut"]), [])

    def test_many_artists_are_dated_in_a_few_questions(self):
        groups = lambda *found: Answer({"release-groups": [
            {"first-release-date": day, "artist-credit": [{"name": who.upper(), "artist": {"id": who, "name": who.upper()}}]} for who, day in found]})
        site, seen = self.asked([
            groups(("a", "2009")), groups(("b", "2023-01-05"), ("x", "1999")), groups(),  # early work of a, then of b, then no more
            groups(("c", "2025-03-02"), ("c", "")), groups(("c", "2024")), groups(),      # everything by c
        ])
        got = MusicBrainz(site).starts(["a", "b", "c", "d"], "2023-12-24")
        self.assertEqual(got, {"a": {"name": "A", "first": "2009-01-01"}, "b": {"name": "B", "first": "2023-01-05"}, "c": {"name": "C", "first": "2024-01-01"}})
        self.assertIn("firstreleasedate", seen[2].full_url)
        self.assertNotIn("firstreleasedate", seen[3].full_url)

    def test_nobody_listened_is_not_an_error_and_names_are_dropped(self):
        body = {"payload": {"from_ts": 1, "to_ts": 2, "total_listen_count": 9, "total_user_count": 3, "listeners": [{"user_name": "someone", "listen_count": 5}]}}
        site, _ = self.asked([Answer(body), Answer("", 204)])
        self.assertEqual(ListenBrainz(site).listeners("m", "year"), {"from": 1, "to": 2, "people": 3, "plays": 9})
        self.assertIsNone(ListenBrainz(site).listeners("m", "year"))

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
