"""A player ruled out after the projection feed last moved: he projects 0 and his teammates pick up his work
(Tommy, 2026-12-13: Swift ruled out, Monangai's projection never rose; the GM didn't know Swift was out)."""
import unittest
from datetime import date

from api import cache, projections
from league_ai import injury_outlook as io
from league_ai.tools.nfl import with_live_status
from league_ai.vacated import counts_this_game, redistribute

LINES = {
    "swift": {"pos": "RB", "team": "CHI", "stats": {"rush_att": 15, "rush_yd": 70, "rush_td": 0.5, "rec_tgt": 4, "rec": 3, "rec_yd": 20, "gp": 1}},
    "mona": {"pos": "RB", "team": "CHI", "stats": {"rush_att": 6, "rush_yd": 26, "rec_tgt": 1, "rec": 1, "rec_yd": 6}},
    "rb3": {"pos": "RB", "team": "CHI", "stats": {"rush_att": 1, "rush_yd": 4}},
    "wr": {"pos": "WR", "team": "CHI", "stats": {"rec_tgt": 8, "rec": 5, "rec_yd": 60}},
    "other": {"pos": "RB", "team": "GB", "stats": {"rush_att": 14, "rush_yd": 60}},
}


class RedistributeTest(unittest.TestCase):
    def test_out_back_zeroed_and_work_goes_to_teammates_at_his_position(self):
        changed, notes = redistribute(LINES, ["swift"])
        self.assertEqual(changed["swift"]["stats"], {})
        mona = changed["mona"]["stats"]
        # 80% of Swift's work, split by carries + targets (Monangai 7 of 8)
        self.assertAlmostEqual(mona["rush_att"], 6 + 15 * 0.8 * 7 / 8)
        self.assertAlmostEqual(mona["rush_td"], 0.5 * 0.8 * 7 / 8)
        self.assertNotIn("gp", {k for k in mona if k not in LINES["mona"]["stats"]})
        self.assertGreater(changed["rb3"]["stats"]["rush_att"], 1)
        self.assertNotIn("wr", changed)
        self.assertNotIn("other", changed)
        self.assertEqual(notes["mona"], ["swift"])

    def test_feed_already_caught_up_moves_nothing(self):
        lines = {**LINES, "swift": {"pos": "RB", "team": "CHI", "stats": {}}}
        changed, _ = redistribute(lines, ["swift"])
        self.assertEqual(set(changed), {"swift"})

    def test_counts_only_close_to_kickoff(self):
        today = date(2026, 12, 13)
        self.assertTrue(counts_this_game("2026-12-13", today))
        self.assertTrue(counts_this_game("2026-12-15", today))
        self.assertFalse(counts_this_game("2026-12-20", today))
        self.assertFalse(counts_this_game("2026-12-07", today))
        self.assertFalse(counts_this_game(None, today))


class _Q:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


class _Client:
    def table(self, name):
        return _Q([{"sleeper_id": "swift", "team": "CHI", "injury_status": "Out"}])


class RuledOutLinesTest(unittest.TestCase):
    def test_uses_live_feed_and_game_date(self):
        cache._cache.pop(("live_out_ids",), None)
        games = {"CHI": {"gameday": "2026-12-13"}, "GB": {"gameday": "2026-12-13"}}
        got = projections.ruled_out_lines(_Client(), LINES, games, today=date(2026, 12, 13))
        self.assertEqual(got["swift"]["stats"], {})
        self.assertGreater(got["mona"]["stats"]["rush_att"], 6)
        cache._cache.pop(("live_out_ids",), None)
        later = projections.ruled_out_lines(_Client(), LINES, games, today=date(2026, 12, 8))
        self.assertIs(later, LINES)
        cache._cache.pop(("live_out_ids",), None)


class LiveStatusTest(unittest.TestCase):
    rates = {("pos:RB", "Questionable", "Limited"): {"rate": 0.6, "listings": 200}}

    def test_ruled_out_after_friday_report_counts_as_out(self):
        out = io.play_chance(position="RB", injury="ankle", official_status="Questionable", official_practice="Limited Participation in Practice",
                             sleeper_status="Out", sleeper_practice=None, espn_status="Questionable", return_date=None,
                             game_date=date.today().isoformat(), comments=None, rates=self.rates)
        self.assertLessEqual(out["probability"], 0.02)

    def test_live_questionable_does_not_override_official_out(self):
        out = io.play_chance(position="RB", injury="ankle", official_status="Out", official_practice=None, sleeper_status="Questionable",
                             sleeper_practice=None, espn_status=None, return_date=None, game_date=date.today().isoformat(), comments=None, rates=self.rates)
        self.assertLessEqual(out["probability"], 0.02)

    def test_injury_report_shows_live_status(self):
        got = with_live_status({"status": "Questionable", "injury": "ankle"}, "Out")
        self.assertEqual(got["status"], "Out")
        self.assertEqual(got["earlier_status"], "Questionable")
        self.assertEqual(with_live_status({"status": "Out"}, "Out"), {"status": "Out"})
        self.assertEqual(with_live_status({"status": "Out"}, None), {"status": "Out"})


if __name__ == "__main__":
    unittest.main()
