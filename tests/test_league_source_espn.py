"""ESPN leagues read one way into the app's Sleeper-shaped reads (league_source). Made-up league, no network."""
from __future__ import annotations

import unittest
from typing import Any

import requests

import league_source
from league_source import espn
from scoring import engine


def entry(pid: int, slot: int, name: str = "P", pos: int = 2, team: int = 1, pts: float = 0.0, week: int | None = None,
          stats: dict | None = None) -> dict[str, Any]:
    player: dict[str, Any] = {"fullName": name, "defaultPositionId": pos, "proTeamId": team, "stats": []}
    if week is not None:
        player["stats"] = [{"scoringPeriodId": week, "statSourceId": 0, "appliedTotal": pts, "stats": stats or {}},
                           {"scoringPeriodId": week, "statSourceId": 1, "appliedTotal": pts + 3, "stats": {}}]
    return {"playerId": pid, "lineupSlotId": slot, "playerPoolEntry": {"appliedStatTotal": pts, "player": player}}


SLOTS = {"0": 1, "2": 2, "4": 2, "6": 1, "23": 1, "7": 1, "16": 1, "17": 0, "20": 3, "21": 1}
SCORING = [
    {"statId": 3, "points": 0.04}, {"statId": 4, "points": 4}, {"statId": 20, "points": -2},
    {"statId": 24, "points": 0.1}, {"statId": 25, "points": 6},
    {"statId": 53, "points": 1, "pointsOverrides": {"6": 1.5}}, {"statId": 42, "points": 0.1}, {"statId": 43, "points": 6},
    {"statId": 72, "points": -2},
    {"statId": 17, "points": 2}, {"statId": 18, "points": 5},          # 300-399 game 2, 400+ game 5
    {"statId": 89, "points": 0, "pointsOverrides": {"16": 5}},          # D/ST only points
    {"statId": 92, "points": 0, "pointsOverrides": {"16": 1}},
    {"statId": 123, "points": 0, "pointsOverrides": {"16": -1}},
    {"statId": 95, "points": 0, "pointsOverrides": {"16": 2}}, {"statId": 99, "points": 1},
    {"statId": 80, "points": 3}, {"statId": 77, "points": 4}, {"statId": 74, "points": 5}, {"statId": 85, "points": -1},
    {"statId": 86, "points": 1},
    {"statId": 6, "points": 1},                                          # every 10 passing yards: can't carry over
    {"statId": 103, "points": 6}, {"statId": 104, "points": 6},          # two ESPN stats, one of our keys (def_td)
    {"statId": 101, "points": 6}, {"statId": 102, "points": 6},
]


def league_raw() -> dict[str, Any]:
    return {
        "id": 99, "seasonId": 2026, "scoringPeriodId": 14,
        "status": {"latestScoringPeriod": 14, "finalScoringPeriod": 17, "isExpired": False},
        "settings": {"name": "Test ESPN", "size": 2,
                     "rosterSettings": {"lineupSlotCounts": SLOTS},
                     "scoringSettings": {"scoringType": "H2H_POINTS", "scoringItems": SCORING},
                     "scheduleSettings": {"matchupPeriodCount": 14, "playoffTeamCount": 4, "playoffMatchupPeriodLength": 1,
                                          "matchupPeriods": {str(i): [i] for i in range(1, 18)}},
                     "acquisitionSettings": {"acquisitionBudget": 100}},
        "members": [{"id": "{A}", "displayName": "ann99", "firstName": "Ann", "lastName": "Able"},
                    {"id": "{B}", "displayName": "bobby", "firstName": "Bob", "lastName": "Baker"}],
        "teams": [
            {"id": 1, "name": "Aces", "primaryOwner": "{A}", "owners": ["{A}"], "waiverRank": 2,
             "transactionCounter": {"acquisitionBudgetSpent": 12},
             "record": {"overall": {"wins": 9, "losses": 4, "ties": 0, "pointsFor": 1500.25, "pointsAgainst": 1400.5}},
             "roster": {"entries": [entry(100, 0, "Q One", 1), entry(200, 2, "R One"), entry(201, 2, "R Two"),
                                    entry(300, 4, "W One", 3), entry(400, 6, "T One", 4), entry(-16012, 16, "Chiefs D/ST", 16, 12),
                                    entry(500, 20, "Bench Guy"), entry(600, 21, "Hurt Guy"), entry(999, 20, "Unknown Guy")]}},
            {"id": 2, "name": "Bees", "primaryOwner": "{B}", "owners": ["{B}", "{A}"],
             "record": {"overall": {"wins": 4, "losses": 9, "ties": 0, "pointsFor": 1300.0, "pointsAgainst": 1450.0}},
             "roster": {"entries": [entry(101, 0), entry(-16028, 16, "Commanders D/ST", 16, 28)]}},
        ],
    }


