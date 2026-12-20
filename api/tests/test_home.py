from datetime import date, datetime, timezone

from api import home


def test_phase_follows_the_calendar():
    sunday, tuesday = date(2026, 10, 25), date(2026, 10, 27)
    assert home.phase(sunday, "in_season", 8, 15) == "game_day"
    assert home.phase(tuesday, "in_season", 8, 15) == "recap"
    assert home.phase(tuesday, "in_season", 15, 15) == "playoffs"
    assert home.phase(date(2027, 2, 10), "complete", 18, 15) == "decisions"
    assert home.phase(date(2027, 6, 30), "complete", 1, 15) == "decisions"
    assert home.phase(date(2027, 7, 1), "pre_draft", 1, 15) == "draft_prep"
    assert home.phase(date(2027, 9, 1), "pre_draft", 1, 15) == "draft_prep"


def test_my_game_and_bye():
    games = [{"matchup_id": 1, "teams": [{"roster_id": 2, "score": 90}, {"roster_id": 5, "score": 96.4}]}]
    game = home.my_game(games, 5)
    assert game["me"]["score"] == 96.4 and game["them"]["roster_id"] == 2
    assert home.my_game(games, 9) is None


def test_standings_table_always_includes_me():
    rows = [{"rank": i, "roster_id": i, "name": f"T{i}", "wins": 9 - i, "losses": i, "standing_points": 20 - i, "is_me": i == 9} for i in range(1, 11)]
    table = home.standings_table(rows, {9: "team-9"}, {9: "pic"}, 4, show=5)
    assert [r["rank"] for r in table] == [1, 2, 3, 4, 9]
    assert table[3]["in"] and not table[4]["in"]
    assert table[4]["is_me"] and table[4]["team_id"] == "team-9" and table[4]["avatar"] == "pic"


def test_bracket_keeps_title_path_with_scores():
    matches = [
        {"r": 1, "m": 1, "t1": 1, "t2": 4, "w": 1, "l": 4},
        {"r": 1, "m": 2, "t1": 2, "t2": 3, "w": None},
        {"r": 2, "m": 3, "t1": 1, "t2": None, "t1_from": {"w": 1}, "t2_from": {"w": 2}, "p": 1},
        {"r": 2, "m": 4, "t1": 4, "t2": None, "p": 3},
    ]
    rounds = home.bracket(matches, {1: "Kevin", 2: "Nick", 3: "Tommy", 4: "Mekel"}, {(1, 1): 102.4, (1, 4): 94.0}, 15)
    assert [(r["label"], r["week"], len(r["games"])) for r in rounds] == [("Semifinal", 15, 2), ("Final", 16, 1)]
    assert rounds[0]["games"][0]["a"] == {"roster_id": 1, "name": "Kevin", "score": 102.4}
    assert rounds[1]["games"][0]["b"] is None


ROSTER = [
    {"league_team_id": "t1", "sleeper_player_id": "1", "player_name": "Rome Odunze", "pos": "WR", "cap_hit": 4, "contract_years_left": 1, "is_rookie": True},
    {"league_team_id": "t1", "sleeper_player_id": "2", "player_name": "Ray Davis", "pos": "RB", "cap_hit": 2, "contract_years_left": 1, "is_rookie": True},
    {"league_team_id": "t1", "sleeper_player_id": "3", "player_name": "Josh Allen", "pos": "QB", "cap_hit": 45, "contract_years_left": 3},
    {"league_team_id": "t1", "sleeper_player_id": "4", "player_name": "Tank Dell", "pos": "WR", "cap_hit": 4, "contract_years_left": 1},
    {"league_team_id": "t2", "sleeper_player_id": "5", "player_name": "Other", "pos": "TE", "cap_hit": 9, "contract_years_left": 1, "is_rookie": True},
]


