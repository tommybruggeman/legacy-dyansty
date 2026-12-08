"""The GM's live week: our own results, standings, live scoreboard, live playoff odds and the context block."""
from __future__ import annotations

import pytest

from api import cache, sleeper
from league_ai import live_week, playoff_odds, runtime

SID = "999"
NAMES = {1: "Tommy", 2: "Hardy", 3: "Dylan", 4: "Nando"}


def row(rid, mid, points, starters=(), players_points=None):
    return {"roster_id": rid, "matchup_id": mid, "points": points, "starters": list(starters), "players_points": players_points or {}}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    cache._cache.clear()
    sleeper._overrides.clear()
    monkeypatch.setattr(live_week, "owners_by_roster", lambda client, league_id: NAMES)
    monkeypatch.setattr(live_week, "sync", lambda client, sid: None)
    yield
    sleeper._overrides.clear()
    cache._cache.clear()


def put_week(week, rows):
    sleeper._overrides[f"{sleeper.BASE}/league/{SID}/matchups/{week}"] = rows


def test_results_count_a_week_the_moment_it_is_final(monkeypatch):
    for week in range(1, 11):
        put_week(week, [])
    put_week(11, [row(1, 1, 100), row(2, 1, 90), row(3, 2, 120), row(4, 2, 80)])
    put_week(12, [row(1, 1, 56.66), row(2, 1, 55.38), row(3, 2, 70), row(4, 2, 99)])
    monkeypatch.setattr(live_week, "week_state", lambda client, season: {"current": 12, "last_final": 11})
    out = live_week.results(None, "L", SID, 2026, 15)
    assert {r["week"] for r in out["rows"]} == {11}  # week 12 is still being played: never a result yet
    cache._cache.clear()
    monkeypatch.setattr(live_week, "week_state", lambda client, season: {"current": 13, "last_final": 12})
    out = live_week.results(None, "L", SID, 2026, 15)
    tommy12 = next(r for r in out["rows"] if r["week"] == 12 and r["owner_name"] == "Tommy")
    assert tommy12["won"] and tommy12["opponent_name"] == "Hardy" and tommy12["points"] == 56.66
    table = live_week.standings_table(out["rows"])
    tommy = next(r for r in table if r["Team"] == "Tommy")
    assert (tommy["Wins"], tommy["Losses"], tommy["Games"]) == (2, 0, 2)
    assert [r["rank"] for r in table] == [1, 2, 3, 4]


def test_standings_table_ranks_by_standing_points_then_points_for():
    rows = [{"owner_name": "A", "points": 100, "opponent_points": 90, "won": True, "standing_points": 3, "top5": True},
            {"owner_name": "B", "points": 120, "opponent_points": 130, "won": False, "standing_points": 1, "top5": True},
            {"owner_name": "C", "points": 130, "opponent_points": 120, "won": True, "standing_points": 3, "top5": True}]
    assert [r["Team"] for r in live_week.standings_table(rows)] == ["C", "A", "B"]


def test_runtime_standings_prefer_our_own_results(monkeypatch):
    monkeypatch.setattr(live_week, "results", lambda *a, **k: {"rows": [
        {"owner_name": "Tommy", "points": 110, "opponent_points": 90, "won": True, "standing_points": 3}], "last_final": 12, "current": 13})
    monkeypatch.setattr(runtime, "playoff_start", lambda *a, **k: 15)
    monkeypatch.setattr(runtime, "season_table", lambda *a: pytest.fail("the nightly copy is only a fallback"))
    table = runtime.standings(None, "L", 2026, SID)
    assert table[0]["Team"] == "Tommy" and table[0]["Wins"] == 1


def test_current_week_moves_on_with_our_game_week(monkeypatch):
    monkeypatch.setattr(live_week, "week_state", lambda client, season: {"current": 13, "last_final": 12})
    monkeypatch.setattr(runtime, "season_games", lambda *a: pytest.fail("our game week wins"))
    assert runtime.current_week(object(), 2026) == 13


