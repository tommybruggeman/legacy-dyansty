"""Second opinions on Sleeper's weekly projection, from free public sources.

- ESPN: ESPN's own weekly projected stat line (the fantasy API keeps every week's projection for past seasons too).
- Opportunity: nflverse/ffverse expected fantasy points (what a player's targets, carries and their field spots were
  worth on average), averaged over the player's previous games this season. Only games already played count.

Each source is turned into a ratio against Sleeper's own line, both scored the same simple PPR way, so the blend
keeps everything our league scoring adds (first downs, bonuses) from the Sleeper line and only takes the other
source's view of how good the player's week will be:

    blended = sleeper_league_points * (1 - w + w * other_ppr / sleeper_ppr)

The grader (league_ai.start_sit_grade, check projection_blend) decides whether any of this beats Sleeper alone.
"""
from __future__ import annotations

import json
from typing import Any, Mapping

ESPN_URL = "https://lm-api-reads.fantasy.espn.com/apis/v3/games/ffl/seasons/{season}/segments/0/leaguedefaults/3"
OPPORTUNITY_URL = "https://github.com/ffverse/ffopportunity/releases/download/latest-data/ep_weekly_{season}.csv"
ESPN_SLOTS = [0, 2, 4, 6, 17]   # QB, RB, WR, TE, K

# ESPN stat id -> Sleeper stat key
ESPN_STATS = {
    "0": "pass_att", "1": "pass_cmp", "3": "pass_yd", "4": "pass_td", "19": "pass_2pt", "20": "pass_int",
    "23": "rush_att", "24": "rush_yd", "25": "rush_td", "26": "rush_2pt",
    "42": "rec_yd", "43": "rec_td", "44": "rec_2pt", "53": "rec", "58": "rec_tgt", "72": "fum_lost",
}
PPR = {"pass_yd": 0.04, "pass_td": 4, "pass_int": -2, "pass_2pt": 2, "rush_yd": 0.1, "rush_td": 6, "rush_2pt": 2,
       "rec": 1, "rec_yd": 0.1, "rec_td": 6, "rec_2pt": 2, "fum_lost": -2}
MIN_PPR = 2.0          # below this a ratio is noise
RATIO_CAP = (0.5, 1.6)  # one source can't more than halve or add 60% to Sleeper's number


def ppr(stats: Mapping[str, Any] | None) -> float:
    total = 0.0
    for k, w in PPR.items():
        try:
            total += float((stats or {}).get(k) or 0) * w
        except (TypeError, ValueError):
            continue
    return total


def espn_lines(payload: Any, season: int, week: int, sleeper_for_espn) -> dict[str, dict[str, float]]:
    """ESPN kona_player_info response -> sleeper id -> projected stat line (Sleeper keys)."""
    out: dict[str, dict[str, float]] = {}
    for row in (payload or {}).get("players") or []:
        player = row.get("player") or {}
        sid = sleeper_for_espn(player.get("id"))
        if not sid:
            continue
        for st in player.get("stats") or []:
            if (st.get("statSourceId") == 1 and st.get("statSplitTypeId") == 1 and int(st.get("seasonId") or 0) == season
                    and int(st.get("scoringPeriodId") or 0) == week):
                line: dict[str, float] = {}
                for k, v in (st.get("stats") or {}).items():
                    key = ESPN_STATS.get(str(k))
                    if key and key not in line:
                        line[key] = float(v or 0)
                out[str(sid)] = line
                break
    return out


def espn_week(season: int, week: int, sleeper_for_espn) -> dict[str, dict[str, float]]:
    """Empty on any failure."""
    import requests

    flt = {"players": {"filterSlotIds": {"value": ESPN_SLOTS}, "filterStatsForSourceIds": {"value": [1]},
                       "filterStatsForScoringPeriodIds": {"value": [week]}, "limit": 1500,
                       "sortPercOwned": {"sortPriority": 1, "sortAsc": False}}}
    try:
        resp = requests.get(ESPN_URL.format(season=season), params={"scoringPeriodId": week, "view": "kona_player_info"},
                            headers={"X-Fantasy-Filter": json.dumps(flt), "Accept": "application/json"}, timeout=60)
        resp.raise_for_status()
        return espn_lines(resp.json(), season, week, sleeper_for_espn)
    except Exception:
        return {}


def opportunity_table(rows: list[Mapping[str, Any]], sleeper_for_gsis) -> dict[str, list[tuple[int, float]]]:
    """ffopportunity weekly rows -> sleeper id -> [(week, expected fantasy points)] in week order."""
    out: dict[str, list[tuple[int, float]]] = {}
    for r in rows:
        sid = sleeper_for_gsis(r.get("player_id"))
        try:
            week, xfp = int(r.get("week") or 0), float(r.get("total_fantasy_points_exp") or 0)
        except (TypeError, ValueError):
            continue
        if sid and week:
            out.setdefault(str(sid), []).append((week, xfp))
    for v in out.values():
        v.sort()
    return out


def opportunity_before(table: Mapping[str, list[tuple[int, float]]], pid: str, week: int, last: int = 4) -> float | None:
    """Average expected PPR points over the player's last `last` games before `week` (None with under 2 games)."""
    games = [x for w, x in table.get(str(pid)) or [] if w < week][-last:]
    return sum(games) / len(games) if len(games) >= 2 else None


def ratio(other_ppr: float | None, sleeper_ppr: float) -> float | None:
    if other_ppr is None or sleeper_ppr < MIN_PPR:
        return None
    lo, hi = RATIO_CAP
    return min(hi, max(lo, other_ppr / sleeper_ppr))


def blend(points: float, ratios: list[tuple[float | None, float]]) -> float:
    """points * (1 - sum w + sum w * ratio), skipping sources with no ratio for this player."""
    adj, used = 0.0, 0.0
    for r, w in ratios:
        if r is None:
            continue
        adj += w * r
        used += w
    return points * (1 - used + adj)