def week_raw(week: int = 13) -> dict[str, Any]:
    raw = league_raw()
    raw["schedule"] = [{
        "id": 73, "matchupPeriodId": week, "winner": "HOME", "playoffTierType": "NONE",
        "home": {"teamId": 1, "totalPoints": 97.18, "pointsByScoringPeriod": {str(week): 97.18},
                 "rosterForCurrentScoringPeriod": {"entries": [
                     entry(100, 0, "Q One", 1, pts=20.5, week=week, stats={"3": 300, "4": 2, "20": 1, "24": 10}),
                     entry(400, 6, "T One", 4, pts=13.0, week=week, stats={"53": 4, "42": 50, "43": 0}),
                     entry(-16012, 16, "Chiefs D/ST", 16, 12, pts=14.0, week=week,
                           stats={"89": 0, "92": 1, "95": 2, "99": 3, "120": 15, "103": 1}),
                     entry(500, 20, "Bench Guy", pts=4.0, week=week)]}},
        "away": {"teamId": 2, "totalPoints": 96.12, "pointsByScoringPeriod": {str(week): 96.12},
                 "rosterForCurrentScoringPeriod": {"entries": [entry(101, 0, pts=11.0, week=week)]}},
    }]
    return raw


def mapper() -> Any:
    known = {"100": "4984", "101": "6797", "200": "9509", "201": "8138", "300": "6794", "400": "4866", "500": "7564", "600": "11632"}
    return espn.player_mapper(lambda e: known.get(str(e)))


class SourceIdTest(unittest.TestCase):
    def test_round_trip_and_no_digits(self):
        sid = espn.source_id("1086064", 2026)
        self.assertEqual(sid, "espn-baigage-cacg")
        self.assertFalse(any(c.isdigit() for c in sid))  # Sleeper jobs that keep only digits skip it
        self.assertEqual(espn.parse_source_id(sid), ("1086064", 2026))
        self.assertTrue(espn.is_espn(sid))
        self.assertFalse(espn.is_espn("1361083066197491712"))
        with self.assertRaises(ValueError):
            espn.source_id("abc", 2026)

    def test_handles_only_outside_league_paths(self):
        sid = espn.source_id("5", 2026)
        self.assertTrue(league_source.handles(f"league/{sid}/rosters"))
        self.assertTrue(league_source.handles(f"https://api.sleeper.app/v1/league/{sid}/matchups/3"))
        self.assertFalse(league_source.handles("league/1361083066197491712/rosters"))
        self.assertFalse(league_source.handles("state/nfl"))
        self.assertFalse(league_source.handles("league/mirror-abc/rosters"))


