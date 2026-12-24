import io
import json
import tempfile
import unittest
import urllib.error
from datetime import date, timedelta

from tests.world import TODAY, Brainz, World, stamp
from tracker import report, scene, score
from tracker.collect import Cache, collect
from tracker.net import Site, SourceError
from tracker.sources import Deezer, _deezer_state, plain


def snapshot():
    world, brainz = World(), Brainz()
    with tempfile.TemporaryDirectory() as folder:
        return collect(world.sounds, TODAY, world, brainz, brainz, Cache(folder + "/cache.json"), say=lambda *_: None)


class Collecting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snap = snapshot()

    def test_keeps_real_playlists_and_drops_party_mix_and_single_artist(self):
        for s in ("open", "closed"):
            self.assertEqual(len(self.snap["sounds"][s]["playlists"]), 30)

    def test_a_star_playlisted_everywhere_belongs_to_no_sound(self):
        for s in ("open", "closed"):
            self.assertNotIn(World.STAR, self.snap["sounds"][s]["own"])
            self.assertNotIn(World.STAR, self.snap["sounds"][s]["listened"])

    def test_reports_known_artists_it_could_not_find(self):
        self.assertEqual(self.snap["sounds"]["open"]["anchors_missing"], ["Nobody Known"])

    def test_snapshot_holds_no_account_numbers(self):
        makers = {p["maker"] for p in self.snap["sounds"]["open"]["playlists"]}
        self.assertEqual(makers, set(range(30)))

    def test_snapshot_survives_json(self):
        self.assertEqual(json.loads(json.dumps(self.snap)), self.snap)


class SceneRules(unittest.TestCase):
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
        snap = snapshot()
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
        artist = {"now": self.period(357 * 10 + 8100, 365, 730, fan=8100), "then": self.period(365 * 10 + 100, 0, 365, fan=100)}
        self.assertAlmostEqual(score.plays_growth([artist] * 8, "now", "then", site)["value"], 1.0, places=2)

    def test_a_year_still_running_is_averaged_over_the_days_so_far(self):
        # ten days into the year, ten plays a day in both years: level, not a collapse
        site = [[0, 365 * 86400, 365000], [365 * 86400, 396 * 86400, 10000]]
        artist = {"now": self.period(100, 365, 730, updated=375), "then": self.period(3650, 0, 365, updated=375)}
        got = score.plays_growth([artist] * 8, "now", "then", site)
        self.assertAlmostEqual(got["value"], 1.0, places=2)

    def test_growth_is_measured_against_everyone_else(self):
        site = [[0, 365 * 86400, 365000], [365 * 86400, 730 * 86400, 2 * 357000]]  # the whole site doubled
        artist = {"now": self.period(357 * 20, 365, 730), "then": self.period(365 * 10, 0, 365)}
        self.assertAlmostEqual(score.plays_growth([artist] * 8, "now", "then", site)["value"], 1.0, places=2)

    def test_planted_growth_is_found(self):
        snap = snapshot()
        for sound, truth in (("open", 2.0), ("closed", 1.0)):
            rows = [snap["plays"]["artists"][str(a)] for a in snap["sounds"][sound]["listened"]]
            self.assertAlmostEqual(score.plays_growth(rows, "this_year", "year", snap["plays"]["site"])["value"], truth, places=1)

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
        cls.result = report.build(snapshot(), World().sounds)
        cls.rows = {r["sound"]: r for r in cls.result["sounds"]}

    def test_the_planted_winner_wins(self):
        self.assertEqual(self.rows["open"]["growth"], "growing")
        self.assertEqual(self.rows["open"]["room"], "open")
        self.assertEqual(self.rows["closed"]["room"], "hard to enter")
        self.assertNotIn(self.rows["closed"]["growth"], ("growing", "maybe growing"))

    def test_new_names_are_newcomers_of_the_right_sound(self):
        names = [p["artist"] for p in self.result["people"] if p["sound"] == "open"]
        self.assertEqual(len(names), report.NAMES_SHOWN)
        self.assertTrue(all(n.startswith("open new") for n in names))

    def test_chart_counts_home_and_leaves_the_star_out(self):
        self.assertEqual(self.rows["open"]["charts_home"], 1)
        self.assertEqual(self.rows["closed"]["charts_home"], 0)
        self.assertEqual(self.rows["open"]["charts_abroad"], 0)

    def test_tempo_and_song_age(self):
        self.assertEqual(self.rows["open"]["bpm"], 112)
        self.assertEqual(self.rows["open"]["songs_under_a_year"], 100)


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
        self.assertEqual(self.site([self.error(429), Answer({"id": 2})]).get("/x"), {"id": 2})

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

    def test_names_compare_without_accents_or_punctuation(self):
        self.assertEqual(plain("Beéle & Ovy-On"), plain("beele ovy on"))


if __name__ == "__main__":
    unittest.main()