def test_live_scores_drive_this_weeks_simulation():
    table = {"A": (20, 1000), "B": (20, 1000)}
    means = {"A": 100.0, "B": 100.0}
    schedule = [[("A", "B")]]
    even = playoff_odds.simulate(table, means, schedule, spots=1, sims=2000)
    assert 0.4 < even["A"] < 0.6
    # A is up big with almost nothing left to play: A takes the week (and the last spot) nearly every time
    live = playoff_odds.simulate(table, means, schedule, spots=1, sims=2000, live={"A": (130.0, 3.0), "B": (95.0, 3.0)})
    assert live["A"] > 0.97


def test_odds_model_uses_live_only_for_the_week_being_played():
    rows = [{"owner_name": o, "week": w, "points": 100, "standing_points": 1, "won": w % 2 == 0}
            for w in range(1, 12) for o in ("A", "B", "C", "D", "E", "F")]
    means = {o: 100.0 for o in "ABCDEF"}
    sched = lambda weeks: [[("A", "B"), ("C", "D"), ("E", "F")] for _ in weeks]  # noqa: E731
    live = {"C": (150.0, 2.0, 0.1), "D": (60.0, 2.0, 0.1)}
    model = playoff_odds.OddsModel(rows, means, 12, 15, sched, live=live)
    assert model.live and model.summary()["live_week"] == 12 and model.summary()["results_through_week"] == 11
    assert model.odds()["C"] > model.base_odds()["C"]
    stale = playoff_odds.OddsModel(rows, means, 13, 15, sched, live=live)  # week 12 not in our results: live is ignored
    assert stale.live == {}


def test_odds_live_needs_kickoff_and_skips_final_weeks():
    side = lambda o, proj: {"owner": o, "score": 50.0, "projected": proj, "sd": 5.0,  # noqa: E731
                            "starters": [{"status": "to play", "points": 0, "projected_final": proj - 50}]}
    board = {"final": False, "started": True, "games": [{"sides": [side("Tommy", 110.0), side("Hardy", 90.0)]}]}
    out = live_week.odds_live(board)
    assert out["Tommy"][0] == 110.0 and 0 < out["Tommy"][2] < 1
    assert live_week.odds_live({**board, "started": False}) == {}
    assert live_week.odds_live({**board, "final": True}) == {}


def test_context_block_shows_final_results_live_matchups_standings_and_nfl(monkeypatch):
    monkeypatch.setattr(live_week, "week_state", lambda client, season: {"current": 13, "last_final": 12})
    final = {"week": 12, "final": True, "started": True, "nfl": [], "games": [
        {"sides": [{"owner": "Tommy", "score": 112.3}, {"owner": "Hardy", "score": 98.1}]},
        {"sides": [{"owner": "Dylan", "score": 90.0}, {"owner": "Nando", "score": 101.0}]}]}
    live = {"week": 13, "final": False, "started": True, "games": [
        {"sides": [{"owner": "Tommy", "score": 56.66, "projected": 108.2, "playing": 1, "to_play": 3, "win_chance": 74},
                   {"owner": "Hardy", "score": 55.38, "projected": 96.0, "playing": 0, "to_play": 1, "win_chance": 26}]}],
        "nfl": [{"home": "KC", "away": "LV", "home_score": 24, "away_score": 17, "state": "post", "detail": "Final"},
                {"home": "DAL", "away": "NYG", "home_score": 7, "away_score": 3, "state": "in", "detail": "Q2 4:11"},
                {"home": "BUF", "away": "MIA", "home_score": 0, "away_score": 0, "state": "pre", "detail": ""}]}
    monkeypatch.setattr(live_week, "scoreboard", lambda client, lid, sid, season, week: final if week == 12 else live)
    standings = [{"rank": 1, "Team": "Tommy", "Wins": 7, "Losses": 6, "Standing Points": 19, "PF": 1400.0}]
    text = live_week.context_block(None, "L", SID, 2026, 13, standings=standings)
    assert "Week 12 is FINAL" in text and "Tommy 112.30 beat Hardy 98.10" in text
    assert "Week 13 is IN PROGRESS (1 of 3 NFL games final, 1 live)" in text
    assert "Tommy 56.66 (proj 108.2, 1 playing, 3 to play, 74% to win)" in text
    assert "Standings through week 12" in text and "1. Tommy 7-6 19 pts" in text
    assert "LV 17 @ KC 24 (final)" in text and "NYG 3 @ DAL 7 (Q2 4:11)" in text and "1 still to kick off" in text


