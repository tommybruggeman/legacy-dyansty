import unittest

from services.matchups_view import apply_projected_ranks, build_games, matchup_cards_html

NAMES = {i: f"Team {i}" for i in range(1, 11)}


def _games(scores):
    rows = [{"roster_id": rid, "matchup_id": (rid + 1) // 2, "points": pts} for rid, pts in scores.items()]
    return build_games(rows, NAMES)


def _by_id(games):
    return {t["roster_id"]: t for g in games for t in g["teams"]}


class ProjectedRanksTest(unittest.TestCase):
    def test_no_ranks_before_first_kickoff(self):
        games = _games({i: 0.0 for i in range(1, 11)})
        apply_projected_ranks(games, {i: {"projected": 100.0 + i, "left": 9, "started": 0} for i in range(1, 11)})
        self.assertFalse(any(t["ranked"] for t in _by_id(games).values()))

    def test_ranks_by_projected_final_not_score(self):
        # Team 1 played in the morning: 90 and done. Team 2 has 40 now, projected 130.
        scores = {1: 90.0, 2: 40.0, 3: 10.0, 4: 10.0, 5: 10.0, 6: 10.0, 7: 10.0, 8: 10.0, 9: 10.0, 10: 10.0}
        sides = {1: {"projected": 90.0, "left": 0, "started": 9}, 2: {"projected": 130.0, "left": 5, "started": 4}}
        sides.update({i: {"projected": 100.0 + i, "left": 8, "started": 1} for i in range(3, 11)})
        games = _games(scores)
        apply_projected_ranks(games, sides)
        teams = _by_id(games)
        self.assertEqual(teams[2]["rank"], 1)
        self.assertEqual(teams[1]["rank"], 10)  # 90 projected is the lowest
        self.assertTrue(all(t["ranked"] for t in teams.values()))
        self.assertFalse(teams[1]["locked"])  # others could still finish under 90
        self.assertTrue(teams[2]["top5"])
        self.assertFalse(teams[1]["top5"])

    def test_done_team_locks_when_nobody_can_cross(self):
        # Team 1 is done on 160. Everyone else is far behind with little left, except team 2, which is done on 170.
        scores = {1: 160.0, 2: 170.0}
        scores.update({i: 60.0 for i in range(3, 11)})
        sides = {1: {"projected": 160.0, "left": 0, "started": 9}, 2: {"projected": 170.0, "left": 0, "started": 9}}
        sides.update({i: {"projected": 70.0, "left": 1, "started": 8} for i in range(3, 11)})  # ceiling 60+20+6=86
        games = _games(scores)
        apply_projected_ranks(games, sides)
        teams = _by_id(games)
        self.assertEqual((teams[2]["rank"], teams[1]["rank"]), (1, 2))
        self.assertTrue(teams[1]["locked"] and teams[2]["locked"])
        self.assertFalse(teams[3]["locked"])  # still playing

    def test_done_team_not_locked_when_a_chaser_can_pass(self):
        scores = {1: 120.0, 2: 100.0}
        scores.update({i: 60.0 for i in range(3, 11)})
        sides = {1: {"projected": 120.0, "left": 0, "started": 9}, 2: {"projected": 115.0, "left": 2, "started": 7}}
        sides.update({i: {"projected": 61.0, "left": 0, "started": 9} for i in range(3, 11)})
        games = _games(scores)
        apply_projected_ranks(games, sides)
        teams = _by_id(games)
        self.assertEqual(teams[1]["rank"], 1)
        self.assertFalse(teams[1]["locked"])  # team 2 could get past 120
        html = matchup_cards_html(games)
        self.assertIn("mm-rank-proj", html)

    def test_final_week_all_locked(self):
        games = _games({i: 20.0 + i for i in range(1, 11)})
        apply_projected_ranks(games, {}, is_final=True)
        teams = _by_id(games)
        self.assertTrue(all(t["ranked"] and t["locked"] for t in teams.values()))
        self.assertNotIn("mm-rank-proj", matchup_cards_html(games, is_final=True))


if __name__ == "__main__":
    unittest.main()


class WinChanceFollowsTeamTest(unittest.TestCase):
    def test_win_chance_swaps_with_teams(self):
        games = _games({1: 80.0, 2: 20.0})
        games[0]["win_chance"] = [0.9, 0.1]  # team 1 first
        apply_projected_ranks(games, {1: {"projected": 80.0, "left": 0, "started": 9}, 2: {"projected": 150.0, "left": 6, "started": 3}})
        self.assertEqual(games[0]["teams"][0]["roster_id"], 2)
        self.assertEqual(games[0]["win_chance"], [0.1, 0.9])
