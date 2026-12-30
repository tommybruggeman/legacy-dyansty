"""ESPN fantasy football leagues, read one way and handed to the app in the shapes it already reads.

The app reads a league as Sleeper's public API shapes (league, users, rosters, matchups/<week>). A league set up from
ESPN gets a source id in place of a Sleeper id (see `source_id`), and every read under it is answered here from ESPN's
public league API, turned into those shapes. Nothing is ever written to ESPN. Scoring, standings, brackets, odds and
the GM stay ours (scoring/engine.py with the league's saved rules), exactly as for a Sleeper league; ESPN only says who
is on which team and who started. Once the league switch is on (api/own_league.py) the app's own rosters and lineups
take over and ESPN is no longer read for them.

Private leagues need the commissioner's two ESPN cookies (espn_s2 and SWID); public leagues need none.

Everything that knows ESPN's ids and field names lives in this file, so the source can be swapped or cut off in one place.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Iterable, Mapping

import requests

BASE = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/segments/0/leagues/{league}"
PREFIX = "espn-"

# Source ids carry no digits (each digit written as a letter, 0 -> a ... 9 -> j), the same trick the test-league mirror
# ids use: scripts that keep only the digits of a Sleeper id see an empty id and skip the league, so no Sleeper job can
# ever touch it. Format: espn-<league id>-<season>, both in letters.
_TO_LETTERS = str.maketrans("0123456789", "abcdefghij")
_TO_DIGITS = str.maketrans("abcdefghij", "0123456789")


def is_espn(source: Any) -> bool:
    return str(source or "").startswith(PREFIX)


def source_id(league_id: Any, season: Any) -> str:
    league, year = str(league_id).strip(), str(season).strip()
    if not league.isdigit() or not year.isdigit():
        raise ValueError("ESPN league id and season must be numbers")
    return f"{PREFIX}{league.translate(_TO_LETTERS)}-{year.translate(_TO_LETTERS)}"


def parse_source_id(source: str) -> tuple[str, int]:
    """espn-<league>-<season> -> (ESPN league id, season)."""
    m = re.fullmatch(r"espn-([a-j]+)-([a-j]{4})", str(source or ""))
    if not m:
        raise ValueError("not an ESPN source id")
    return m.group(1).translate(_TO_DIGITS), int(m.group(2).translate(_TO_DIGITS))


# ---- Reading ESPN -----------------------------------------------------------------------------------------------------

class EspnError(RuntimeError):
    """ESPN said no: the league doesn't exist (404) or is private and the cookies are missing or wrong (401)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def fetch(league_id: str, season: int, views: Iterable[str], *, scoring_period: int | None = None,
          cookies: Mapping[str, str] | None = None, get: Callable[..., Any] = requests.get) -> dict[str, Any]:
    """One read of ESPN's league API with the given views (mTeam, mRoster, mMatchup, mSettings, mBoxscore...)."""
    params: list[tuple[str, Any]] = [("view", v) for v in views]
    if scoring_period:
        params.append(("scoringPeriodId", int(scoring_period)))
    jar = {k: v for k, v in (cookies or {}).items() if v}
    r = get(BASE.format(season=int(season), league=str(league_id)), params=params, cookies=jar or None, timeout=25,
            headers={"Accept": "application/json"})
    if r.status_code == 401:
        raise EspnError(401, "ESPN says this league is private. Add the espn_s2 and SWID cookies.")
    if r.status_code == 404:
        raise EspnError(404, "ESPN could not find that league for that season.")
    r.raise_for_status()
    data = r.json()
    if not isinstance(data, dict):  # some old seasons answer with a one-item list
        data = (data or [{}])[0]
    return data


# ---- Lineup slots -----------------------------------------------------------------------------------------------------

# ESPN lineup slot id -> the app's (Sleeper's) roster position name. Slots the app doesn't play (punter, head coach,
# offensive player-only quirks) are left out. 20 = bench, 21 = IR.
SLOT = {0: "QB", 2: "RB", 4: "WR", 6: "TE", 3: "WRRB_FLEX", 5: "REC_FLEX", 23: "FLEX", 7: "SUPER_FLEX", 17: "K",
        16: "DEF", 8: "DL", 9: "DL", 11: "DL", 10: "LB", 12: "DB", 13: "DB", 14: "DB", 15: "IDP_FLEX"}