class ShapesTest(unittest.TestCase):
    def test_roster_positions(self):
        self.assertEqual(espn.roster_positions(SLOTS),
                         ["QB", "RB", "RB", "WR", "WR", "TE", "FLEX", "SUPER_FLEX", "DEF", "BN", "BN", "BN"])

    def test_league_users_rosters(self):
        raw = league_raw()
        info = espn.league(raw, "espn-x")
        self.assertEqual(info["name"], "Test ESPN")
        self.assertEqual(info["settings"]["playoff_week_start"], 15)
        self.assertEqual(info["settings"]["playoff_teams"], 4)
        self.assertEqual(info["settings"]["reserve_slots"], 1)
        users = espn.users(raw)
        self.assertEqual([u["display_name"] for u in users], ["ann99", "bobby"])
        self.assertEqual(users[0]["metadata"]["team_name"], "Aces")
        teams = espn.teams(raw)
        self.assertEqual(teams[0]["owner_name"], "Ann Able")
        self.assertEqual(teams[1]["co_owners"], ["{A}"])
        rosters = espn.rosters(raw, mapper())
        r1 = rosters[0]
        self.assertEqual(r1["roster_id"], 1)
        self.assertEqual(r1["owner_id"], "{A}")
        self.assertIn("KC", r1["players"])                      # D/ST is the team abbreviation
        self.assertNotIn(None, r1["players"])                   # unmatched players are left out
        self.assertEqual(r1["reserve"], ["11632"])
        self.assertEqual(r1["starters"], ["4984", "9509", "8138", "6794", "0", "4866", "0", "0", "KC"])
        self.assertEqual(r1["settings"]["wins"], 9)
        self.assertEqual((r1["settings"]["fpts"], r1["settings"]["fpts_decimal"]), (1500, 25))
        self.assertEqual(r1["settings"]["waiver_budget_used"], 12)
        self.assertIn("WAS", rosters[1]["players"])              # ESPN's WSH is WAS here

    def test_matchups(self):
        rows = espn.matchups(week_raw(13), 13, mapper())
        self.assertEqual([r["roster_id"] for r in rows], [1, 2])
        self.assertEqual(rows[0]["matchup_id"], rows[1]["matchup_id"])
        self.assertEqual(rows[0]["points"], 97.18)
        self.assertEqual(rows[0]["starters"][0], "4984")
        self.assertEqual(rows[0]["starters"][-1], "KC")
        self.assertIn("7564", rows[0]["players"])               # bench player is on the roster, not a starter
        self.assertNotIn("7564", rows[0]["starters"])
        self.assertEqual(rows[0]["players_points"]["4866"], 13.0)
        self.assertEqual(espn.matchups(week_raw(13), 12, mapper())[0]["matchup_id"], None)  # no game that week


