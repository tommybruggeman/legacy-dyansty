"""Every contract's future under THIS league's rules: through which season a player is signed, whether he has a rookie
option left (and its price), and each team's roster and cap for the coming seasons. No model call.

The GM used to see only "years left", so a question like "what does Mekel's roster look like next year" made it guess.
Here the league's own rules are applied to our own data once, for the pack and for query_league_data:

- signed_thru = this season + years left - 1. Rookie deals use the app's real end year (each taxi season adds one,
  read_rookie_deals_authenticated), the same figure the Teams and player pages show.
- A rookie deal that ends with its one-time team option not yet used can be kept for the option salary for the
  league's option years (rookie_option_years in Settings); otherwise the player hits free agency at rollover.
- Committed cap for a later season = salaries of players signed through it + that season's dead cap and traded cap
  rows. Salaries are flat across a contract here, so this season's salary is next season's.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping

SEASONS_AHEAD = 3


def _f(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _i(v: Any) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def _t(v: Any) -> str:
    return "" if v is None else str(v).strip()


def no_contract(row: Mapping[str, Any]) -> bool:
    from league_ai.sleeper_roster import is_no_contract

    return bool(row.get("no_contract")) or is_no_contract(row)


def annotate(state: Mapping[str, Any], deals: Mapping[str, Mapping[str, Any]] | None, season: int, option_years: int = 1) -> dict[str, Any]:
    """A copy of the team state whose roster rows also carry signed_thru, option_salary/option_years (rookie option
    still available) and next_season (what happens to him at the next rollover). Nothing else is changed."""
    deals = deals or {}
    roster = []
    for raw in state.get("roster") or []:
        r = dict(raw)
        if no_contract(r):
            r["signed_thru"] = None
            r["next_season"] = "no contract in the app"
            roster.append(r)
            continue
        years = max(_i(r.get("contract_years_left")), 1)
        thru = season + years - 1
        deal = deals.get(_t(r.get("sleeper_player_id"))) or {}
        if deal.get("rookie_deal"):
            end = deal.get("expected_end")
            if end is not None and int(end) > thru:
                thru = int(end)   # taxi seasons extend the rookie deal
            if not deal.get("option_consumed") and _f(deal.get("option_salary")) > 0:
                r["option_salary"] = _f(deal.get("option_salary"))
                r["option_years"] = max(int(option_years or 1), 1)
            r["rookie_deal"] = True
        r["signed_thru"] = thru
        if thru > season:
            r["next_season"] = "under contract"
        elif r.get("option_salary"):
            r["next_season"] = f"rookie option: keep for ${r['option_salary']:g} a season for {r['option_years']} more, or let him walk"
        else:
            r["next_season"] = "contract ends: free agent at rollover"
        roster.append(r)
    return {**state, "roster": roster}


def _adjustment_amount(row: Mapping[str, Any]) -> float:
    """What a cap adjustment row costs its team (traded-away cap is positive, cap received negative, dead cap positive)."""
    return _f(row.get("amount"))


def team_seasons(state: Mapping[str, Any], season: int, salary_cap: float, ahead: int = SEASONS_AHEAD) -> list[dict[str, Any]]:
    """One row per team per season (this season and the next `ahead`): who is signed, committed salary, dead/traded cap,
    room, and the rookie options that come due before that season. Needs annotate()'d state."""
    from services.team_roster_state import state_cap_adjustments

    teams: dict[str, dict[str, Any]] = {}
    for r in state.get("roster") or []:
        tid = _t(r.get("league_team_id"))
        if tid:
            teams.setdefault(tid, {"owner": _t(r.get("owner_name")), "team_name": _t(r.get("team_name")), "rows": []})["rows"].append(r)
    try:
        adjustments = state_cap_adjustments(state)
    except Exception:
        adjustments = list(state.get("cap_adjustments") or [])
    out = []
    for tid, team in teams.items():
        for s in range(season, season + ahead + 1):
            signed = [r for r in team["rows"] if r.get("signed_thru") and int(r["signed_thru"]) >= s]
            due = [r for r in team["rows"] if r.get("option_salary") and r.get("signed_thru") and int(r["signed_thru"]) == s - 1]
            committed = sum(_f(r.get("contract_cap_hit") or r.get("salary") or r.get("cap_hit")) for r in signed)
            adj = sum(_adjustment_amount(a) for a in adjustments if _t(a.get("league_team_id")) == tid and _i(a.get("season")) == s)
            out.append({
                "owner": team["owner"], "team_name": team["team_name"], "season": s,
                "players_signed": len(signed),
                "committed_salary": round(committed, 2),
                "dead_and_traded_cap": round(adj, 2),
                "cap_room": round(float(salary_cap) - committed - adj, 2),
                "options_due": ", ".join(f"{_t(r.get('player_name'))} (${_f(r.get('option_salary')):g})" for r in due),
                "options_cost": round(sum(_f(r.get("option_salary")) for r in due), 2),
            })
    return out


def contract_rows(state: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Flat contract rows for query_league_data (annotate()'d state)."""
    out = []
    for r in state.get("roster") or []:
        out.append({
            "owner": _t(r.get("owner_name")), "team_name": _t(r.get("team_name")),
            "player": _t(r.get("player_name")), "sleeper_id": _t(r.get("sleeper_player_id")), "position": _t(r.get("pos")),
            "salary": None if no_contract(r) else _f(r.get("contract_cap_hit") or r.get("cap_hit")),
            "cap_hit_this_season": None if no_contract(r) else _f(r.get("cap_hit")),
            "years_left": None if no_contract(r) else _i(r.get("contract_years_left")),
            "signed_thru": r.get("signed_thru"),
            "designation": _t(r.get("roster_designation")) or "active",
            "rookie_deal": bool(r.get("rookie_deal") or r.get("is_rookie")),
            "option_salary": r.get("option_salary"),
            "option_years": r.get("option_years"),
            "next_season": r.get("next_season"),
            "contract_type": _t(r.get("contract_type") or r.get("initial_acquisition_type")),
        })
    return out


def pack_lines(state: Mapping[str, Any], season: int, salary_cap: float, team_ids: Iterable[str] | None = None) -> dict[str, str]:
    """league_team_id -> one line on next season for the pack."""
    rows = [r for r in team_seasons(state, season, salary_cap, ahead=1) if r["season"] == season + 1]
    by_owner = {r["owner"]: r for r in rows}
    out = {}
    for r in state.get("roster") or []:
        tid, owner = _t(r.get("league_team_id")), _t(r.get("owner_name"))
        if tid in out or owner not in by_owner:
            continue
        t = by_owner[owner]
        line = (f"{season + 1} before any moves: {t['players_signed']} players signed, ${t['committed_salary']:g} committed"
                + (f" + ${t['dead_and_traded_cap']:g} dead/traded cap" if t["dead_and_traded_cap"] else "")
                + f", ${t['cap_room']:g} room")
        if t["options_due"]:
            line += f"; rookie options to decide: {t['options_due']}"
        out[tid] = line + "."
    return out