def test_rookie_decisions_name_the_player_and_choice():
    decisions = [
        {"id": "d1", "player_id": "1", "decision_status": "waiting_for_owner"},
        {"id": "d2", "player_id": "2", "decision_status": "decline_submitted", "owner_choice": "decline"},
    ]
    rows = home.rookie_decisions(decisions, ROSTER, {"1": 16.3})
    assert [(r["name"], r["open"], r["choice"]) for r in rows] == [("Rome Odunze", True, None), ("Ray Davis", False, "walk")]
    assert rows[0]["ppg"] == 16.3 and rows[0]["salary"] == 4.0


def test_rookie_deals_ending_before_the_window_opens():
    rows = home.rookie_deals_ending(ROSTER, "t1", {})
    assert [r["name"] for r in rows] == ["Rome Odunze", "Ray Davis"] and not rows[0]["open"]


def test_draft_prep_pieces():
    books = home.coming_off_books(ROSTER, "t1")
    assert books["total"] == 10.0 and books["players"][0]["name"] in {"Rome Odunze", "Tank Dell"}
    summaries = [{"owner_name": "A", "cap_by_year": [{"space": 10}, {"space": 80}]}, {"owner_name": "B", "cap_by_year": [{"space": 50}, {"space": 20}]}]
    assert [m["name"] for m in home.who_has_money(summaries)] == ["A", "B"]
    assert [m["name"] for m in home.who_has_money(summaries, season_index=0)] == ["B", "A"]
    picks = home.upcoming_picks([{"year": 2028, "round": 1}, {"year": 2027, "round": 2}, {"year": 2027, "round": 1}])
    assert picks["year"] == 2027 and len(picks["picks"]) == 2


def test_avatars_prefer_team_picture():
    users = [{"user_id": "u1", "avatar": "abc", "metadata": {}}, {"user_id": "u2", "avatar": "def", "metadata": {"avatar": "https://x/team.png"}}, {"user_id": "u3"}]
    rosters = [{"roster_id": 1, "owner_id": "u1"}, {"roster_id": 2, "owner_id": "u2"}, {"roster_id": 3, "owner_id": "u3"}]
    assert home.avatars(users, rosters) == {1: "https://sleepercdn.com/avatars/thumbs/abc", 2: "https://x/team.png", 3: None}


def test_lineup_status_from_kickoff():
    # Sunday 1:00 PM Eastern is 17:00 UTC in late October (EDT).
    starts = home.kickoffs([{"gameday": "2026-10-25", "gametime": "13:00", "home_team": "BUF", "away_team": "LA"},
                            {"gameday": "2026-10-26", "gametime": "20:15", "home_team": "DET", "away_team": "MIN"}])
    assert starts["LAR"] == datetime(2026, 10, 25, 17, 0, tzinfo=timezone.utc)
    now = datetime(2026, 10, 25, 18, 0, tzinfo=timezone.utc)
    row = {"starters": ["1", "2", "0", "3", "DET"], "starters_points": [12.5, 0, 0, 0, 0]}
    info = {"1": {"full_name": "Josh Allen", "position": "QB", "team": "BUF"},
            "2": {"full_name": "Amon-Ra St. Brown", "position": "WR", "team": "DET", "injury_status": "Questionable"},
            "3": {"full_name": "Bye Guy", "position": "TE", "team": "KC"}}
    players = home.lineup(row, info, starts, now)
    assert [p["status"] for p in players] == ["playing", "waiting", "empty", "bye", "waiting"]
    assert players[0]["points"] == 12.5 and players[4]["pos"] == "DEF"
    issues = home.lineup_issues(players)
    assert [(p["name"], p["issue"]) for p in issues] == [("Amon-Ra St. Brown", "Questionable"), ("Empty slot", "Empty slot"), ("Bye Guy", "On bye")]
    later = datetime(2026, 10, 25, 21, 0, tzinfo=timezone.utc)
    assert home.lineup(row, info, starts, later)[0]["status"] == "final"


def test_standing_points_earned():
    win_top5 = {"me": {"score": 130, "top5": True}, "them": {"score": 110}}
    loss = {"me": {"score": 90, "top5": False}, "them": {"score": 110}}
    assert home.standing_points_earned(win_top5) == 3
    assert home.standing_points_earned(loss) == 0
    assert home.standing_points_earned(None) == 0