class ScoringTest(unittest.TestCase):
    def test_rules(self):
        rules, missing = espn.scoring_rules(SCORING)
        self.assertEqual(rules["pass_yd"], 0.04)
        self.assertEqual(rules["rec"], 1)
        self.assertEqual(rules["bonus_rec_te"], 0.5)            # TE premium from the TE override
        self.assertEqual(rules["bonus_pass_yd_300"], 2)
        self.assertEqual(rules["bonus_pass_yd_400"], 3)         # stacked: a 400-yard game still pays ESPN's 5
        self.assertEqual(rules["pts_allow_0"], 5)               # D/ST override used
        self.assertEqual(rules["pts_allow_14_17"], 1)
        self.assertEqual(rules["pts_allow_28_34"], -1)
        self.assertEqual(rules["int"], 2)
        for k in ("fgm_0_19", "fgm_20_29", "fgm_30_39"):
            self.assertEqual(rules[k], 3)
        self.assertEqual(rules["fgm_50p"], 5)
        self.assertEqual(rules["fgmiss"], -1)
        self.assertTrue(any("10 passing yards" in m for m in missing))
        self.assertEqual(rules["def_td"], 6)                    # once, not 12
        self.assertEqual(rules["st_td"], 6)

    def test_fifty_to_fifty_nine(self):
        rules, _ = espn.scoring_rules([{"statId": 198, "points": 5}, {"statId": 80, "points": 3}])
        self.assertEqual(rules["fgm_50_59"], 5)
        line = espn.stat_line({"198": 1, "199": 1, "74": 1, "75": 1, "80": 2}, "K")
        self.assertEqual(engine.player_points(line, rules, "K"), 11)

    def test_our_engine_scores_what_espn_scores(self):
        """A stat line from ESPN, scored by our engine with the imported rules, gives ESPN's points."""
        rules, _ = espn.scoring_rules(SCORING)
        lines = espn.player_lines(week_raw(13), 13, mapper())
        qb = lines["4984"]   # 300 yds 12 + 2 TD 8 - INT 2 + 10 rush yds 1 + 300-yard bonus 2 = 21
        self.assertAlmostEqual(engine.player_points(qb["stats"], rules, qb["pos"]), 21.0)
        te = lines["4866"]   # 4 catches x 1.5 + 50 yds 5 = 11
        self.assertAlmostEqual(engine.player_points(te["stats"], rules, te["pos"]), 11.0)
        dst = lines["KC"]    # 15 allowed (14-17: 1) + 2 INT x2 + 3 sacks + pick six 6 = 14
        self.assertAlmostEqual(engine.player_points(dst["stats"], rules, dst["pos"]), 14.0)

    def test_sleeper_buckets_unchanged(self):
        """A Sleeper league's points-allowed buckets score as before (ESPN's overlapping ranges are ignored)."""
        sleeper = {"pts_allow_14_20": 1, "pts_allow_21_27": 0, "pts_allow_35p": -4}
        self.assertEqual(engine.player_points({"pts_allow": 17}, sleeper, "DEF"), 1)
        self.assertEqual(engine.player_points({"pts_allow": 40}, sleeper, "DEF"), -4)
        espn_rules = {"pts_allow_14_17": 1, "pts_allow_18_21": 0.5, "pts_allow_35_45": -3, "pts_allow_46p": -5}
        self.assertEqual(engine.player_points({"pts_allow": 19}, espn_rules, "DEF"), 0.5)
        self.assertEqual(engine.player_points({"pts_allow": 50}, espn_rules, "DEF"), -5)


class _Resp:
    def __init__(self, data: Any, status: int = 200):
        self._data, self.status_code = data, status

    def json(self) -> Any:
        return self._data

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class RoutingTest(unittest.TestCase):
    def setUp(self):
        self.calls: list[dict[str, Any]] = []

        def fake_get(url, params=None, cookies=None, **_):
            self.calls.append({"url": url, "params": params, "cookies": cookies})
            views = {v for k, v in params or [] if k == "view"}
            return _Resp(week_raw(13) if "mBoxscore" in views else league_raw())

        league_source.clear()
        self._get, league_source.get = league_source.get, fake_get
        league_source._mapper_override = mapper()
        self.sid = espn.source_id("4242", 2026)
        league_source.remember_cookies(self.sid, {"espn_s2": "s2", "SWID": "{X}"})

    def tearDown(self):
        league_source.get = self._get
        league_source._mapper_override = None
        league_source.clear()

    def test_answers(self):
        self.assertEqual(league_source.answer(f"league/{self.sid}")["league_id"], self.sid)
        self.assertEqual(len(league_source.answer(f"league/{self.sid}/users")), 2)
        self.assertEqual(len(league_source.answer(f"league/{self.sid}/rosters")), 2)
        self.assertEqual(league_source.answer(f"league/{self.sid}/matchups/13")[0]["points"], 97.18)
        self.assertEqual(league_source.answer(f"league/{self.sid}/matchups/30"), [])
        self.assertEqual(league_source.answer(f"league/{self.sid}/transactions/3"), [])
        self.assertEqual(league_source.answer(f"league/{self.sid}/traded_picks"), [])
        self.assertTrue(all(c["cookies"] == {"espn_s2": "s2", "SWID": "{X}"} for c in self.calls))
        self.assertIn("/seasons/2026/", self.calls[0]["url"])
        self.assertIn("/leagues/4242", self.calls[0]["url"])
        base_calls = sum(1 for c in self.calls if ("view", "mRoster") in (c["params"] or []))
        self.assertEqual(base_calls, 1)  # league, users and rosters share one cached ESPN read

    def test_server_reads_go_through_it(self):
        from api import sleeper
        sleeper.clear()
        before = sleeper.fetch
        sleeper.fetch = lambda url: self.fail(f"Sleeper was called for an ESPN league: {url}")
        try:
            self.assertEqual(sleeper.get(f"league/{self.sid}/rosters")[0]["roster_id"], 1)
        finally:
            sleeper.fetch = before
            sleeper.clear()

    def test_website_requests_hook(self):
        league_source.install_requests_hook()
        r = requests.get(f"https://api.sleeper.app/v1/league/{self.sid}/users", timeout=5)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()[1]["display_name"], "bobby")

    def test_private_league_without_cookies(self):
        league_source.get = lambda *a, **k: _Resp({"messages": ["no"]}, 401)
        league_source.clear()
        league_source.remember_cookies(self.sid, {})
        with self.assertRaises(espn.EspnError) as ctx:
            league_source.answer(f"league/{self.sid}/rosters")
        self.assertEqual(ctx.exception.status, 401)


