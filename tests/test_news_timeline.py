import unittest
from datetime import date, timedelta

from league_ai import news_timeline as nt

START = date(2026, 9, 13)  # week 1 Sunday


def games(team="LAR"):
    rows = []
    for w in range(1, 19):
        day = START + timedelta(days=7 * (w - 1))
        if w == 16:
            day = date(2026, 12, 25)
        rows.append({"week": w, "gameday": day.isoformat(), "home_team": team if w % 2 else "SEA", "away_team": "SEA" if w % 2 else team})
    return rows


TODAY = date(2026, 12, 16)  # week 15


class NewsTimelineTests(unittest.TestCase):
    def read(self, short, long=None, reported="2026-12-15", today=TODAY):
        return nt.read(short, long, reported, games(), "LAR", today)

    def test_coach_pushes_return_back_a_week(self):
        short = ("The coach was noncommittal about him being designated for return from injured reserve in Week 15. "
                 "A reporter said Sunday that he had a chance at practicing in Week 15.")
        long = ("Even if the team opens his window at some point this week, the club would be looking to bring him back for the "
                "Christmas Day game in Week 16 rather than for Sunday's matchup.")
        got = self.read(short, long)
        self.assertEqual(got["kind"], "back")
        self.assertEqual(got["week"], 16)
        self.assertEqual(got["sure"], "aiming")
        self.assertEqual(got["not_weeks"], [15])
        self.assertEqual(got["game"]["date"], "2026-12-25")
        self.assertEqual(nt.return_date(got), "2026-12-25")

    def test_season_over(self):
        got = self.read("He suffered a torn ACL and will miss the rest of the season.")
        self.assertEqual(got["kind"], "season")
        self.assertEqual(nt.return_date(got), "2099-01-01")

    def test_until_week(self):
        got = self.read("He won't return until at least Week 17, the coach said.")
        self.assertEqual((got["kind"], got["week"]), ("not_before", 17))

    def test_ruled_out_this_week(self):
        got = self.read("He has been ruled out for Sunday's game against the Seahawks.")
        self.assertEqual((got["kind"], got["week"]), ("not_before", 16))

    def test_could_return(self):
        got = self.read("He could return as soon as Week 16 if he practices fully.")
        self.assertEqual((got["kind"], got["week"], got["sure"]), ("back", 16, "possible"))

    def test_weeks_range_from_report_date(self):
        got = self.read("He is expected to miss two to four weeks with a high-ankle sprain.", reported="2026-12-08", today=date(2026, 12, 9))
        self.assertEqual(got["kind"], "range")
        self.assertEqual(got["weeks"], [16, 18])

    def test_past_weeks_and_ago_ignored(self):
        self.assertIsNone(self.read("He got hurt in Week 6 and came out two weeks ago looking slow."))

    def test_stale_news_ignored(self):
        self.assertIsNone(self.read("He could return in Week 16.", reported="2026-11-20"))

    def test_past_games_dont_block(self):
        self.assertIsNone(self.read("He was inactive for this past Sunday's game and did not miss a play in Week 14."))
        self.assertIsNone(self.read("He has been sidelined for the last two games and begins Week 15 prep with a DNP."))

    def test_preview_text_is_not_a_return(self):
        self.assertIsNone(self.read("He will take a 50-700-4 line on 81 targets into a Week 15 clash. The team heads back home for Week 16."))

    def test_in_game_update_ignored(self):
        self.assertIsNone(self.read("He is questionable to return to Sunday's game."))

    def test_hedged_or_in_game_is_not_a_ruling(self):
        self.assertIsNone(self.read("If that doesn't happen, he will be in danger of sitting out a Week 15 matchup."))
        self.assertIsNone(self.read("If diagnosed, he will be ruled out for the remainder of Sunday's game."))

    def test_return_after_out_words_wins(self):
        got = self.read("He has been sidelined for two games, but his pending return to the field is a good sign ahead of Sunday's game.")
        self.assertEqual((got["kind"], got["week"]), ("back", 15))

    def test_nothing_said(self):
        self.assertIsNone(self.read("He did not practice Wednesday."))


if __name__ == "__main__":
    unittest.main()