def test_bottom_mode_by_day_and_late_games():
    from datetime import timedelta
    et = home.EASTERN
    sunday = datetime(2026, 11, 1, 12, 0, tzinfo=et)
    starts = {"BUF": datetime(2026, 11, 1, 13, 0, tzinfo=et), "KC": datetime(2026, 11, 1, 16, 25, tzinfo=et),
              "SF": datetime(2026, 11, 1, 16, 5, tzinfo=et), "DAL": datetime(2026, 11, 1, 20, 20, tzinfo=et)}
    assert home.bottom_mode(datetime(2026, 10, 28, 20, 0, tzinfo=et), starts)["mode"] == "risers"   # Wednesday
    assert home.bottom_mode(datetime(2026, 10, 29, 20, 0, tzinfo=et), starts)["mode"] == "risers"   # Thursday
    assert home.bottom_mode(datetime(2026, 10, 31, 20, 0, tzinfo=et), starts)["mode"] == "risers"   # Saturday
    assert home.bottom_mode(sunday, starts)["mode"] == "scoreboard"
    assert home.bottom_mode(datetime(2026, 11, 1, 17, 45, tzinfo=et), starts)["mode"] == "scoreboard"
    assert home.bottom_mode(datetime(2026, 11, 1, 17, 55, tzinfo=et), starts) == {"mode": "shotgun", "window": 10.0}
    assert home.bottom_mode(datetime(2026, 11, 1, 20, 0, tzinfo=et), starts) == {"mode": "shotgun", "window": 7.0}
    assert home.bottom_mode(datetime(2026, 11, 2, 9, 0, tzinfo=et), starts) == {"mode": "shotgun", "window": 5.0}
    assert home.bottom_mode(sunday + timedelta(hours=7), {})["mode"] == "shotgun"   # no schedule: 6:05 PM fallback


def _live(score, rest, left, playing=0):
    sd = round((home.player_spread(rest / left) * left ** 0.5) if left else 0.0, 2)
    return {"score": score, "rest": rest, "left": left, "playing": playing, "projected": round(score + rest, 1), "sd": sd}


def test_last_odds_frozen_and_far_away():
    live = {1: _live(50.0, 0, 0), 2: _live(60.0, 0, 0), 3: _live(150.0, 0, 0)}
    assert home.last_odds(live) == {1: 100.0, 2: 0.0, 3: 0.0}
    live[2] = _live(45.0, 10.0, 1, 1)
    odds = home.last_odds(live)
    assert 0 < odds[1] < 100 and odds[1] + odds[2] == 100 and odds[3] == 0
    assert home.last_odds(live) == odds   # seeded: same numbers every refresh


def test_shotgun_uses_two_percent_cutoff():
    # Sunday night 2026-11-29: last place 7.4 projected back from the next team (outside the old 7 pt window)
    live = {4: _live(50.98, 9.4, 1, 1), 9: _live(53.34, 14.4, 2, 1), 1: _live(56.66, 30.0, 2), 6: _live(83.02, 6.6, 1, 1),
            8: _live(83.70, 42.3, 3), 2: _live(119.52, 6.4, 1, 1), 10: _live(119.54, 0, 0), 7: _live(151.56, 0, 0)}
    names = {k: f"T{k}" for k in live}
    out = home.shotgun(live, names, {}, None, 7.0)
    assert out["last"]["roster_id"] == 4 and not out["locked"]
    shown = [d["roster_id"] for d in out["danger"]]
    assert 9 in shown and out["safe"] == []
    assert all(d["chance"] >= home.LAST_CUTOFF for d in out["danger"])
    assert 10 not in shown and 7 not in shown and 2 not in shown   # can't (or almost can't) finish last


