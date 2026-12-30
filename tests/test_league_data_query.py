from types import SimpleNamespace

from league_ai import contract_outlook
from league_ai.data_query import LeagueData, depth_ranks, query_tool, seasons_for


class FakeTable:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}
        self.lo, self.hi = 0, None

    def select(self, *a, **k):
        return self

    def eq(self, col, val):
        self.filters[col] = val
        return self

    def in_(self, *a):
        return self

    def order(self, *a, **k):
        return self

    def range(self, a, b):
        self.lo, self.hi = a, b
        return self

    def execute(self):
        rows = [r for r in self.rows if all(r.get(k) == v for k, v in self.filters.items())]
        return SimpleNamespace(data=rows[self.lo:(self.hi + 1 if self.hi is not None else None)])


class FakeClient:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return FakeTable(self.tables.get(name, []))


def stat(gsis, week, team, opp, pos, targets, ppr, season=2026, sid=None):
    return {"gsis_id": gsis, "season": season, "week": week, "season_type": "REG", "sleeper_id": sid or gsis, "player_name": gsis.upper(),
            "position": pos, "team": team, "opponent": opp, "targets": targets, "receptions": targets // 2, "fantasy_points_ppr": ppr}


STATE = {
    "roster": [
        {"league_team_id": "m", "owner_name": "Mekel", "team_name": "Mekel", "player_name": "Vet", "sleeper_player_id": "1", "pos": "WR",
         "cap_hit": 30, "contract_years_left": 1},
        {"league_team_id": "m", "owner_name": "Mekel", "team_name": "Mekel", "player_name": "Core", "sleeper_player_id": "2", "pos": "RB",
         "cap_hit": 40, "contract_years_left": 3},
        {"league_team_id": "m", "owner_name": "Mekel", "team_name": "Mekel", "player_name": "Kid", "sleeper_player_id": "3", "pos": "WR",
         "cap_hit": 5, "contract_years_left": 1, "roster_designation": "taxi"},
        {"league_team_id": "m", "owner_name": "Mekel", "team_name": "Mekel", "player_name": "Option", "sleeper_player_id": "4", "pos": "TE",
         "cap_hit": 8, "contract_years_left": 1},
    ],
    "dead_cap": [], "cap_adjustments": [{"league_team_id": "m", "season": 2027, "amount": 6, "adjustment_type": "dropped_player_charge", "sleeper_player_id": "9"}],
    "draft_picks": [{"current_owner_league_team_id": "m", "original_league_team_id": "m", "draft_year": 2027, "round_number": 1}],
}
DEALS = {"3": {"rookie_deal": True, "expected_end": 2027, "option_salary": 25, "option_consumed": False},
         "4": {"rookie_deal": True, "expected_end": 2026, "option_salary": 15, "option_consumed": False}}


def test_annotate_applies_taxi_extension_and_options():
    st = contract_outlook.annotate(STATE, DEALS, 2026)
    by = {r["player_name"]: r for r in st["roster"]}
    assert by["Vet"]["signed_thru"] == 2026 and "free agent" in by["Vet"]["next_season"]
    assert by["Core"]["signed_thru"] == 2028
    assert by["Kid"]["signed_thru"] == 2027 and by["Kid"]["next_season"] == "under contract"
    assert by["Option"]["signed_thru"] == 2026 and by["Option"]["option_salary"] == 15 and "rookie option" in by["Option"]["next_season"]


def test_team_seasons_next_year():
    st = contract_outlook.annotate(STATE, DEALS, 2026)
    rows = {r["season"]: r for r in contract_outlook.team_seasons(st, 2026, 225)}
    nxt = rows[2027]
    assert nxt["players_signed"] == 2 and nxt["committed_salary"] == 45 and nxt["dead_and_traded_cap"] == 6
    assert nxt["cap_room"] == 225 - 45 - 6 and "Option ($15)" in nxt["options_due"]
    assert "Kid ($25)" in rows[2028]["options_due"]
    assert "2 players signed" in contract_outlook.pack_lines(st, 2026, 225)["m"]


def test_depth_rank_orders_receivers_by_season_volume():
    rows = [stat("a", 1, "MIA", "CAR", "WR", 16, 20), stat("b", 1, "MIA", "CAR", "WR", 6, 8), stat("c", 1, "MIA", "CAR", "WR", 2, 3),
            stat("a", 2, "MIA", "BUF", "WR", 1, 2), stat("b", 2, "MIA", "BUF", "WR", 9, 15)]
    for r in rows:
        r["player"] = r.pop("player_name")
    depth_ranks(rows)
    wk2 = {r["gsis_id"]: r["slot"] for r in rows if r["week"] == 2}
    assert wk2 == {"a": "WR1", "b": "WR2"}  # season role, not one quiet game
    assert [r["depth_rank"] for r in rows if r["week"] == 1] == [1, 2, 3]


def make_data(**kw):
    client = FakeClient({"nfl_player_stats": [stat("a", 1, "MIA", "CAR", "WR", 10, 20), stat("b", 1, "MIA", "CAR", "WR", 6, 8),
                                              stat("c", 1, "MIA", "CAR", "WR", 4, 5), stat("d", 1, "MIA", "CAR", "WR", 2, 4),
                                              stat("e", 1, "NYJ", "CAR", "WR", 5, 11)],
                         "nfl_games": [{"game_id": "g1", "season": 2026, "week": 1, "home_team": "CAR", "away_team": "MIA"}]})
    st = contract_outlook.annotate(STATE, DEALS, 2026)
    return LeagueData(client, league_id="L", season=2026, state=lambda: st, cache=lambda k, t, load: load(), **kw)


def test_query_wr2_to_wr4_vs_defense():
    out = make_data().query("SELECT COUNT(*) AS n, ROUND(AVG(fantasy_points_ppr), 2) AS ppg FROM player_games "
                            "WHERE opponent = 'CAR' AND position = 'WR' AND depth_rank BETWEEN 2 AND 4")
    assert out["columns"] == ["n", "ppg"] and out["rows"] == [[3, round((8 + 5 + 4) / 3, 2)]]


def test_query_future_roster_and_picks():
    data = make_data()
    out = data.query("SELECT player FROM contracts WHERE owner = 'Mekel' AND signed_thru >= 2027 ORDER BY player")
    assert out["rows"] == [["Core"], ["Kid"]]
    out = data.query("SELECT cap_room FROM team_seasons WHERE owner = 'Mekel' AND season = 2027")
    assert out["rows"] == [[174.0]]
    assert data.query("SELECT draft_year, round FROM picks")["rows"] == [[2027, 1]]


def test_query_is_read_only_and_bounded():
    data = make_data()
    assert "error" in data.query("DELETE FROM contracts")
    assert "error" in data.query("SELECT 1 FROM contracts; DROP TABLE contracts")
    assert "error" in data.query("SELECT * FROM league_ai_conversations")
    assert "error" in data.query("WITH x AS (SELECT 1) SELECT * FROM x")   # must read a real table
    out = data.query("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) SELECT COUNT(*) FROM n, contracts")
    assert "error" in out and "too long" in out["error"]
    out = data.query("WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 200) SELECT i FROM n, picks")
    assert len(out["rows"]) == 50 and "truncated" in out


def test_seasons_named_in_sql_are_loaded():
    assert seasons_for("SELECT * FROM player_games WHERE season = 2023", 2026) == [2023, 2025, 2026]
    assert seasons_for("x", 2026, [2019, 2020, 2021]) == [2020, 2021, 2025, 2026]


def test_tool_spec_shape():
    spec = query_tool(make_data())
    assert spec.name == "query_league_data" and "player_games" in spec.description
    assert spec.fn(sql="SELECT COUNT(*) FROM player_games")["rows"] == [[5]]
