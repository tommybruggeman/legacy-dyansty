from types import SimpleNamespace

from api import box_score, home, league, nfl_live, projections, teams


class _T:
    def __getattr__(self, name):
        return lambda *a, **k: self

    def execute(self):
        return SimpleNamespace(data=[])


class _C:
    def table(self, name):
        return _T()


def test_game_adds_projections_and_projected_totals(monkeypatch):
    rows = [{"matchup_id": 3, "roster_id": 1, "starters": ["10", "20"], "starters_points": [20.0, 0.0], "points": 20.0,
             "players": ["10", "20", "40", "50"], "players_points": {"40": 3.0}},
            {"matchup_id": 3, "roster_id": 2, "starters": ["30", "0"], "starters_points": [12.5, 0.0], "points": 12.5}]
    monkeypatch.setattr(teams.sleeper, "get", lambda path, ttl=60: rows)
    monkeypatch.setattr(league, "last_scored_week", lambda sid: 7)
    monkeypatch.setattr(teams, "player_info", lambda client, ids: {"10": {"full_name": "A", "position": "QB", "team": "BUF"},
                                                                    "20": {"full_name": "B", "position": "RB", "team": "KC"},
                                                                    "30": {"full_name": "C", "position": "WR", "team": "MIA"},
                                                                    "40": {"full_name": "D", "position": "TE", "team": "KC"},
                                                                    "50": {"full_name": "E", "position": "RB", "team": "KC"}})
    monkeypatch.setattr(projections, "week_projections", lambda *a, **k: {"10": 22.0, "20": 14.0, "30": 15.0, "40": 9.0, "50": 6.0})
    monkeypatch.setattr(projections, "week_ranks", lambda *a, **k: {"10": {"label": "QB2"}})
    monkeypatch.setattr(projections, "week_lines", lambda *a, **k: {})
    monkeypatch.setattr(projections, "league_scoring", lambda sid: {})
    monkeypatch.setattr(nfl_live, "week_games", lambda season, week, final: {})
    monkeypatch.setattr(home, "player_status", lambda team, starts, now: "playing" if team == "BUF" else "upcoming")
    ctx = {"season": 2026, "sleeper_id": "S", "names": {1: "Tommy", 2: "Grady"}, "slots": ["QB", "RB", "BN"], "sleeper_roster_id": 1}
    g = box_score.game(_C(), ctx, 8, 3, [{"roster_id": 1, "team_id": "t1"}])
    me, them = g["teams"]
    assert me["team_id"] == "t1" and g["my_roster_id"] == 1 and g["is_final"] is False
    assert me["players"][0]["proj"] == 22.0 and me["players"][0]["rank"] == "QB2"
    assert me["projected"] == 36.0          # no live clock: max(20 real, 22 proj) while playing + 14 projected
    assert them["projected"] == 15.0
    assert [(p["name"], p["pos"], p["points"], p["live_proj"]) for p in me["bench"]] == [("D", "TE", 3.0, 9.0), ("E", "RB", 0.0, 6.0)]  # highest pregame projection first
    assert box_score.game(_C(), ctx, 8, 99) is None


def test_game_adds_live_game_state_and_stat_lines(monkeypatch):
    rows = [{"matchup_id": 3, "roster_id": 1, "starters": ["10"], "starters_points": [19.9], "points": 19.9},
            {"matchup_id": 3, "roster_id": 2, "starters": ["30"], "starters_points": [4.0], "points": 4.0}]
    monkeypatch.setattr(teams.sleeper, "get", lambda path, ttl=60: rows)
    monkeypatch.setattr(league, "last_scored_week", lambda sid: 7)
    monkeypatch.setattr(teams, "player_info", lambda client, ids: {"10": {"full_name": "A", "position": "QB", "team": "BUF"},
                                                                    "30": {"full_name": "C", "position": "WR", "team": "MIA"}})
    monkeypatch.setattr(projections, "week_projections", lambda *a, **k: {"10": 28.0, "30": 15.0})
    monkeypatch.setattr(projections, "week_ranks", lambda *a, **k: {})
    monkeypatch.setattr(projections, "week_lines", lambda *a, **k: {
        "10": {"stats": {"pass_cmp": 18, "pass_att": 26, "pass_yd": 221, "pass_td": 2, "rush_yd": 31}},
        "30": {"stats": {"rec": 2, "rec_tgt": 3, "rec_yd": 19, "fum_lost": 1}}})
    monkeypatch.setattr(projections, "league_scoring", lambda sid: {})
    monkeypatch.setattr(home, "player_status", lambda team, starts, now: "waiting")  # kickoff guess is wrong: ESPN says live
    live = nfl_live.parse_scoreboard(_board())
    monkeypatch.setattr(nfl_live, "week_games", lambda season, week, final: live)
    ctx = {"season": 2026, "sleeper_id": "S", "names": {1: "Tommy", 2: "Nick"}, "slots": ["QB"], "sleeper_roster_id": 1}
    g = box_score.game(_C(), ctx, 8, 3)
    qb = g["teams"][0]["players"][0]
    wr = g["teams"][1]["players"][0]
    assert qb["status"] == "playing" and qb["game"]["score"] == 24 and qb["game"]["possession"] is True and qb["game"]["red_zone"] is True
    assert [x["text"] for x in qb["line"]] == ["18/26", "221 YD", "2 TD", "0 INT", "31 RUSH"]
    assert wr["game"]["possession"] is False and wr["game"]["down"] == ""
    assert [x["text"] for x in wr["line"]] == ["2/3 REC", "19 YD", "1 FUM"] and wr["line"][-1]["tone"] == "bad"
    assert sum(g["win_chance"]) == 100 and g["win_chance"][0] > 50