BENCH, IR = 20, 21
_ORDER = ["QB", "RB", "WR", "TE", "WRRB_FLEX", "REC_FLEX", "FLEX", "SUPER_FLEX", "K", "DEF", "DL", "LB", "DB", "IDP_FLEX"]
# ESPN default position id -> position
POSITION = {1: "QB", 2: "RB", 3: "WR", 4: "TE", 5: "K", 16: "DEF", 9: "DL", 10: "DL", 11: "LB", 12: "DB", 13: "DB"}
# ESPN pro team id -> NFL abbreviation the app uses (Washington is WAS here, WSH at ESPN)
PRO_TEAM = {1: "ATL", 2: "BUF", 3: "CHI", 4: "CIN", 5: "CLE", 6: "DAL", 7: "DEN", 8: "DET", 9: "GB", 10: "TEN",
            11: "IND", 12: "KC", 13: "LV", 14: "LAR", 15: "MIA", 16: "MIN", 17: "NE", 18: "NO", 19: "NYG", 20: "NYJ",
            21: "PHI", 22: "ARI", 23: "PIT", 24: "LAC", 25: "SF", 26: "SEA", 27: "TB", 28: "WAS", 29: "CAR", 30: "JAX",
            33: "BAL", 34: "HOU"}


def roster_positions(lineup_slot_counts: Mapping[Any, Any]) -> list[str]:
    """ESPN's lineupSlotCounts -> the app's roster_positions (starters in a fixed order, then one BN per bench spot)."""
    counts: dict[str, int] = {}
    bench = 0
    for slot, n in (lineup_slot_counts or {}).items():
        slot, n = int(slot), int(n or 0)
        if n <= 0:
            continue
        if slot == BENCH:
            bench += n
        elif slot in SLOT:
            counts[SLOT[slot]] = counts.get(SLOT[slot], 0) + n
    return [p for p in _ORDER for _ in range(counts.get(p, 0))] + ["BN"] * bench


def _slot_ids_for(position: str) -> set[int]:
    return {s for s, p in SLOT.items() if p == position}


# ---- Scoring rules ----------------------------------------------------------------------------------------------------

# ESPN stat id -> the app's stat key(s). A rule on that stat gives each key the same weight. Stats ESPN counts in
# ranges our keys split finer (field goals under 40 yards) give every finer key the same weight.
STAT_KEYS: dict[int, tuple[str, ...]] = {
    0: ("pass_att",), 1: ("pass_cmp",), 2: ("pass_inc",), 3: ("pass_yd",), 4: ("pass_td",), 19: ("pass_2pt",),
    20: ("pass_int",), 64: ("pass_sack",),
    23: ("rush_att",), 24: ("rush_yd",), 25: ("rush_td",), 26: ("rush_2pt",),
    41: ("rec",), 53: ("rec",), 42: ("rec_yd",), 43: ("rec_td",), 44: ("rec_2pt",), 58: ("rec_tgt",),
    63: ("fum_rec_td",), 68: ("fum",), 72: ("fum_lost",), 114: ("kr_yd",), 115: ("pr_yd",),
    # kicking
    80: ("fgm_0_19", "fgm_20_29", "fgm_30_39"), 77: ("fgm_40_49",), 85: ("fgmiss",), 86: ("xpm",), 88: ("xpmiss",),
    82: ("fgmiss_0_19", "fgmiss_20_29", "fgmiss_30_39"), 79: ("fgmiss_40_49",),
    # team defense
    99: ("sack",), 95: ("int",), 96: ("fum_rec",), 97: ("blk_kick",), 98: ("safe",), 106: ("ff",),
    93: ("def_td",), 103: ("def_td",), 104: ("def_td",), 101: ("st_td",), 102: ("st_td",), 105: ("def_st_td",),
    205: ("def_2pt",), 206: ("def_2pt",), 120: ("pts_allow",), 187: ("pts_allow",), 127: ("yds_allow",),
    89: ("pts_allow_0",), 90: ("pts_allow_1_6",), 91: ("pts_allow_7_13",), 92: ("pts_allow_14_17",),
    121: ("pts_allow_18_21",), 122: ("pts_allow_22_27",), 123: ("pts_allow_28_34",), 124: ("pts_allow_35_45",),
    125: ("pts_allow_46p",),
    128: ("yds_allow_0_100",), 129: ("yds_allow_100_199",), 130: ("yds_allow_200_299",), 131: ("yds_allow_300_349",),
    132: ("yds_allow_350_399",), 133: ("yds_allow_400_449",), 134: ("yds_allow_450_499",), 135: ("yds_allow_500_549",),
    136: ("yds_allow_550p",),
}
# ESPN's range bonuses (a 300-399 yard game, then 400+) -> our stacked bonuses (300+, 400+): the higher bonus carries
# the difference, so a 450-yard game still scores ESPN's 400+ amount.
RANGE_BONUS = {17: (18, "bonus_pass_yd_300", "bonus_pass_yd_400"),
               37: (38, "bonus_rush_yd_100", "bonus_rush_yd_200"),
               56: (57, "bonus_rec_yd_100", "bonus_rec_yd_200")}