def test_scoreboard_final_week_gives_each_starters_points_and_line(monkeypatch):
    from api import nfl_live, own_league, teams
    monkeypatch.setattr(live_week, "week_state", lambda client, season: {"current": 13, "last_final": 12})
    put_week(12, [row(1, 1, 20.5, ["p1"], {"p1": 20.5}), row(2, 1, 10.0, ["p2"], {"p2": 10.0})])
    monkeypatch.setattr(own_league, "week_lines", lambda *a: {"p1": {"stats": {"rec": 7, "rec_tgt": 9, "rec_yd": 88, "rec_td": 1}}})
    monkeypatch.setattr(teams, "player_info", lambda client, ids: {"p1": {"full_name": "Puka Nacua", "position": "WR", "team": "LAR"},
                                                                  "p2": {"full_name": "Kyren Williams", "position": "RB", "team": "LAR"}})
    monkeypatch.setattr(nfl_live, "week_games", lambda *a: {})
    monkeypatch.setattr(live_week, "nfl_games", lambda *a: [])
    board = live_week.scoreboard(None, "L", SID, 2026, 12)
    a, b = board["games"][0]["sides"]
    assert board["final"] and a["result"] == "won" and b["result"] == "lost"
    assert a["starters"][0]["name"] == "Puka Nacua" and a["starters"][0]["line"] == "7 REC, 88 YDS, TD"


def test_scoreboard_tool_shows_one_owners_starters(monkeypatch):
    monkeypatch.setattr(live_week, "week_state", lambda client, season: {"current": 13, "last_final": 12})
    board = {"week": 13, "final": False, "started": True, "last_final_week": 12, "as_of": "now", "nfl": [], "games": [
        {"sides": [{"owner": "Tommy", "score": 1.0, "starters": [{"name": "X"}]}, {"owner": "Hardy", "score": 2.0, "starters": []}]},
        {"sides": [{"owner": "Dylan", "score": 1.0, "starters": []}, {"owner": "Nando", "score": 2.0, "starters": []}]},
        {"sides": [{"owner": "E", "score": 1.0, "starters": []}, {"owner": "F", "score": 2.0, "starters": []}]}]}
    monkeypatch.setattr(live_week, "scoreboard", lambda *a: board)
    tool = live_week.scoreboard_tool(None, "L", SID, 2026, lambda: 13)
    one = tool.fn(owner="tommy")
    assert one["status"] == "in progress" and one["games"][0]["sides"][0]["starters"] == [{"name": "X"}]
    every = tool.fn()
    assert len(every["games"]) == 3 and "starters" not in every["games"][0]["sides"][0]


def test_league_history_skips_weeks_still_being_played():
    from pipeline.league_history.run import finished_weeks

    class Q:
        def __init__(self, data):
            self.data = data

        def __getattr__(self, name):
            return lambda *a, **k: self

        def execute(self):
            return self

    games = [{"week": 11, "home_score": 20, "away_score": 17}, {"week": 12, "home_score": 24, "away_score": 10},
             {"week": 12, "home_score": None, "away_score": None}, {"week": 13, "home_score": None, "away_score": None}]
    client = type("C", (), {"table": lambda self, name: Q(games)})()
    assert finished_weeks(client, 2026) == {11}