def _board():
    return {"events": [{"status": {"period": 3, "displayClock": "8:42", "type": {"state": "in", "shortDetail": "8:42 - 3rd"}},
                        "competitions": [{"competitors": [
                            {"homeAway": "home", "score": "24", "team": {"id": "2", "abbreviation": "BUF"}},
                            {"homeAway": "away", "score": "13", "team": {"id": "15", "abbreviation": "MIA"}}],
                            "situation": {"possession": "2", "isRedZone": True, "shortDownDistanceText": "1st & 10", "possessionText": "MIA 18", "yardLine": 82}}]},
                       {"status": {"period": 0, "displayClock": "0:00", "type": {"state": "pre"}},
                        "competitions": [{"competitors": [
                            {"homeAway": "home", "score": "0", "team": {"id": "6", "abbreviation": "DAL"}},
                            {"homeAway": "away", "score": "0", "team": {"id": "28", "abbreviation": "WSH"}}]}]}]}


def test_scoreboard_maps_espn_codes_and_stat_lines_by_position():
    games = nfl_live.parse_scoreboard(_board())
    assert games["WAS"]["opp"] == "DAL" and games["WAS"]["home"] is False and games["WAS"]["state"] == "pre"
    assert games["MIA"]["opp_score"] == 24 and games["MIA"]["possession"] is False
    rb = nfl_live.stat_line({"rush_att": 17, "rush_yd": 88, "rush_td": 1, "rec": 3, "rec_yd": 19, "fum_lost": 1}, "RB")
    assert [x["text"] for x in rb] == ["17 CAR", "88 YD", "1 TD", "3 REC 19 YD", "1 FUM"]
    assert nfl_live.stat_line({}, "WR") == [] and nfl_live.stat_line({"rec": 1}, "K") == []
    assert nfl_live.win_chance([{"score": 130}, {"score": 120}], True) == [100, 0]


def test_live_projection_follows_the_game_clock():
    q3 = {"state": "in", "quarter": 3, "clock": "7:30"}  # 22.5 of 60 minutes left
    assert nfl_live.time_left(q3) == 0.375
    assert nfl_live.live_projection(20.0, 28.0, "playing", q3) == 30.5      # 20 so far + 28 x 0.375
    assert nfl_live.live_projection(2.0, 16.0, "playing", q3) == 8.0       # quiet game drops below projection
    assert nfl_live.live_projection(9.0, 16.0, "final", None) == 9.0
    assert nfl_live.live_projection(0.0, 16.0, "waiting", None) == 16.0
    assert nfl_live.live_projection(5.0, 16.0, "playing", None) == 16.0    # no clock: never below projection
    assert nfl_live.time_left({"state": "in", "quarter": 5, "clock": "8:00"}) == 0.0