def test_shotgun_locks_when_last_place_cant_be_caught():
    live = {1: _live(81.7, 0, 0), 2: _live(86.2, 0, 0), 3: _live(87.9, 0, 0), 4: _live(120.0, 9.0, 1)}
    out = home.shotgun(live, {1: "Luis", 2: "Mekel", 3: "Grady", 4: "Kevin"}, {}, None, 5.0)
    assert out["locked"] and out["last"]["name"] == "Luis"
    # still playing and close enough to pass Mekel: not locked, and says what he needs
    live[1] = _live(80.1, 5.0, 1, 1)
    out = home.shotgun(live, {1: "Luis", 2: "Mekel", 3: "Grady", 4: "Kevin"}, {}, None, 5.0)
    assert not out["locked"] and out["needs"]["points"] == 6.11 and out["needs"]["to_pass"] == "Mekel"
    assert [d["name"] for d in out["danger"]] == ["Mekel"]


def test_shotgun_hides_owners_under_two_percent():
    # A frozen lowest, D just under A with 2 left; B, C, E are done or already above A.
    live = {1: _live(90.5, 0, 0), 2: _live(93.2, 0, 0), 3: _live(90.9, 3.3, 1, 1), 4: _live(87.9, 10.4, 2, 1),
            5: _live(99.1, 0, 0)}
    names = {1: "A", 2: "B", 3: "C", 4: "D", 5: "E"}
    out = home.shotgun(live, names, {}, None, 5.0)
    assert not out["locked"] and [d["name"] for d in out["danger"]] == ["D"]
    # D is already past A: A is the only one who can finish last, so it locks
    live[4] = _live(95.0, 2.0, 1, 1)
    out = home.shotgun(live, names, {}, None, 5.0)
    assert out["locked"] and out["last"]["name"] == "A"
    # D a hair under A but a big projection still to come: under 2%, so nobody is shown (the app's locked card)
    live[4] = _live(90.4, 20.0, 1, 1)
    assert home.last_odds(live)[4] < home.LAST_CUTOFF
    out = home.shotgun(live, names, {}, None, 5.0)
    assert not out["locked"] and out["danger"] == []


def test_remaining_projection_and_team_live():
    kick = datetime(2026, 11, 1, 18, 0, tzinfo=timezone.utc)
    assert home.remaining("waiting", 12.0, kick, kick) == 12.0
    assert home.remaining("playing", 12.0, kick, kick + (kick - kick).__class__(hours=1.75)) == 6.0
    assert home.remaining("final", 12.0, kick, kick) == 0.0
    rows = [{"roster_id": 1, "starters": ["a", "b"], "starters_points": [10.0, 0.0], "points": 10.0}]
    info = {"a": {"team": "BUF", "position": "QB"}, "b": {"team": "KC", "position": "WR"}}
    starts = {"BUF": kick - (kick - kick).__class__(hours=5), "KC": kick + (kick - kick).__class__(hours=2)}
    live = home.team_live(rows, info, starts, kick, {"a": 20.0, "b": 14.0})
    assert live[1] == {"score": 10.0, "left": 1, "playing": 0, "rest": 14.0, "projected": 24.0, "sd": 7.88}


def test_scoreboard_puts_my_game_first():
    games = [{"matchup_id": 1, "teams": [{"roster_id": 1, "name": "Nick", "score": 98.2}, {"roster_id": 2, "name": "Dylan", "score": 90.4}]},
             {"matchup_id": 2, "teams": [{"roster_id": 4, "name": "Nando", "score": 71.9}, {"roster_id": 3, "name": "Tommy", "score": 84.6}]}]
    board = home.scoreboard(games, {3: {"left": 4, "projected": 101.5}}, 3, {})
    assert board[0]["mine"] and board[0]["teams"][0]["name"] == "Tommy" and board[0]["teams"][0]["left"] == 4
    assert board[0]["teams"][0]["projected"] == 101.5 and board[0]["teams"][1]["projected"] is None
    assert board[1]["teams"][0]["name"] == "Nick"


