from api import own_league, sleeper

SCORING = {"rec": 1.0, "rec_yd": 0.1, "pass_td": 4.0}
SLOTS = ["QB", "WR"]


def rosters():
    return [{"roster_id": r, "players": [f"q{r}", f"w{r}", f"x{r}"], "taxi": [f"x{r}"], "reserve": []} for r in (1, 2, 3, 4, 5)]


def lines(week):
    # roster r's WR catches r passes for 10*r yards (week 16: 6-r)
    out = {}
    for r in (1, 2, 3, 4, 5):
        n = r if week < 16 else 6 - r
        out[f"w{r}"] = {"stats": {"rec": n, "rec_yd": 10 * n}, "pos": "WR"}
        out[f"q{r}"] = {"stats": {"pass_td": 1}, "pos": "QB"}
        out[f"x{r}"] = {"stats": {"rec": 50}, "pos": "WR"}  # on taxi: never starts
    return out


def run(current, saved=()):
    return own_league.build(
        season=2026, own_from=15, current_week=current,
        league={"settings": {"playoff_week_start": 15, "playoff_teams": 4, "playoff_round_type": 0}},
        rosters=rosters(), team_of_roster={r: f"t{r}" for r in (1, 2, 3, 4, 5)}, saved=list(saved), scoring=SCORING, slots=SLOTS,
        sleeper_rows=lambda w: [{"roster_id": r, "matchup_id": 9, "starters": [f"q{r}", f"w{r}"]} for r in (1, 2, 3, 4, 5)],
        lines_for=lines, standings_for=lambda own: [1, 2, 3, 4, 5],
    )


def test_round_weeks():
    assert own_league.round_weeks(15, 2, 0) == {1: [15], 2: [16]}
    assert own_league.round_weeks(15, 2, 1) == {1: [15], 2: [16, 17]}
    assert own_league.round_weeks(14, 2, 2) == {1: [14, 15], 2: [16, 17]}


def test_semifinal_week_pairs_seeds_and_scores():
    res = run(15)
    rows = {r["roster_id"]: r for r in res["weeks"][15]}
    assert rows[1]["matchup_id"] == rows[4]["matchup_id"] == 1
    assert rows[2]["matchup_id"] == rows[3]["matchup_id"] == 2
    assert rows[5]["matchup_id"] is None  # missed the playoffs
    assert rows[4]["starters"] == ["q4", "w4"] and rows[4]["points"] == 4 + 4 + 4.0
    semis = [g for g in res["bracket"] if g["r"] == 1]
    assert all(g["w"] is None for g in semis)  # week 15 still in progress


def test_final_uses_semifinal_winners_and_app_lineups():
    # roster 1 benches its WR in week 16 (an empty slot)
    saved = [{"league_team_id": "t1", "week": 16, "slots": [{"slot": "QB", "player_id": "q1"}, {"slot": "WR", "player_id": None}]}]
    res = run(17, saved)
    final = next(g for g in res["bracket"] if g.get("p") == 1)
    third = next(g for g in res["bracket"] if g.get("p") == 3)
    assert (final["t1"], final["t2"]) == (4, 3)  # week 15: 4 beat 1, 3 beat 2
    assert final["w"] == 3  # week 16 flips the order: roster 3 catches 3 passes, roster 4 only 2
    rows16 = {r["roster_id"]: r for r in res["weeks"][16]}
    assert rows16[1]["starters"] == ["q1", "0"] and rows16[1]["points"] == 4.0
    assert {third["t1"], third["t2"]} == {1, 2}


def test_overrides_replace_and_drop():
    sleeper.put("league/L/matchups/15", [{"roster_id": 1}])
    assert sleeper.get("league/L/matchups/15") == [{"roster_id": 1}]
    sleeper.drop("league/L/")
    assert "league/L/matchups/15" not in str(list(sleeper._overrides))


def test_finished_week_keeps_a_dropped_starter():
    saved = [{"league_team_id": "t1", "week": 15, "slots": [{"slot": "QB", "player_id": "q1"}, {"slot": "WR", "player_id": "w1"}]}]
    gone = [dict(r, players=[p for p in r["players"] if p != "w1"]) if r["roster_id"] == 1 else r for r in rosters()]
    res = own_league.build(
        season=2026, own_from=15, current_week=16,
        league={"settings": {"playoff_week_start": 15, "playoff_teams": 4, "playoff_round_type": 0}},
        rosters=gone, team_of_roster={r: f"t{r}" for r in (1, 2, 3, 4, 5)}, saved=saved, scoring=SCORING, slots=SLOTS,
        sleeper_rows=lambda w: [], lines_for=lines, standings_for=lambda own: [1, 2, 3, 4, 5])
    week15 = next(r for r in res["weeks"][15] if r["roster_id"] == 1)
    week16 = next(r for r in res["weeks"][16] if r["roster_id"] == 1)
    assert week15["starters"] == ["q1", "w1"] and week15["points"] == 6.0  # week 15 stands as played
    assert week16["starters"] == ["q1", "0"]  # he's gone this week


class _Q:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, name):  # select / eq / in_ / is_ / range: filtering is checked in Python by the code under test
        return lambda *a, **k: self

    def execute(self):
        from types import SimpleNamespace
        return SimpleNamespace(data=self.rows)


class _ServiceClient:
    def __init__(self, tables):
        self.tables = tables

    def table(self, name):
        return _Q(self.tables.get(name, []))

    def rpc(self, *a, **k):
        raise AssertionError("background jobs must not call the members-only team-state RPC")


def test_app_rosters_with_service_key_reads_tables_not_the_rpc():
    client = _ServiceClient({
        "contract_agreements": [
            {"id": "c1", "league_team_id": "t1", "sleeper_player_id": "p1", "status": "active"},
            {"id": "c2", "league_team_id": "t1", "sleeper_player_id": "p2", "status": "active"},
            {"id": "c3", "league_team_id": "t2", "sleeper_player_id": "p3", "status": "scheduled"},
            {"id": "c4", "league_team_id": "t2", "sleeper_player_id": "p4", "status": "released"},
            {"id": "c5", "league_team_id": "t2", "sleeper_player_id": "p5", "status": "active", "superseded_by_contract_id": "c9"},
            {"id": "c6", "league_team_id": "t2", "sleeper_player_id": "p6", "status": "active"},
        ],
        "contract_seasons": [
            {"contract_id": c, "season": 2026, "obligation_status": "active"} for c in ("c1", "c2", "c3", "c4", "c5")
        ] + [{"contract_id": "c6", "season": 2026, "obligation_status": "terminated"}],
        "league_seasons": [{"id": "s26", "season": 2026}],
        "rookie_taxi_assignments": [
            {"league_team_id": "t1", "player_id": "p2", "league_season_id": "s26", "locked": True, "unlocked_at": None},
            {"league_team_id": "t2", "player_id": "p3", "league_season_id": "s26", "locked": True, "unlocked_at": "2026-12-01"},
        ],
        "cap_adjustments": [{"sleeper_player_id": "p3", "adjustment_type": "ir_adjustment", "season": 2026}],
    })
    rows = {r["roster_id"]: r for r in own_league.app_rosters(client, "L", 2026, {"t1": 1, "t2": 2}, service=True)}
    assert rows[1] == {"roster_id": 1, "players": ["p1", "p2"], "taxi": ["p2"], "reserve": []}
    assert rows[2] == {"roster_id": 2, "players": ["p3"], "taxi": [], "reserve": ["p3"]}