def test_live_projection_reacts_to_pace_usage_and_score():
    q2 = {"state": "in", "quarter": 2, "clock": "0:00", "score": 7, "opp_score": 7}   # half time
    slow = nfl_live.live_projection(2.0, 16.0, "playing", q2, "WR", {"rec_tgt": 1}, 8.0)
    hot = nfl_live.live_projection(14.0, 16.0, "playing", q2, "WR", {"rec_tgt": 8}, 8.0)
    plain_hot = nfl_live.live_projection(14.0, 16.0, "playing", q2)
    assert slow < 2.0 + 16.0 * 0.5 < hot
    assert hot > plain_hot                  # a hot first half lifts what's left, not just the points so far
    behind = nfl_live.live_projection(8.0, 20.0, "playing", {**q2, "score": 0, "opp_score": 21}, "QB", {"pass_att": 18}, 36.0)
    ahead = nfl_live.live_projection(8.0, 20.0, "playing", {**q2, "score": 21, "opp_score": 0}, "QB", {"pass_att": 18}, 36.0)
    assert behind > ahead                   # trailing QBs throw more
    assert nfl_live.live_projection(5.0, 16.0, "playing", q2, "K", {}, 0) == 13.0   # no fit: points + proj x left


def test_taxi_and_ir_players_are_listed_apart_from_the_bench(monkeypatch):
    rows = [{"matchup_id": 3, "roster_id": 1, "starters": ["10"], "starters_points": [20.0], "points": 20.0,
             "players": ["10", "40", "60", "70"], "players_points": {"40": 3.0, "60": 7.5}},
            {"matchup_id": 3, "roster_id": 2, "starters": ["30"], "starters_points": [12.5], "points": 12.5, "players": ["30"]}]
    rosters = [{"roster_id": 1, "taxi": ["60"], "reserve": ["70"]}, {"roster_id": 2}]
    monkeypatch.setattr(teams.sleeper, "get", lambda path, ttl=60: rosters if path.endswith("/rosters") else rows)
    monkeypatch.setattr(league, "last_scored_week", lambda sid: 7)
    monkeypatch.setattr(teams, "player_info", lambda client, ids: {i: {"full_name": n, "position": "WR", "team": "KC"} for i, n in
                                                                    [("10", "A"), ("30", "C"), ("40", "D"), ("60", "Taxi"), ("70", "Hurt")]})
    monkeypatch.setattr(projections, "week_projections", lambda *a, **k: {"10": 22.0, "40": 9.0, "60": 6.0, "70": 0.0})
    monkeypatch.setattr(projections, "week_ranks", lambda *a, **k: {})
    monkeypatch.setattr(projections, "week_lines", lambda *a, **k: {})
    monkeypatch.setattr(projections, "league_scoring", lambda sid: {})
    monkeypatch.setattr(nfl_live, "week_games", lambda season, week, final: {})
    monkeypatch.setattr(home, "player_status", lambda team, starts, now: "upcoming")
    ctx = {"season": 2026, "sleeper_id": "S", "names": {1: "Tommy", 2: "Grady"}, "slots": ["QB", "BN"], "sleeper_roster_id": 1}
    me, them = box_score.game(_C(), ctx, 8, 3)["teams"]
    assert [p["name"] for p in me["bench"]] == ["D"]
    assert [(p["name"], p["slot"], p["designation"], p["points"]) for p in me["reserve"]] == [("Taxi", "TX", "taxi", 7.5), ("Hurt", "IR", "ir", 0.0)]
    assert me["projected"] == 22.0 and them["reserve"] == []


def test_taxi_and_ir_come_from_our_database_not_sleeper(monkeypatch):
    rows = [{"matchup_id": 3, "roster_id": 1, "starters": ["10"], "starters_points": [20.0], "points": 20.0,
             "players": ["10", "40", "60", "70"], "players_points": {"40": 3.0, "60": 7.5}},
            {"matchup_id": 3, "roster_id": 2, "starters": ["30"], "starters_points": [12.5], "points": 12.5, "players": ["30"]}]
    sleeper_rosters = [{"roster_id": 1, "taxi": ["70"], "reserve": []}, {"roster_id": 2}]  # stale: our DB disagrees
    monkeypatch.setattr(teams.sleeper, "get", lambda path, ttl=60: sleeper_rosters if path.endswith("/rosters") else rows)
    state = {"roster": [{"league_team_id": "t1", "sleeper_player_id": "40", "roster_designation": "taxi"},
                        {"league_team_id": "t1", "sleeper_player_id": "60", "roster_designation": None},
                        {"league_team_id": "t1", "sleeper_player_id": "70", "roster_designation": "ir"},
                        {"league_team_id": "t2", "sleeper_player_id": "80", "roster_designation": "ir"}]}
    monkeypatch.setattr(teams, "load_team_state", lambda client, league_id, season: state)
    monkeypatch.setattr(league, "last_scored_week", lambda sid: 7)
    monkeypatch.setattr(teams, "player_info", lambda client, ids: {i: {"full_name": f"P{i}", "position": "WR", "team": "KC"} for i in ids})
    monkeypatch.setattr(projections, "week_projections", lambda *a, **k: {})
    monkeypatch.setattr(projections, "week_ranks", lambda *a, **k: {})
    monkeypatch.setattr(projections, "week_lines", lambda *a, **k: {})
    monkeypatch.setattr(projections, "league_scoring", lambda sid: {})
    monkeypatch.setattr(nfl_live, "week_games", lambda season, week, final: {})
    monkeypatch.setattr(home, "player_status", lambda team, starts, now: "upcoming")
    ctx = {"season": 2026, "league_id": "L-db", "sleeper_id": "S", "names": {1: "Tommy", 2: "Grady"}, "slots": ["QB", "BN"], "sleeper_roster_id": 1}
    me, them = box_score.game(_C(), ctx, 8, 3, [{"roster_id": 1, "team_id": "t1"}, {"roster_id": 2, "team_id": "t2"}])["teams"]
    assert [p["player_id"] for p in me["bench"]] == ["60"]
    assert [(p["player_id"], p["designation"]) for p in me["reserve"]] == [("40", "taxi"), ("70", "ir")]
    assert [(p["player_id"], p["designation"], p["name"]) for p in them["reserve"]] == [("80", "ir", "P80")]