RANGE_TOP = {v[0] for v in RANGE_BONUS.values()}
LONG_FG = (74, 201)  # 50+ (50-59 when the league also scores 60+), 60+
LONG_MISS = (76, 203)
DEFENSE_STATS = set(range(89, 137)) | {187, 205, 206}
KICKER_STATS = set(range(74, 89)) | {198, 199, 200, 201, 202, 203}
# 50-59 yard field goals made (198) and missed (200) are scored on their own; 199 is attempts
CATCH_SLOTS = {"6": "bonus_rec_te", "2": "bonus_rec_rb", "4": "bonus_rec_wr"}
# what each stat id means, for the list of rules we couldn't carry over
LABEL = {5: "every 5 passing yards", 6: "every 10 passing yards", 7: "every 20 passing yards", 8: "every 25 passing yards",
         9: "every 50 passing yards", 10: "every 100 passing yards", 15: "40+ yard TD pass bonus",
         16: "50+ yard TD pass bonus", 27: "every 5 rushing yards", 28: "every 10 rushing yards",
         35: "40+ yard TD rush bonus", 36: "50+ yard TD rush bonus", 45: "40+ yard TD catch bonus",
         46: "50+ yard TD catch bonus", 47: "every 5 receiving yards", 48: "every 10 receiving yards"}


def _weight(item: Mapping[str, Any], slot: str | None) -> float:
    overrides = item.get("pointsOverrides") or {}
    if slot is not None and slot in overrides:
        return float(overrides[slot])
    return float(item.get("points") or 0)


def scoring_rules(items: Iterable[Mapping[str, Any]]) -> tuple[dict[str, float], list[str]]:
    """ESPN's scoringItems -> ({our stat key: points}, [rules we couldn't carry over, in words]).

    Team defense and kicker stats use the D/ST or K override when ESPN sets one (many leagues put those points only
    there). A reception bonus for one position becomes our TE/RB/WR catch bonus. Anything else we can't express is
    listed so the commissioner can fix it in Settings > Scoring.
    """
    by_id = {int(i["statId"]): i for i in items or [] if i.get("statId") is not None}
    rules: dict[str, float] = {}
    missing: list[str] = []

    def add(key: str, pts: float) -> None:
        if pts:
            rules[key] = round(rules.get(key, 0.0) + pts, 4)

    for sid, item in by_id.items():
        slot = "16" if sid in DEFENSE_STATS else "17" if sid in KICKER_STATS else None
        pts = _weight(item, slot)
        overrides = {k: float(v) for k, v in (item.get("pointsOverrides") or {}).items()}
        if sid in RANGE_BONUS:
            top_id, low_key, high_key = RANGE_BONUS[sid]
            top = _weight(by_id[top_id], None) if top_id in by_id else 0.0  # no top rule: ESPN pays nothing past it
            add(low_key, pts)
            add(high_key, top - pts)
            continue
        if sid in RANGE_TOP:
            if not any(lo for lo, v in RANGE_BONUS.items() if v[0] == sid and lo in by_id):
                add(next(v[2] for v in RANGE_BONUS.values() if v[0] == sid), pts)
            continue
        if sid in (198, 200):  # ESPN's 50-59 yard field goals made / missed
            add("fgm_50_59" if sid == 198 else "fgmiss_50_59", pts)
            continue
        if sid in LONG_FG or sid in LONG_MISS:
            split = (201 in by_id or 198 in by_id) if sid in LONG_FG else (203 in by_id or 200 in by_id)
            made = sid in LONG_FG
            if sid in (74, 76):
                add(("fgm_50_59" if split else "fgm_50p") if made else ("fgmiss_50_59" if split else "fgmiss_50p"), pts)
            else:
                add("fgm_60p" if made else "fgmiss_60p", pts)
            continue
        if sid in (41, 53):
            if sid == 41 and 53 in by_id:
                continue  # the same catches twice; 53 is the one ESPN scores
            add("rec", float(item.get("points") or 0))
            for s, key in CATCH_SLOTS.items():
                if s in overrides:
                    add(key, overrides[s] - float(item.get("points") or 0))
            continue
        keys = STAT_KEYS.get(sid)
        if not keys:
            if pts:
                missing.append(f"{LABEL.get(sid, f'ESPN stat {sid}')} ({pts:g} pts)")
            continue
        if slot is None and any(abs(v - pts) > 1e-9 for v in overrides.values()):
            missing.append(f"{LABEL.get(sid, keys[0].replace('_', ' '))}: a different value for some positions")
        for key in keys:
            # several ESPN stats can feed one of our keys (an interception-return TD and a fumble-return TD are both a
            # defensive TD): the key is worth that rule's points once, not their sum
            if key in rules or not pts:
                if key in rules and abs(rules[key] - pts) > 1e-9 and pts:
                    missing.append(f"{LABEL.get(sid, f'ESPN stat {sid}')}: {pts:g} pts, but this app scores it with "
                                   f"{key.replace('_', ' ')} at {rules[key]:g}")
                continue
            rules[key] = pts
    return rules, missing


