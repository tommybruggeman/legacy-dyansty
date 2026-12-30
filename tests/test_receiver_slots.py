from league_ai import receiver_slots as rs
from league_ai.tools import nfl


def _row(g, team, opp, wk, tg, pts):
    return {"gsis_id": g, "position": "WR", "team": team, "opponent": opp, "week": wk, "targets": tg, "fantasy_points_ppr": pts}


ROWS = [
    # KC: A is WR1 (10 tpg), B WR2 (6), C WR3 (3)
    _row("A", "KC", "BAL", 1, 10, 20), _row("B", "KC", "BAL", 1, 6, 18), _row("C", "KC", "BAL", 1, 3, 4),
    _row("A", "KC", "DEN", 2, 10, 8), _row("B", "KC", "DEN", 2, 6, 3), _row("C", "KC", "DEN", 2, 3, 2),
    # week 3: A sits, so B is that game's WR1 and C the WR2
    _row("B", "KC", "BAL", 3, 6, 12), _row("C", "KC", "BAL", 3, 3, 9),
    _row("X", "BAL", "KC", 1, 8, 10), _row("X", "DEN", "KC", 2, 8, 5),
    {"gsis_id": "R", "position": "RB", "team": "KC", "opponent": "BAL", "week": 1, "targets": 4, "fantasy_points_ppr": 30},
]


def test_slots_follow_volume_and_fill_in_for_missing_wr1():
    s = {(r["gsis_id"], r["week"]): r["slot"] for r in rs.assign_slots(ROWS)}
    assert s[("A", 1)] == "WR1" and s[("B", 1)] == "WR2" and s[("C", 1)] == "WR3"
    assert s[("B", 3)] == "WR1" and s[("C", 3)] == "WR2"
    assert ("R", 1) not in s


def test_defense_vs_slots_ranks_points_allowed():
    dvs = rs.defense_vs_slots(rs.assign_slots(ROWS))
    # BAL faced KC twice: WR2 = B (18) + C (9) over 2 games = 13.5; DEN gave 3 to WR2 in 1 game
    assert dvs[("BAL", "WR2")]["ppr_allowed_pg"] == 13.5
    assert dvs[("DEN", "WR2")]["ppr_allowed_pg"] == 3.0
    assert dvs[("DEN", "WR2")]["rank_toughest_first"] < dvs[("BAL", "WR2")]["rank_toughest_first"]
    table = rs.defense_table(dvs)
    assert table[0]["defense"] == "BAL"  # softest vs WR2 first


def test_receiver_split_groups_by_tier_with_league_points():
    slotted = rs.assign_slots(ROWS)
    dvs = rs.defense_vs_slots(slotted)
    out = rs.receiver_split(slotted, dvs, "B", {1: 20.5, 3: 14.0})
    assert out["usual_slot"] == "WR2" and out["slot_games"] == {"WR2": 2, "WR1": 1}
    wk3 = next(g for g in out["game_log"] if g["week"] == 3)
    assert wk3["slot"] == "WR1" and wk3["league_points"] == 14.0 and "opp_rank_vs_slot" in wk3
    assert sum(t["games"] for t in out["by_opponent_tier"].values()) == 3


def test_tool_by_name_and_defense(monkeypatch):
    class Data:
        def schedule_season(self):
            return 2026

        def wr_slots(self, season):
            slotted = rs.assign_slots(ROWS)
            return slotted, rs.defense_vs_slots(slotted)

        def find_players(self, name, position=None, limit=1):
            return [{"full_name": "Bee", "position": "WR", "team": "KC", "gsis_id": "B", "sleeper_id": "9"}]

        def league_points(self, sid, season):
            return [(1, 20.5)]

        def this_week(self, *a):
            return None

    out = nfl.tool_get_wr_slot_matchups(Data(), name="Bee")
    assert out["player"]["usual_slot"] == "WR2" and "defenses" not in out
    out = nfl.tool_get_wr_slot_matchups(Data(), defense="bal")
    assert [d["defense"] for d in out["defenses"]] == ["BAL"] and "WR2" in out["defenses"][0]
    out = nfl.tool_get_wr_slot_matchups(Data())
    assert len(out["defenses"]) == 3


def test_rb_slots_and_defense_game_log():
    def rb(g, team, opp, wk, car, tg, pts, name):
        return {"gsis_id": g, "player_name": name, "position": "RB", "team": team, "opponent": opp, "week": wk, "carries": car, "targets": tg, "fantasy_points_ppr": pts}
    rows = [rb("H", "NO", "CAR", 1, 18, 4, 22, "Hal"), rb("L", "NO", "CAR", 1, 5, 1, 4, "Lou"),
            rb("H", "NO", "TB", 2, 18, 4, 10, "Hal"), rb("L", "NO", "TB", 2, 5, 1, 2, "Lou"),
            rb("L", "NO", "CAR", 3, 15, 2, 16, "Lou"),       # Hal out: Lou is that game's RB1
            rb("Z", "ATL", "CAR", 4, 20, 3, 8, "Zed")]
    log = rs.defense_game_log(rows, "car", ["RB"], last_n=2)
    rb1 = log["RB"]["RB1"]
    assert [g["player"] for g in rb1["games"]] == ["Hal", "Lou", "Zed"]
    assert rb1["season_ppr_pg"] == 15.3 and rb1["last_2_ppr_pg"] == 12.0
    assert log["RB"]["RB2"]["games"][1]["ppr"] == 0.0 and log["RB"]["RB2"]["games"][1]["player"] is None
    assert "WR" not in log
