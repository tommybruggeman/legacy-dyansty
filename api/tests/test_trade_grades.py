import unittest

from api.trade_grades import League, grade_letter, grade_trades, trades_from_events


def lineup(season, week, team, starters, bench=()):
    return {"season": season, "week": week, "owner_name": team,
            "details": {"points": sum(pts for _, _, pts in starters), "starters": [{"id": i, "pos": p, "pts": pts} for i, p, pts in starters], "bench": [{"id": i, "pos": p, "pts": 0} for i, p in bench]}}


class TradeGradesTest(unittest.TestCase):
    def setUp(self):
        rows = []
        for w in range(1, 7):
            # Ann gets the star (s1) in week 2 and starts him; Bo gets a bench guy (b1) who never starts
            ann = [("r1", "RB", 5.0)] + ([("s1", "RB", 25.0)] if w > 2 else [])
            bo = [("r2", "RB", 6.0)] + ([("s1", "RB", 24.0)] if w <= 2 else [])
            rows.append(lineup(2025, w, "Ann", ann, bench=[("b1", "WR")] if w <= 2 else []))
            rows.append(lineup(2025, w, "Bo", bo, bench=[("b1", "WR")] if w > 2 else []))
        self.lineups = rows
        self.matchups = [{"season": 2025, "week": w, "owner_name": o, "points": p, "won": won, "is_playoff": False}
                         for w in range(1, 7) for o, p, won in (("Ann", 100 + w, True), ("Bo", 90, False), ("Cy", 120, True), ("Di", 80, False))]

    def test_started_points_above_replacement_decide_it(self):
        lg = League(self.lineups, self.matchups, {("s1", 2025): 10.0})
        trades = [{"key": "t1", "season": 2025, "week": 2, "legs": [
            {"kind": "player", "player_id": "s1", "name": "Star", "to": "Ann", "from": "Bo"},
            {"kind": "player", "player_id": "b1", "name": "Bench", "to": "Bo", "from": "Ann"}]}]
        g = {s["owner"]: s for s in grade_trades(trades, lg, [])[0]["sides"]}
        self.assertGreater(g["Ann"]["par"], 0)
        self.assertEqual(g["Bo"]["par"], 0)  # bench points count for nothing
        self.assertGreater(g["Ann"]["cap"], 0)  # his salary is charged
        self.assertGreater(g["Ann"]["wins"], 0); self.assertLess(g["Bo"]["wins"], 0)
        self.assertEqual(g["Ann"]["wins"], -g["Bo"]["wins"])
        self.assertTrue(g["Ann"]["pieces"][0]["still"])  # still on the roster: a projection keeps the grade moving

    def test_picks_follow_the_drafted_player_and_cap_space_counts(self):
        rows = [lineup(2025, w, "Ann", [("d1", "WR", 18.0)]) for w in range(1, 7)] + [lineup(2025, w, "Bo", [("w2", "WR", 6.0)]) for w in range(1, 7)]
        lg = League(rows, self.matchups, {})
        drafts = [{"season": 2025, "owner_name": "Ann", "player_id": "d1", "player_name": "Star", "details": {"round": 1, "slot": 3, "draft_type": "linear", "original_owner": "Bo"}}]
        trades = [{"key": "t2", "season": 2024, "week": 10, "legs": [
            {"kind": "pick", "pick_season": 2025, "pick_round": 1, "original_owner": "Bo", "name": "2025 round 1 pick", "to": "Ann", "from": "Bo"},
            {"kind": "cap", "amount": "$5 FAAB", "to": "Bo", "from": "Ann"}]}]
        g = {s["owner"]: s for s in grade_trades(trades, lg, drafts)[0]["sides"]}
        self.assertIn("Star", g["Ann"]["pieces"][0]["name"])
        self.assertGreater(g["Ann"]["par"], 0)
        self.assertGreater(g["Bo"]["par"], 0)  # $5 of cap at the league rate

    def test_events_to_trades(self):
        det = {"players": [{"player": "Star", "from": "Bo", "to": "Ann"}], "picks": [{"pick": "2026 R2", "from": "Ann", "to": "Bo", "original_owner": "Ann"}],
               "faab": [{"amount": "$4 FAAB", "from": "Ann", "to": "Bo"}]}
        events = [{"kind": "trade", "occurred_at": "x", "season": 2025, "week": 3, "player_id": "s1", "player_name": "Star", "position": "RB", "owner_name": "Ann", "details": det},
                  {"kind": "trade", "occurred_at": "x", "season": 2025, "week": 3, "player_id": None, "player_name": "2026 R2 pick", "position": "PICK", "owner_name": "Bo", "details": det}]
        t = trades_from_events(events)
        self.assertEqual(len(t), 1)
        self.assertEqual(sorted(l["kind"] for l in t[0]["legs"]), ["cap", "pick", "player"])

    def test_letters(self):
        self.assertEqual(grade_letter(2), "A+"); self.assertEqual(grade_letter(0), "C"); self.assertEqual(grade_letter(-2), "F")


if __name__ == "__main__":
    unittest.main()