def test_risers_rank_by_rise_and_skip_noise():
    proj = {"a": 17.9, "b": 18.6, "c": 13.7, "d": 9.0, "e": 30.0, "f": 20.0}
    avg = {"a": 11.2, "b": 12.4, "c": 8.1, "d": 3.0, "e": 10.0, "f": 25.0}
    games = {"a": 7, "b": 6, "c": 5, "d": 1, "e": 6, "f": 7}
    info = {p: {"full_name": p.upper(), "position": "RB", "team": "DET"} for p in proj}
    info["e"]["injury_status"] = "Out"
    rows = home.risers(proj, avg, games, info, {"a": 4, "b": 3}, {3: "Tommy", 4: "Nando"}, 3, {"a": 14.0})
    assert [r["player_id"] for r in rows] == ["a", "b", "c"]   # d: one game, e: out, f: below his average
    assert rows[0]["owner"] == "Nando" and rows[0]["last"] == 14.0 and rows[1]["is_mine"]
    assert rows[2]["owner"] is None and rows[2]["rise"] == 5.6


def test_top5_line_projected_then_final():
    live = {i: {"score": float(100 - i), "projected": float(130 - 3 * i)} for i in range(1, 11)}
    assert home.top5_line(live) == {"line": 115.0, "final": False}
    assert home.top5_line(live, final=True) == {"line": 95.0, "final": True}
    assert home.top5_line({1: live[1]}) is None


def test_home_week_holds_monday_night_until_midnight():
    gamedays = {9: "2026-11-02", 10: "2026-11-09"}
    assert home.schedule_week(gamedays, date(2026, 11, 2)) == 9    # Monday night, games over
    assert home.schedule_week(gamedays, date(2026, 11, 3)) == 10   # Tuesday (Pacific) -> recap of 9
    assert home.phase(date(2026, 11, 2), "in_season", 9, 15) == "game_day"
    assert home.phase(date(2026, 11, 3), "in_season", 10, 15) == "recap"
    assert home.phase(date(2026, 11, 4), "in_season", 10, 15) == "game_day"   # Wednesday: this week's matchup
    assert home.schedule_week(gamedays, date(2026, 11, 10)) is None
    assert home.schedule_week({}, date(2026, 11, 2)) is None


def test_shotgun_holds_until_midnight_pacific():
    late_monday = datetime(2026, 11, 3, 5, 45, tzinfo=timezone.utc)   # 12:45 AM Tue ET, 9:45 PM Mon PT
    assert home.bottom_mode(late_monday, {})["mode"] == "shotgun"
    tuesday = datetime(2026, 11, 3, 8, 30, tzinfo=timezone.utc)       # 12:30 AM Tue PT
    assert home.bottom_mode(tuesday, {})["mode"] == "scoreboard"


def test_top_projected_keeps_five_per_position_best_first():
    proj = {f"r{i}": 20.0 - i for i in range(7)} | {"q": 25.0, "out": 30.0, "new": 18.5}
    info = {p: {"full_name": p, "position": "RB", "team": "DET"} for p in proj}
    info["q"]["position"] = "QB"
    info["out"]["injury_status"] = "IR"
    rows = home.top_projected(proj, {"q": 21.0, "r0": 15.0}, info, {"q": 3}, {3: "Tommy"}, 3, {"q": 30.2})
    assert [r["player_id"] for r in rows] == ["q", "r0", "r1", "new", "r2", "r3"]   # out skipped, 5 RBs kept
    assert rows[0]["is_mine"] and rows[0]["last"] == 30.2 and rows[0]["avg"] == 21.0
    assert rows[3]["avg"] is None and rows[3]["owner"] is None


def test_page_title_by_phase():
    from datetime import date as _d, datetime as _dt, timezone as _tz
    sun, tue, wed = _d(2026, 11, 29), _d(2026, 12, 1), _d(2026, 12, 2)
    assert home.page_title("recap", tue) == "Recap"
    assert home.page_title("game_day", wed) == "Pregame"
    assert home.page_title("game_day", wed, game_today=True) == "Game Day"
    assert home.page_title("game_day", _d(2026, 12, 4)) == "Game Prep"  # Friday
    assert home.page_title("game_day", _d(2026, 12, 5), game_today=True) == "Game Day"  # a Saturday game
    assert home.page_title("game_day", sun, game_today=True) == "Game Day"
    assert home.page_title("playoffs", _d(2026, 12, 20), playoff_label="Semifinal") == "Semifinals"
    assert home.page_title("playoffs", _d(2026, 12, 27), playoff_label="Championship") == "Championship"
    assert home.page_title("playoffs", _d(2026, 12, 20), playoff_label="7th place") == "Playoffs"
    assert home.page_title("playoffs", _d(2026, 12, 22), playoff_label="Championship") == "Recap"
    assert home.page_title("decisions", _d(2027, 2, 1)) == "Offseason"
    assert home.page_title("draft_prep", _d(2027, 7, 10)) == "Draft Prep"
    kick = _dt(2026, 11, 29, 18, 0, tzinfo=_tz.utc)
    assert home.game_today([kick], sun) and not home.game_today([kick], wed)