def stat_line(stats: Mapping[Any, Any], position: str | None = None) -> dict[str, float]:
    """One ESPN stat line ({stat id: value}) -> our stat keys, the way our own feeds give them, so our engine can score it."""
    s = {int(k): float(v or 0) for k, v in (stats or {}).items() if str(k).lstrip("-").isdigit()}
    line: dict[str, float] = {}
    simple = {0: "pass_att", 1: "pass_cmp", 2: "pass_inc", 3: "pass_yd", 4: "pass_td", 19: "pass_2pt", 20: "pass_int",
              64: "pass_sack", 23: "rush_att", 24: "rush_yd", 25: "rush_td", 26: "rush_2pt", 53: "rec", 42: "rec_yd",
              43: "rec_td", 44: "rec_2pt", 58: "rec_tgt", 63: "fum_rec_td", 68: "fum", 72: "fum_lost", 114: "kr_yd",
              115: "pr_yd", 86: "xpm", 88: "xpmiss", 85: "fgmiss", 77: "fgm_40_49", 79: "fgmiss_40_49",
              99: "sack", 95: "int", 96: "fum_rec", 97: "blk_kick", 98: "safe", 106: "ff", 205: "def_2pt"}
    for sid, key in simple.items():
        if sid in s:
            line[key] = line.get(key, 0.0) + s[sid]
    if 53 not in s and 41 in s:
        line["rec"] = s[41]
    if 80 in s:
        line["fgm_30_39"] = s[80]  # under 40: our under-40 keys all carry ESPN's one weight, so any one bucket scores it
    if 82 in s:
        line["fgmiss_30_39"] = s[82]
    for made, (all_id, mid_id, top_id) in (("fgm", (74, 198, 201)), ("fgmiss", (76, 200, 203))):
        if all_id in s or mid_id in s or top_id in s:
            top = s.get(top_id, 0.0)
            mid = s[mid_id] if mid_id in s else max(0.0, s.get(all_id, 0.0) - top)
            line[f"{made}_50_59"], line[f"{made}_60p"] = mid, top
            line[f"{made}_50p"] = s[all_id] if all_id in s else mid + top
    if str(position or "").upper() == "DEF":
        line["def_td"] = s.get(93, 0.0) + s.get(103, 0.0) + s.get(104, 0.0)
        line["st_td"] = s.get(101, 0.0) + s.get(102, 0.0)
        line["def_st_td"] = line["def_td"] + line["st_td"]
        if 120 in s or 187 in s:
            line["pts_allow"] = s.get(120, s.get(187, 0.0))
        if 127 in s:
            line["yds_allow"] = s[127]
    for low_id, (top_id, low_key, high_key) in RANGE_BONUS.items():
        if low_id in s or top_id in s:
            line[low_key] = 1.0 if (s.get(low_id, 0) or s.get(top_id, 0)) else 0.0
            line[high_key] = 1.0 if s.get(top_id, 0) else 0.0
    return line


# ---- Player ids -------------------------------------------------------------------------------------------------------