def test_red_zone_clears_once_the_drive_scores():
    def board(last):
        b = _board()
        b["events"][0]["competitions"][0]["situation"]["lastPlay"] = last
        return nfl_live.parse_scoreboard(b)["BUF"]
    assert board({"type": {"text": "Rush"}, "scoreValue": 0})["red_zone"] is True               # still driving
    assert board({"type": {"text": "Rushing Touchdown"}, "scoreValue": 6})["red_zone"] is False  # TD in
    assert board({"type": {"text": "Extra Point Good"}, "scoreValue": 1})["red_zone"] is False   # PAT done
    assert board({"type": {"text": "Field Goal Good"}, "scoreValue": 3})["red_zone"] is False
    assert board({"type": {"text": "Pass Interception Return"}})["red_zone"] is False
    assert board({"type": {"text": "Two-point Conversion"}})["red_zone"] is False                # failed try, 0 pts
    assert board({"type": {"text": "Rushing Touchdown"}})["possession"] is True                  # ball stays theirs until the kickoff


def test_injury_tags_stay_on_through_live_games_and_drop_on_old_weeks(monkeypatch):
    rows = [{"matchup_id": 3, "roster_id": 1, "starters": ["10"], "starters_points": [4.0], "points": 4.0, "players": ["10", "40"]},
            {"matchup_id": 3, "roster_id": 2, "starters": ["30"], "starters_points": [0.0], "points": 0.0, "players": ["30"]}]
    rosters = [{"roster_id": 1}, {"roster_id": 2}]
    monkeypatch.setattr(teams.sleeper, "get", lambda path, ttl=60: rosters if path.endswith("/rosters") else rows)
    monkeypatch.setattr(teams, "player_info", lambda client, ids: {
        "10": {"full_name": "A", "position": "WR", "team": "KC", "injury_status": "Questionable"},
        "30": {"full_name": "C", "position": "WR", "team": "KC"},
        "40": {"full_name": "T. McLaurin", "position": "WR", "team": "WAS", "injury_status": "IR"}})
    monkeypatch.setattr(projections, "week_projections", lambda *a, **k: {"10": 10.0, "30": 8.0, "40": 0.0})
    monkeypatch.setattr(projections, "week_ranks", lambda *a, **k: {})
    monkeypatch.setattr(projections, "week_lines", lambda *a, **k: {})
    monkeypatch.setattr(projections, "league_scoring", lambda sid: {})
    monkeypatch.setattr(nfl_live, "week_games", lambda season, week, final: {})
    monkeypatch.setattr(home, "player_status", lambda team, starts, now: "playing")
    ctx = {"season": 2026, "sleeper_id": "S", "names": {1: "Tommy", 2: "Grady"}, "slots": ["WR", "BN"], "sleeper_roster_id": 1}
    monkeypatch.setattr(league, "last_scored_week", lambda sid: 12)
    me, them = box_score.game(_C(), ctx, 13, 3)["teams"]  # week 13 in progress
    assert me["players"][0]["injury"] == "Questionable" and me["bench"][0]["injury"] == "IR"
    assert them["players"][0]["injury"] is None
    monkeypatch.setattr(league, "last_scored_week", lambda sid: 13)
    me, _ = box_score.game(_C(), ctx, 13, 3)["teams"]  # finished week: no stale tags
    assert me["bench"][0]["injury"] is None