def test_page_title_draft_and_auction():
    from datetime import date as _d
    draft, auction = "2027-07-24T19:00", "2027-08-01T18:00"
    t = lambda day: home.page_title("draft_prep", day, rookie_draft_at=draft, fa_auction_at=auction)
    assert t(_d(2027, 7, 16)) == "Draft Prep"
    assert t(_d(2027, 7, 17)) == "Draft Week"
    assert t(_d(2027, 7, 24)) == "Draft Night"
    assert t(_d(2027, 7, 25)) == "Auction Week"
    assert t(_d(2027, 8, 1)) == "Bidding Day"
    assert t(_d(2027, 8, 2)) == "Draft Prep"
    assert home.page_title("draft_prep", _d(2027, 7, 24), rookie_draft_at="bad") == "Draft Prep"


def test_top5_line_carries_my_chance():
    live = {r: {"score": 100.0 - 10 * r, "left": 0, "rest": 0.0, "sd": 0.0, "projected": 100.0 - 10 * r, "playing": 0} for r in range(1, 11)}
    live[7] = {"score": 30.0, "left": 3, "rest": 30.0, "sd": 12.0, "projected": 60.0, "playing": 1}  # 5th place is 50
    out = home.top5_line(live, my_roster_id=7)
    assert out["line"] == 60.0 and out["score"] == 30.0 and out["projected"] == 60.0
    assert 50 < out["chance"] < 100
    assert home.top5_line(live, my_roster_id=1)["chance"] == 100
    assert home.top5_line(live, my_roster_id=10)["chance"] == 0
    assert "chance" not in home.top5_line(live)


def test_phase_uses_our_schedule_not_sleeper_status():
    # 2026: week 1 Thu Sep 10 - Mon Sep 14 ... week 17 ends Mon Dec 28 (two-week final 16-17)
    rows = [{"week": 1, "gameday": "2026-09-10"}, {"week": 1, "gameday": "2026-09-14"},
            {"week": 15, "gameday": "2026-12-17"}, {"week": 15, "gameday": "2026-12-21"},
            {"week": 17, "gameday": "2026-12-28"}, {"week": 18, "gameday": "2027-01-03"}]
    spans = home.gameday_spans(rows)
    assert spans[1] == ("2026-09-10", "2026-09-14")
    wed = date(2026, 12, 16)
    assert home.season_live(spans, wed, 17) is True
    # Sleeper says post_season (its playoffs) or anything else: our schedule wins
    assert home.phase(wed, "post_season", 15, 15, in_season=home.season_live(spans, wed, 17)) == "playoffs"
    assert home.phase(wed, "complete", 15, 15, in_season=True) == "playoffs"
    # the day after the final week's last game is the offseason (rookie decisions until June 30)
    after = date(2026, 12, 29)
    assert home.season_live(spans, after, 17) is False
    assert home.phase(after, "in_season", 18, 15, in_season=False) == "decisions"
    # the week before week 1 counts as the season; August doesn't
    assert home.season_live(spans, date(2026, 9, 4), 17) is True
    assert home.season_live(spans, date(2026, 8, 20), 17) is False
    assert home.season_live({}, wed, 17) is None
    # Sleeper fallback (no schedule): post_season is still the season
    assert home.phase(wed, "post_season", 15, 15) == "playoffs"
