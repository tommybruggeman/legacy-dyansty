import unittest

from api.league_history import build


def game(season, week, a, b, pa, pb, playoff=False, t5=False):
    return [dict(season=season, week=week, owner_name=a, opponent_name=b, points=pa, opponent_points=pb, won=pa > pb,
                 top_scorer_bonus=t5, standing_points=(2 if pa > pb else 0) + t5, is_playoff=playoff),
            dict(season=season, week=week, owner_name=b, opponent_name=a, points=pb, opponent_points=pa, won=pb > pa,
                 top_scorer_bonus=False, standing_points=2 if pb > pa else 0, is_playoff=playoff)]


TEAMS = [{"owner_name": "Ann", "sleeper_roster_id": 1, "team_name": "A"}, {"owner_name": "Bo", "sleeper_roster_id": 2, "team_name": "B"}]


class LeagueHistoryTest(unittest.TestCase):
    def test_full_view(self):
        rows = game(2024, 1, "Ann", "Roster 2", 120, 100, t5=True) + game(2024, 2, "Ann", "Bo", 90, 95) + game(2024, 15, "Ann", "Bo", 130, 110, playoff=True)
        rows += game(2025, 1, "Ann", "Bo", 80, 150)
        results = [dict(season=2024, owner_name="Ann", playoff_place=1, title_roster=[{"player_id": "9", "name": "Gibbs", "position": "RB", "started": True}]),
                   dict(season=2024, owner_name="Bo", playoff_place=2)]
        events = [{"kind": "trade", "occurred_at": "2024-10-01T00:00", "season": 2024, "week": 5,
                   "details": {"players": [{"to": "Roster 1", "player": "X", "position": "WR"}], "picks": [{"to": "Bo", "pick": "2025 R1"}], "faab": []}},
                  {"kind": "draft_pick", "season": 2025, "owner_name": "Bo", "player_name": "Y", "position": "QB", "details": {"round": 1, "slot": 2, "overall": 2, "draft_type": "linear"}}]
        h = build(league="L", matchups=rows, results=results, events=events, teams=TEAMS, me="Ann")
        self.assertEqual(h["seasons"], [2025, 2024])
        self.assertTrue(h["champions"][0]["in_progress"])
        champ = h["champions"][1]
        self.assertEqual((champ["champion"], champ["runner_up"], champ["score"], champ["seed"]), ("Ann", "Bo", 130, 1))
        self.assertEqual(h["h2h"]["Ann"]["Bo"]["w"], 2)  # 'Roster 2' folded into Bo, playoff game counted
        self.assertEqual(h["h2h"]["Ann"]["Bo"]["l"], 2)
        ann = next(o for o in h["alltime"] if o["name"] == "Ann")
        self.assertEqual((ann["titles"], ann["sp"], ann["playoff_w"]), (1, 3, 1))
        self.assertEqual(h["rings"][0]["name"], "Gibbs")
        self.assertEqual(h["trades"][0]["sides"][0]["owner"], "Ann")
        self.assertEqual(h["drafts"]["2025"][0]["pick"], "1.02")
        labels = [r["label"] for r in h["records"]]
        self.assertIn("Highest score", labels)
        self.assertEqual(next(r for r in h["records"] if r["label"] == "Highest score")["value"], "150.0")

    def test_empty(self):
        self.assertEqual(build(league="L", matchups=[], results=[], events=[], teams=[], me=None)["seasons"], [])


if __name__ == "__main__":
    unittest.main()


def test_trade_summary_names_the_deciding_piece():
    from api.league_history import trade_summary
    g = lambda wins, pieces: {"wins": wins, "settling": False, "pieces": pieces}
    t = {"sides": [
        {"owner": "Chase X", "grade": g(-1.2, [{"name": "Michael Pittman Jr.", "par": 25, "cap": 6}])},
        {"owner": "Nick Y", "grade": g(1.2, [{"name": "James Cook III", "par": 170, "cap": 18}])},
    ]}
    s = trade_summary(t)
    assert s == ("Nick won this one big, thanks to James Cook III, who has been a weekly difference-maker. "
                 "Michael Pittman Jr. has chipped in for Chase, but not enough to close the gap.")
    t["sides"][0]["grade"]["wins"] = t["sides"][1]["grade"]["wins"] = 0.0
    assert trade_summary(t).startswith("Pretty even.")
    assert trade_summary({"sides": [{"owner": "A", "gets": []}]}) is None


def test_faab_record_names_everyone_tied_and_skips_the_auction():
    from api.league_history import _more_records
    ev = lambda owner, player, bid, season, week, when: {"kind": "waiver", "owner_name": owner, "player_name": player, "faab_bid": bid,
                                                          "season": season, "week": week, "occurred_at": when}
    events = [ev("Nick S", "Drake Maye", 20, 2026, 1, "2026-09-09T07:00:00Z"),  # before the opener: FA auction
              ev("Mekel S", "Isaiah Likely", 4, 2024, 1, "2024-09-11T07:00:00Z"),
              ev("Connor C", "Tre Tucker", 4, 2025, 3, "2025-09-25T07:00:00Z")]
    rec = next(r for r in _more_records([], {}, [], [], events, [], lambda x: x) if r["label"] == "Highest FAAB bid")
    assert rec["name"] == "Mekel & Connor" and rec["value"] == "$4"
    assert "Drake Maye" not in rec["detail"]