def player_mapper(sleeper_for_espn: Callable[[str], str | None],
                  sleeper_for_name: Callable[[str, str | None, str | None], str | None] | None = None
                  ) -> Callable[[Mapping[str, Any]], str | None]:
    """A function from one ESPN roster entry to the app's player id. Team defenses are the NFL team's abbreviation;
    everyone else goes through the id crosswalk, then name + position + team."""
    def pid(entry: Mapping[str, Any]) -> str | None:
        espn_id = entry.get("playerId")
        player = ((entry.get("playerPoolEntry") or {}).get("player") or {})
        try:
            n = int(espn_id)
        except (TypeError, ValueError):
            return None
        if n < 0:  # D/ST: -16000 - pro team id
            return PRO_TEAM.get(-16000 - n)
        found = sleeper_for_espn(str(n))
        if found:
            return str(found)
        if sleeper_for_name and player.get("fullName"):
            pos = POSITION.get(int(player.get("defaultPositionId") or 0))
            team = PRO_TEAM.get(int(player.get("proTeamId") or 0))
            found = sleeper_for_name(player["fullName"], pos, team)
            return str(found) if found else None
        return None
    return pid


# ---- Shapes the app reads ---------------------------------------------------------------------------------------------

def _member_name(member: Mapping[str, Any]) -> str:
    full = f"{member.get('firstName') or ''} {member.get('lastName') or ''}".strip()
    return full or str(member.get("displayName") or "").strip()


def _team_name(team: Mapping[str, Any]) -> str:
    return str(team.get("name") or f"{team.get('location') or ''} {team.get('nickname') or ''}".strip()
               or team.get("abbrev") or f"Team {team.get('id')}").strip()