class HistoryTest(unittest.TestCase):
    def test_previous_season_chain(self):
        raw = {**league_raw(), "status": {"previousSeasons": [2024, 2025]}}
        sid = espn.source_id("4242", 2026)
        self.assertEqual(espn.league(raw, sid)["previous_league_id"], espn.source_id("4242", 2025))
        self.assertIsNone(espn.league(raw, espn.source_id("4242", 2024))["previous_league_id"])

    def test_transactions(self):
        raw = {"transactions": [
            {"id": "a", "type": "FREEAGENT", "status": "EXECUTED", "scoringPeriodId": 5, "proposedDate": 1,
             "items": [{"type": "ADD", "playerId": 200, "toTeamId": 1, "fromTeamId": 0},
                       {"type": "DROP", "playerId": 500, "fromTeamId": 1, "toTeamId": 0}]},
            {"id": "b", "type": "WAIVER", "status": "EXECUTED", "scoringPeriodId": 5, "bidAmount": 7, "processDate": 2,
             "items": [{"type": "ADD", "playerId": 300, "toTeamId": 2, "fromTeamId": 0}]},
            {"id": "c", "type": "ROSTER", "status": "EXECUTED", "scoringPeriodId": 5,
             "items": [{"type": "LINEUP", "playerId": 100, "toTeamId": 0, "fromTeamId": 0}]},
            {"id": "d", "type": "WAIVER", "status": "FAILED_ROSTERLIMIT", "scoringPeriodId": 5, "items": []},
            {"id": "p", "type": "TRADE_PROPOSAL", "status": "ACCEPTED", "scoringPeriodId": 4,
             "items": [{"type": "TRADE", "playerId": 100, "fromTeamId": 1, "toTeamId": 2},
                       {"type": "TRADE", "playerId": 101, "fromTeamId": 2, "toTeamId": 1}]},
            {"id": "t", "type": "TRADE_ACCEPT", "status": "EXECUTED", "scoringPeriodId": 5, "relatedTransactionId": "p", "items": []},
            {"id": "u", "type": "TRADE_ACCEPT", "status": "EXECUTED", "scoringPeriodId": 5, "relatedTransactionId": "gone", "items": []},
            {"id": "w", "type": "FREEAGENT", "status": "EXECUTED", "scoringPeriodId": 6,
             "items": [{"type": "ADD", "playerId": 400, "toTeamId": 1, "fromTeamId": 0}]},
        ]}
        got = {t["transaction_id"]: t for t in espn.transactions(raw, 5, mapper())}
        self.assertEqual(set(got), {"espn-a", "espn-b", "espn-t"})
        self.assertEqual(got["espn-a"]["adds"], {"9509": 1})
        self.assertEqual(got["espn-a"]["drops"], {"7564": 1})
        self.assertEqual(got["espn-b"]["type"], "waiver")
        self.assertEqual(got["espn-b"]["settings"], {"waiver_bid": 7})
        self.assertEqual(got["espn-t"]["adds"], {"4984": 2, "6797": 1})
        self.assertEqual(got["espn-t"]["roster_ids"], [1, 2])
        # the History builder reads them as it reads Sleeper's
        from pipeline.league_history.build import OwnerMap, build_transaction_events
        owners = OwnerMap(espn.users(league_raw()), espn.rosters(league_raw(), mapper()))
        events = build_transaction_events("L", 2026, list(got.values()), owners, {}, {})
        self.assertEqual(sorted(e["kind"] for e in events), ["add", "drop", "trade", "trade", "waiver"])

    def test_drafts_and_picks(self):
        raw = {**league_raw(), "draftDetail": {"drafted": True, "completeDate": 5, "picks": [
            {"overallPickNumber": 2, "roundId": 1, "roundPickNumber": 2, "teamId": 2, "playerId": 101},
            {"overallPickNumber": 1, "roundId": 1, "roundPickNumber": 1, "teamId": 1, "playerId": 100},
            {"overallPickNumber": 3, "roundId": 2, "roundPickNumber": 1, "teamId": 2, "playerId": 200, "bidAmount": 4}]}}
        sid = espn.source_id("4242", 2026)
        d = espn.drafts(raw, sid)
        self.assertEqual(d[0]["draft_id"], sid)
        self.assertEqual(d[0]["slot_to_roster_id"], {"1": 1, "2": 2})
        picks = espn.draft_picks(raw, mapper())
        self.assertEqual([p["player_id"] for p in picks], ["4984", "6797", "9509"])
        self.assertEqual(picks[2]["metadata"], {"amount": "4"})
        self.assertTrue(league_source.handles(f"https://api.sleeper.app/v1/draft/{sid}/picks"))
        self.assertFalse(league_source.handles("draft/1234567/picks"))

    def test_final_places(self):
        raw = league_raw()
        self.assertEqual(espn.winners_bracket(raw), [])  # season still going
        for t, rank in zip(raw["teams"], (2, 1)):
            t["rankCalculatedFinal"] = rank
        bracket = espn.winners_bracket(raw)
        self.assertEqual([(g["p"], g["w"], g["l"]) for g in bracket], [(1, 2, 1)])
        from pipeline.league_history.build import OwnerMap, build_season_results
        owners = OwnerMap(espn.users(raw), espn.rosters(raw, mapper()))
        rows = build_season_results("L", 2025, bracket, [], owners, {})
        self.assertEqual([(r["roster_id"], r["playoff_place"]) for r in rows], [(2, 1), (1, 2)])

    def test_cookies_shared_by_seasons(self):
        league_source.clear()
        league_source.remember_cookies(espn.source_id("4242", 2026), {"espn_s2": "s2", "SWID": "{X}"})
        self.assertEqual(league_source.known_cookies(espn.source_id("4242", 2024)), {"espn_s2": "s2", "SWID": "{X}"})
        self.assertIsNone(league_source.known_cookies(espn.source_id("9999", 2026)))
        league_source.clear()


class OwnerMatchTest(unittest.TestCase):
    def test_owner_matches(self):
        from services.espn_setup import owner_matches
        teams = [{"owner_name": "Ann Able", "owner_display_name": "ann99", "team_name": "Aces"},
                 {"owner_name": "Bob Baker", "owner_display_name": "bobby", "team_name": "Bees"}]
        got = owner_matches(["Ann", "bobby", "Aces", "Zed"], teams)
        self.assertEqual(got, {"Ann": "Ann Able", "bobby": "Bob Baker", "Aces": "Ann Able", "Zed": None})


if __name__ == "__main__":
    unittest.main()


class TradeFitPerLeagueTest(unittest.TestCase):
    def test_leagues_with_no_shared_owners_fit_apart(self):
        from league_ai.learning_job import league_groups
        groups = league_groups({"legacy-2026": {"ann", "bob"}, "legacy-2025": {"bob", "cy"}, "test": {"ann"},
                                "brotherhood": {"dee", "eve"}, "empty": set()})
        self.assertEqual(groups, [["brotherhood"], ["empty"], ["legacy-2025", "legacy-2026", "test"]])