def teams(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """One row per ESPN team: roster id (ESPN team id), team name, owner name, owner member id."""
    members = {m.get("id"): m for m in raw.get("members") or []}
    out = []
    for t in raw.get("teams") or []:
        owner = t.get("primaryOwner") or (t.get("owners") or [None])[0]
        m = members.get(owner) or {}
        out.append({"roster_id": int(t["id"]), "team_name": _team_name(t), "owner_name": _member_name(m) or _team_name(t),
                    "owner_display_name": str(m.get("displayName") or "").strip(), "owner_id": owner,
                    "co_owners": [o for o in t.get("owners") or [] if o != owner]})
    return sorted(out, key=lambda r: r["roster_id"])


def users(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Sleeper's league/<id>/users: one per ESPN member who owns a team."""
    by_owner = {}
    for t in teams(raw):
        by_owner.setdefault(t["owner_id"], t)
    out = []
    for m in raw.get("members") or []:
        team = by_owner.get(m.get("id"))
        if not team:
            continue
        out.append({"user_id": m.get("id"), "display_name": str(m.get("displayName") or _member_name(m)),
                    "username": str(m.get("displayName") or ""), "avatar": None,
                    "is_owner": bool(m.get("isLeagueManager")), "metadata": {"team_name": team["team_name"]}})
    return out


def playoff_rules(raw: Mapping[str, Any]) -> dict[str, int]:
    sched = ((raw.get("settings") or {}).get("scheduleSettings") or {})
    regular = int(sched.get("matchupPeriodCount") or 0)
    return {"playoff_week_start": regular + 1 if regular else 15, "playoff_teams": int(sched.get("playoffTeamCount") or 4),
            "playoff_round_weeks": int(sched.get("playoffMatchupPeriodLength") or 1)}


def league(raw: Mapping[str, Any], source: str) -> dict[str, Any]:
    """Sleeper's league/<id>."""
    s = raw.get("settings") or {}
    status = raw.get("status") or {}
    rules, _ = scoring_rules((s.get("scoringSettings") or {}).get("scoringItems") or [])
    slots = (s.get("rosterSettings") or {}).get("lineupSlotCounts") or {}
    pr = playoff_rules(raw)
    latest = int(status.get("latestScoringPeriod") or raw.get("scoringPeriodId") or 0)
    return {
        "league_id": source, "name": s.get("name") or "ESPN league", "season": str(raw.get("seasonId") or ""),
        "sport": "nfl", "status": "complete" if status.get("isExpired") else "in_season", "avatar": None,
        "previous_league_id": previous_source(raw, source), "total_rosters": int(s.get("size") or len(raw.get("teams") or [])),
        "roster_positions": roster_positions(slots), "scoring_settings": rules,
        "settings": {"playoff_week_start": pr["playoff_week_start"], "playoff_teams": pr["playoff_teams"],
                     "playoff_round_type": 0 if pr["playoff_round_weeks"] <= 1 else 2,
                     "num_teams": int(s.get("size") or 0), "reserve_slots": int(slots.get(str(IR), slots.get(IR, 0)) or 0),
                     "taxi_slots": 0, "leg": latest, "last_scored_leg": max(0, latest - 1),
                     "waiver_budget": int(((s.get("acquisitionSettings") or {}).get("acquisitionBudget")) or 0)},
        "source": "espn",
    }


def _starters(entries: list[Mapping[str, Any]], positions: list[str], pid: Callable[[Mapping[str, Any]], str | None]) -> list[str]:
    """Starters in roster_positions order (empty slots "0"), from each entry's lineupSlotId."""
    pool: dict[str, list[str]] = {}
    for e in entries:
        slot = int(e.get("lineupSlotId") if e.get("lineupSlotId") is not None else BENCH)
        if slot in SLOT:
            p = pid(e)
            if p:
                pool.setdefault(SLOT[slot], []).append(p)
    return [pool[pos].pop(0) if pool.get(pos) else "0" for pos in positions if pos != "BN"]


def rosters(raw: Mapping[str, Any], pid: Callable[[Mapping[str, Any]], str | None]) -> list[dict[str, Any]]:
    """Sleeper's league/<id>/rosters, from the mTeam + mRoster views."""
    positions = roster_positions(((raw.get("settings") or {}).get("rosterSettings") or {}).get("lineupSlotCounts") or {})
    by_id = {t["roster_id"]: t for t in teams(raw)}
    out = []
    for t in raw.get("teams") or []:
        rid = int(t["id"])
        entries = ((t.get("roster") or {}).get("entries") or [])
        players, reserve = [], []
        for e in entries:
            p = pid(e)
            if not p:
                continue
            players.append(p)
            if int(e.get("lineupSlotId") or 0) == IR:
                reserve.append(p)
        rec = ((t.get("record") or {}).get("overall") or {})
        pf, pa = float(rec.get("pointsFor") or t.get("points") or 0), float(rec.get("pointsAgainst") or 0)
        spent = int(((t.get("transactionCounter") or {}).get("acquisitionBudgetSpent")) or 0)
        out.append({
            "roster_id": rid, "owner_id": by_id[rid]["owner_id"], "co_owners": by_id[rid]["co_owners"] or None,
            "league_id": None, "players": players, "starters": _starters(entries, positions, pid),
            "reserve": reserve, "taxi": [],
            "settings": {"wins": int(rec.get("wins") or 0), "losses": int(rec.get("losses") or 0),
                         "ties": int(rec.get("ties") or 0), "fpts": int(pf), "fpts_decimal": int(round((pf % 1) * 100)),
                         "fpts_against": int(pa), "fpts_against_decimal": int(round((pa % 1) * 100)),
                         "waiver_budget_used": spent, "waiver_position": int(t.get("waiverRank") or 0)},
        })
    return sorted(out, key=lambda r: r["roster_id"])


def _week_of(game: Mapping[str, Any], raw: Mapping[str, Any]) -> list[int]:
    """The NFL weeks (scoring periods) one ESPN matchup period covers."""
    periods = (((raw.get("settings") or {}).get("scheduleSettings") or {}).get("matchupPeriods") or {})
    mp = game.get("matchupPeriodId")
    return [int(w) for w in periods.get(str(mp), [mp])] if mp is not None else []


def matchups(raw: Mapping[str, Any], week: int, pid: Callable[[Mapping[str, Any]], str | None],
             positions: list[str] | None = None) -> list[dict[str, Any]]:
    """Sleeper's league/<id>/matchups/<week>, from the mMatchupScore + mBoxscore views read for that scoring period.

    Points are ESPN's own (the app rescoring every week with our engine replaces them, as it does Sleeper's). Each
    team's starters, bench and per-player points come from rosterForCurrentScoringPeriod. A team with no game that
    week (a playoff bye) still gets a row, with no matchup id, like Sleeper.
    """
    positions = positions if positions is not None else roster_positions(
        ((raw.get("settings") or {}).get("rosterSettings") or {}).get("lineupSlotCounts") or {})
    rows: dict[int, dict[str, Any]] = {}
    matchup_id = 0
    for game in raw.get("schedule") or []:
        if week not in _week_of(game, raw):
            continue
        sides = [game.get(k) for k in ("home", "away") if game.get(k)]
        if len(sides) == 2:
            matchup_id += 1
        for side in sides:
            rid = int(side["teamId"])
            entries = ((side.get("rosterForCurrentScoringPeriod") or {}).get("entries") or [])
            players, points = [], {}
            for e in entries:
                p = pid(e)
                if not p:
                    continue
                players.append(p)
                points[p] = round(float(((e.get("playerPoolEntry") or {}).get("appliedStatTotal")) or 0), 2)
            starters = _starters(entries, positions, pid)
            total = (side.get("pointsByScoringPeriod") or {}).get(str(week))
            if total is None:
                total = side.get("totalPoints") if len(_week_of(game, raw)) == 1 else sum(points.get(s, 0) for s in starters)
            rows[rid] = {"roster_id": rid, "matchup_id": matchup_id if len(sides) == 2 else None,
                         "points": round(float(total or 0), 2), "custom_points": None,
                         "starters": starters, "starters_points": [points.get(s, 0.0) for s in starters],
                         "players": players, "players_points": points}
    for t in raw.get("teams") or []:
        rid = int(t["id"])
        rows.setdefault(rid, {"roster_id": rid, "matchup_id": None, "points": 0.0, "custom_points": None,
                              "starters": [], "starters_points": [], "players": [], "players_points": {}})
    return [rows[k] for k in sorted(rows)]


def player_lines(raw: Mapping[str, Any], week: int, pid: Callable[[Mapping[str, Any]], str | None]
                 ) -> dict[str, dict[str, Any]]:
    """Every rostered player's ESPN stat line for one week, in our keys: {player id: {stats, pos, espn_points}}.
    Used only to check that our engine with the imported rules scores what ESPN scores (scripts/espn_league_check.py)."""
    out: dict[str, dict[str, Any]] = {}
    for game in raw.get("schedule") or []:
        if week not in _week_of(game, raw):
            continue
        for side in (game.get("home"), game.get("away")):
            for e in (((side or {}).get("rosterForCurrentScoringPeriod") or {}).get("entries") or []):
                p = pid(e)
                player = ((e.get("playerPoolEntry") or {}).get("player") or {})
                actual = [st for st in player.get("stats") or []
                          if st.get("statSourceId") == 0 and int(st.get("scoringPeriodId") or -1) == week]
                if not p or not actual:
                    continue
                pos = POSITION.get(int(player.get("defaultPositionId") or 0))
                raw_stats = actual[0].get("stats") or {}
                out[p] = {"pos": pos, "stats": stat_line(raw_stats, pos), "raw": {int(k): v for k, v in raw_stats.items()},
                          "espn_points": round(float(actual[0].get("appliedTotal") or 0), 2)}
    return out


# ---- History: earlier seasons, moves, drafts, final places ------------------------------------------------------------

def previous_source(raw: Mapping[str, Any], source: str) -> str | None:
    """Last season's source id, when ESPN lists that season for this league (Sleeper's previous_league_id)."""
    try:
        league_id, season = parse_source_id(source)
    except ValueError:
        return None
    earlier = {int(s) for s in ((raw.get("status") or {}).get("previousSeasons") or []) if str(s).isdigit()}
    return source_id(league_id, season - 1) if season - 1 in earlier else None


_MOVE_TYPE = {"FREEAGENT": "free_agent", "WAIVER": "waiver", "ROSTER": "free_agent"}


def transactions(raw: Mapping[str, Any], week: int, pid: Callable[[Mapping[str, Any]], str | None]) -> list[dict[str, Any]]:
    """Sleeper's league/<id>/transactions/<week>, from ESPN's mTransactions2 view read for that scoring period.

    Adds, drops and waiver claims carry over completely. Lineup-only moves are left out. A trade carries over when ESPN
    shows what moved (the accepted proposal's items); ESPN's public list often shows only "trade accepted" with no
    players, and those are left out rather than guessed.
    """
    txs = [t for t in raw.get("transactions") or [] if int(t.get("scoringPeriodId") or 0) == int(week)]
    by_id = {t.get("id"): t for t in raw.get("transactions") or []}
    out = []
    for t in txs:
        if t.get("status") != "EXECUTED":
            continue
        kind = str(t.get("type") or "")
        when = int(t.get("processDate") or t.get("proposedDate") or 0)
        base = {"transaction_id": f"espn-{t.get('id')}", "status": "complete", "leg": int(week), "created": when,
                "status_updated": when, "draft_picks": [], "waiver_budget": [], "metadata": None}
        if kind == "TRADE_ACCEPT":
            items = [i for i in t.get("items") or [] if i.get("type") == "TRADE"]
            if not items:
                proposal = by_id.get(t.get("relatedTransactionId")) or {}
                items = [i for i in proposal.get("items") or [] if i.get("type") == "TRADE"]
            adds, drops, teams_in = {}, {}, set()
            for i in items:
                p = pid(i)
                if not p:
                    continue
                adds[p], drops[p] = int(i["toTeamId"]), int(i["fromTeamId"])
                teams_in |= {int(i["toTeamId"]), int(i["fromTeamId"])}
            if adds:
                out.append({**base, "type": "trade", "adds": adds, "drops": drops, "roster_ids": sorted(teams_in),
                            "settings": None})
            continue
        if kind not in _MOVE_TYPE:
            continue
        adds = {p: int(i["toTeamId"]) for i in t.get("items") or [] if i.get("type") == "ADD" and (p := pid(i))}
        drops = {p: int(i["fromTeamId"]) for i in t.get("items") or [] if i.get("type") == "DROP" and (p := pid(i))}
        if not adds and not drops:
            continue  # lineup moves only
        bid = t.get("bidAmount") if kind == "WAIVER" else None
        out.append({**base, "type": _MOVE_TYPE[kind], "adds": adds or None, "drops": drops or None,
                    "roster_ids": sorted(set(adds.values()) | set(drops.values())),
                    "settings": {"waiver_bid": bid} if bid is not None else None})
    return out


def drafts(raw: Mapping[str, Any], source: str) -> list[dict[str, Any]]:
    """Sleeper's league/<id>/drafts: the season's one ESPN draft (draft id = the season's source id)."""
    d = raw.get("draftDetail") or {}
    picks = d.get("picks") or []
    if not d.get("drafted") and not picks:
        return []
    kind = str((((raw.get("settings") or {}).get("draftSettings") or {}).get("type")) or "SNAKE").lower()
    first_round = {int(p.get("roundPickNumber") or 0): int(p.get("teamId") or 0) for p in picks if int(p.get("roundId") or 0) == 1}
    return [{"draft_id": source, "league_id": source, "season": str(raw.get("seasonId") or ""), "type": kind,
             "status": "complete" if d.get("drafted") else "drafting", "start_time": d.get("completeDate"),
             "slot_to_roster_id": {str(k): v for k, v in sorted(first_round.items()) if k},
             "settings": {"rounds": max((int(p.get("roundId") or 0) for p in picks), default=0)}, "metadata": {}}]


def draft_picks(raw: Mapping[str, Any], pid: Callable[[Mapping[str, Any]], str | None]) -> list[dict[str, Any]]:
    """Sleeper's draft/<id>/picks."""
    out = []
    for p in (raw.get("draftDetail") or {}).get("picks") or []:
        amount = p.get("bidAmount")
        out.append({"player_id": pid(p), "round": int(p.get("roundId") or 0), "draft_slot": int(p.get("roundPickNumber") or 0),
                    "pick_no": int(p.get("overallPickNumber") or 0), "roster_id": int(p.get("teamId") or 0),
                    "is_keeper": bool(p.get("keeper")),
                    "metadata": {"amount": str(amount)} if amount else {}})
    return sorted(out, key=lambda x: x["pick_no"])


def winners_bracket(raw: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Sleeper's league/<id>/winners_bracket, enough for final places: once ESPN has final ranks, the playoff teams are
    paired by finish (1st beat 2nd for the title, 3rd beat 4th, ...). Empty while the season is still going."""
    rank = {}
    for t in raw.get("teams") or []:
        r = int(t.get("rankCalculatedFinal") or t.get("rankFinal") or 0)
        if r:
            rank[r] = int(t["id"])
    playoff = int((((raw.get("settings") or {}).get("scheduleSettings") or {}).get("playoffTeamCount")) or 0) or len(rank)
    out = []
    for place in range(1, playoff + 1, 2):
        w, l = rank.get(place), rank.get(place + 1)
        if w and l:
            out.append({"r": 0, "m": len(out) + 1, "t1": w, "t2": l, "w": w, "l": l, "p": place})
    if not out or out[0]["p"] != 1:
        return []
    final_round = max(1, (playoff - 1).bit_length())
    for g in out:
        g["r"] = final_round
    return out
