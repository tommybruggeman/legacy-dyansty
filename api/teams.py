"""Team pages for the app: every team's roster, contracts, picks and activity.

Contracts, cap and picks come from the same authenticated read the website's
Teams page uses (read_canonical_team_state_authenticated), so the numbers match
the website. Lineups and points come from Sleeper.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Iterable

from api import sleeper
from services.team_roster_state import (
    calculate_team_financials,
    load_team_state,
    roster_designation,
    state_cap_adjustments,
)

DEFAULT_CAP = 225.0
CAP_YEARS = 4
LINEUP_SLOTS = {"QB", "RB", "WR", "TE", "K", "DEF", "FLEX", "SUPER_FLEX", "REC_FLEX", "WRRB_FLEX"}


def _f(value: Any) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def _text(value: Any) -> str:
    return str(value or "").strip()


def salary_cap(client: Any, league_id: str) -> float:
    try:
        rows = client.table("league_rules").select("salary_cap").eq("league_id", league_id).limit(1).execute().data or []
    except Exception:
        rows = []
    return _f((rows[0] if rows else {}).get("salary_cap")) or DEFAULT_CAP


def league_teams(client: Any, league_id: str) -> list[dict[str, Any]]:
    rows = (
        client.table("league_teams")
        .select("id,owner_name,team_name,sleeper_roster_id")
        .eq("league_id", league_id)
        .execute()
        .data
        or []
    )
    teams = []
    for row in rows:
        try:
            roster_id = int(row.get("sleeper_roster_id"))
        except (TypeError, ValueError):
            roster_id = None
        owner = _text(row.get("owner_name"))
        if not owner or owner.lower() == "none":
            continue
        teams.append({
            "team_id": str(row["id"]),
            "owner_name": owner,
            "team_name": _text(row.get("team_name")) or owner,
            "roster_id": roster_id,
        })
    return teams


def team_leans(client: Any, league_id: str) -> dict[str, str]:
    """Contending / middle / rebuilding, from the trade engine's owner profiles."""
    try:
        rows = client.table("league_ai_owner_trade_styles").select("owner_name,lean").eq("league_id", league_id).execute().data or []
    except Exception:
        rows = []
    return {_text(r.get("owner_name")).casefold(): r.get("lean") for r in rows if r.get("lean")}


def seasons_state(client: Any, league_id: str, season: int) -> list[dict[str, Any]]:
    """League-wide team state for this season and the next three (for cap by year)."""
    def later(year: int) -> dict[str, Any]:
        try:
            return load_team_state(client, league_id, year)
        except Exception:
            return {"season": year, "roster": [], "dead_cap": [], "cap_adjustments": []}

    # The three seasons are separate database calls, so they run side by side.
    with ThreadPoolExecutor(max_workers=CAP_YEARS) as pool:
        future = [pool.submit(later, year) for year in range(season + 1, season + CAP_YEARS)]
        states = [load_team_state(client, league_id, season)]
        return states + [f.result() for f in future]


def cap_by_year(states: list[dict[str, Any]], cap: float, team_id: str) -> list[dict[str, Any]]:
    out = []
    for state in states:
        money = calculate_team_financials(
            state.get("roster", []),
            state_cap_adjustments({"dead_cap": state.get("dead_cap", []), "cap_adjustments": state.get("cap_adjustments", [])}),
            salary_cap=cap,
            league_team_id=team_id,
        )
        out.append({
            "season": int(state["season"]),
            "used": _f(money["cap_used"]),
            "space": _f(money["cap_space"]),
            "dead_cap": _f(money["dead_cap"]),
        })
    return out


def player_info(client: Any, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
    ids = sorted({_text(i) for i in ids if _text(i)})
    info: dict[str, dict[str, Any]] = {}
    for start in range(0, len(ids), 200):
        try:
            rows = (
                client.table("nfl_players")
                .select("sleeper_id,full_name,position,team,age,injury_status,injury_body_part,active,status")
                .in_("sleeper_id", ids[start:start + 200])
                .execute()
                .data
                or []
            )
        except Exception:
            rows = []
        for row in rows:
            info[str(row["sleeper_id"])] = row
    return info


def player_ppg(sleeper_id: str, weeks: int) -> dict[str, float]:
    """Average fantasy points per game in this league's scoring, from Sleeper.

    Weeks a player scored exactly zero (bye, inactive) don't count as games.
    """
    totals: dict[str, list[float]] = {}
    for week in range(1, weeks + 1):
        rows = sleeper.get(f"league/{sleeper_id}/matchups/{week}", ttl=86400) or []
        for row in rows:
            for pid, pts in (row.get("players_points") or {}).items():
                if pts:
                    totals.setdefault(str(pid), []).append(float(pts))
    return {pid: round(sum(v) / len(v), 1) for pid, v in totals.items()}


def summaries(
    teams: list[dict[str, Any]],
    states: list[dict[str, Any]],
    cap: float,
    standings_rows: list[dict[str, Any]],
    leans: dict[str, str],
) -> list[dict[str, Any]]:
    """One line per team for the Teams list and the league cap page, in standings order."""
    by_roster = {row["roster_id"]: row for row in standings_rows}
    out = []
    for team in teams:
        stand = by_roster.get(team["roster_id"], {})
        years = cap_by_year(states, cap, team["team_id"])
        out.append({
            **team,
            "rank": stand.get("rank"),
            "wins": stand.get("wins", 0),
            "losses": stand.get("losses", 0),
            "ties": stand.get("ties", 0),
            "standing_points": stand.get("standing_points", 0),
            "is_me": bool(stand.get("is_me")),
            "lean": leans.get(team["owner_name"].casefold()),
            "cap_space": years[0]["space"],
            "cap_by_year": years,
        })
    out.sort(key=lambda t: (t["rank"] is None, t["rank"] or 0, t["owner_name"]))
    return out


def _sleeper_roster(sleeper_id: str, roster_id: int | None) -> dict[str, Any]:
    if roster_id is None:
        return {}
    rosters = sleeper.get(f"league/{sleeper_id}/rosters") or []
    return next((r for r in rosters if r.get("roster_id") == roster_id), {})


EMPTY_SLOT = {
    "player_id": "", "name": "Empty", "pos": "", "nfl_team": "", "injury": None, "salary": 0.0, "contract_salary": 0.0,
    "years_left": 0, "designation": None, "is_rookie": False, "ppg": None, "no_contract": True, "empty": True,
}


def roster_rows(
    state: dict[str, Any],
    team_id: str,
    lineup: dict[str, Any],
    slots: list[str],
    info: dict[str, dict[str, Any]],
    ppg: dict[str, float],
) -> dict[str, Any]:
    """Starters in lineup order, then bench, plus the taxi and IR players."""
    contracts = {}
    for row in state.get("roster", []):
        if _text(row.get("league_team_id")) != team_id:
            continue
        pid = _text(row.get("sleeper_player_id"))
        meta = info.get(pid, {})
        contracts[pid] = {
            "player_id": pid,
            "name": _text(row.get("player_name")) or _text(meta.get("full_name")) or pid,
            "pos": _text(row.get("pos")) or _text(meta.get("position")),
            "nfl_team": _text(meta.get("team")) or "FA",
            "injury": _text(meta.get("injury_status")) or None,
            "salary": _f(row.get("cap_hit")),
            "contract_salary": _f(row.get("contract_cap_hit") or row.get("cap_hit")),
            "years_left": int(row.get("contract_years_left") or 0),
            # Every season on the deal (main._add_contract_lengths); falls back to the years left.
            "total_years": max(int(row.get("contract_total_years") or 0), int(row.get("contract_years_left") or 0)),
            "designation": roster_designation(row),
            "is_rookie": bool(row.get("is_rookie")),
            "ppg": ppg.get(pid),
        }

    # IR's cap break (ours: half) is booked as its own ir_adjustment, so the IR card would show the full salary;
    # show what he really counts against the cap, the same way Taxi already does (Tommy, 2026-11-17).
    for adj in state.get("cap_adjustments") or []:
        player = contracts.get(_text(adj.get("sleeper_player_id"))) or next(
            (c for c in contracts.values() if c["designation"] == "ir" and _text(adj.get("player_name")).casefold() == c["name"].casefold()), None)
        if (adj.get("adjustment_type") == "ir_adjustment" and player and player["designation"] == "ir"
                and _text(adj.get("league_team_id") or team_id) == team_id):
            player["salary"] = max(0.0, round(player["salary"] + _f(adj.get("amount")), 2))

    # On the Sleeper roster but no contract row yet (e.g. a fresh rookie pick): still his player.
    sleeper_taxi = {_text(p) for p in lineup.get("taxi") or []}
    sleeper_ir = {_text(p) for p in lineup.get("reserve") or []}
    for pid in [_text(p) for p in (lineup.get("players") or [])]:
        if not pid or pid in contracts:
            continue
        meta = info.get(pid, {})
        contracts[pid] = {
            "player_id": pid,
            "name": _text(meta.get("full_name")) or pid,
            "pos": _text(meta.get("position")),
            "nfl_team": _text(meta.get("team")) or "FA",
            "injury": _text(meta.get("injury_status")) or None,
            "salary": 0.0,
            "contract_salary": 0.0,
            "years_left": 0,
            "designation": "taxi" if pid in sleeper_taxi else "ir" if pid in sleeper_ir else None,
            "is_rookie": meta.get("years_exp") == 0,
            "ppg": ppg.get(pid),
            "no_contract": True,
        }

    starter_ids = [_text(p) for p in lineup.get("starters") or []]
    lineup_slots = [s for s in slots if s in LINEUP_SLOTS]
    starters = []
    for slot_label, pid in lineup.get("app_lineup") or []:  # set in the app: every slot shows, empty ones too
        player = contracts.get(pid or "")
        starters.append({**player, "slot": slot_label} if player else {**EMPTY_SLOT, "slot": slot_label})
    for index, pid in enumerate([] if "app_lineup" in lineup else starter_ids):
        player = contracts.get(pid)
        # The app's Taxi and IR designations win over a stale Sleeper lineup.
        if player and not player["designation"]:
            slot = lineup_slots[index] if index < len(lineup_slots) else player["pos"]
            starters.append({**player, "slot": "FLX" if "FLEX" in slot else slot})

    taken = {p["player_id"] for p in starters if p["player_id"]}
    others = [p for p in contracts.values() if p["player_id"] not in taken]
    taxi = [p for p in others if p["designation"] == "taxi"]
    ir = [p for p in others if p["designation"] == "ir"]
    order = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "K": 4}
    bench = sorted(
        (p for p in others if not p["designation"]),
        key=lambda p: (order.get(p["pos"], 9), -(p["ppg"] or 0), p["name"]),
    )
    return {"starters": starters, "bench": bench, "taxi": taxi, "ir": ir, "count": sum(1 for p in contracts.values() if not p.get("no_contract"))}


def week_lineup(
    roster: dict[str, Any],
    starter_ids: list[str],
    bench_ids: list[str],
    slots: list[str],
    info: dict[str, dict[str, Any]],
    ppg: dict[str, float],
) -> dict[str, Any]:
    """A finished week's lineup as it was actually started: that week's starters in slot order and that week's bench,
    using each player's current card when he's still here (contract, PPG) and a plain one when he has moved on.
    Taxi and IR stay as they are now."""
    known = {p["player_id"]: p for p in roster["starters"] + roster["bench"] + roster["taxi"] + roster["ir"] if p.get("player_id")}

    def card(pid: str) -> dict[str, Any]:
        if pid in known:  # today's injury tag doesn't belong on an old week
            return {**known[pid], "injury": None}
        meta = info.get(pid, {})
        return {
            "player_id": pid, "name": _text(meta.get("full_name")) or pid, "pos": _text(meta.get("position")),
            "nfl_team": _text(meta.get("team")) or "FA", "injury": None, "salary": 0.0, "contract_salary": 0.0,
            "years_left": 0, "designation": None, "is_rookie": False, "ppg": ppg.get(pid), "no_contract": True, "gone": True,
        }

    lineup_slots = [s for s in slots if s in LINEUP_SLOTS]
    starters = []
    for index, pid in enumerate(starter_ids):
        slot = lineup_slots[index] if index < len(lineup_slots) else ""
        slot = "FLX" if "FLEX" in slot else slot
        if not pid or pid == "0":
            starters.append({**EMPTY_SLOT, "slot": slot})
            continue
        # A taxi or IR tag from today doesn't apply to a week he started.
        starters.append({**card(pid), "slot": slot or known.get(pid, {}).get("pos", ""), "designation": None})
    taken = {p["player_id"] for p in starters if p.get("player_id")}
    order = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "K": 4}
    bench = sorted((card(pid) for pid in dict.fromkeys(bench_ids) if pid and pid not in taken),
                   key=lambda p: (order.get(p["pos"], 9), -(p["ppg"] or 0), p["name"]))
    for p in bench:
        p["designation"] = None
    return {**roster, "starters": starters, "bench": bench}


def scored_lineup(roster: dict[str, Any], starter_ids: list[str], slots: list[str]) -> dict[str, Any]:
    """This week's lineup as it is being scored (the matchup's starters), when Sleeper's roster list of starters
    disagrees with it (Tommy, 2026-11-30: My Team showed Hampton while Golden was the one scoring). Same players and
    cards; only who starts, in which slot, and the bench change. Taxi and IR stay as they are."""
    pool = {p["player_id"]: p for p in roster["starters"] + roster["bench"] if p.get("player_id")}
    held = {p["player_id"]: p for p in roster["taxi"] + roster["ir"] if p.get("player_id")}
    lineup_slots = [s for s in slots if s in LINEUP_SLOTS]
    starters = []
    for index, pid in enumerate(starter_ids):
        slot = lineup_slots[index] if index < len(lineup_slots) else ""
        slot = "FLX" if "FLEX" in slot else slot
        player = (pool.get(pid) or held.get(pid)) if pid and pid != "0" else None
        starters.append({**player, "slot": slot or player["pos"]} if player else {**EMPTY_SLOT, "slot": slot})
    taken = {p["player_id"] for p in starters if p.get("player_id")}
    order = {"QB": 0, "RB": 1, "WR": 2, "TE": 3, "K": 4}
    bench = sorted((p for pid, p in pool.items() if pid not in taken),
                   key=lambda p: (order.get(p["pos"], 9), -(p["ppg"] or 0), p["name"]))
    return {**roster, "starters": starters, "bench": bench,
            "taxi": [p for p in roster["taxi"] if p["player_id"] not in taken], "ir": [p for p in roster["ir"] if p["player_id"] not in taken]}


def _dead_rows(state: dict[str, Any], team_id: str) -> list[dict[str, Any]]:
    return [
        r for r in state_cap_adjustments({"dead_cap": state.get("dead_cap", []), "cap_adjustments": state.get("cap_adjustments", [])})
        if _text(r.get("league_team_id")) == team_id
        and r.get("adjustment_type") in {"dropped_player_charge", "trade_retained_salary"}
    ]


def _dead_key(r: dict[str, Any]) -> tuple[str, str]:
    who = _text(r.get("player_id") or r.get("sleeper_player_id")) or _text(r.get("player_name")).casefold()
    return who, _text(r.get("adjustment_type"))


# A contract's value is points per game per cap dollar, graded against every
# contract in the league: the top third are bargains, the bottom third overpaid.
MIN_VALUE_SALARY = 1.0


def _per_dollar(ppg: float | None, salary: float) -> float | None:
    return None if ppg is None else round(ppg / max(salary, MIN_VALUE_SALARY), 2)


def league_value_cuts(state: dict[str, Any], ppg: dict[str, float]) -> tuple[float, float] | None:
    """PPG-per-dollar marks for the top and bottom thirds of the league's contracts."""
    values = sorted(
        v for r in state.get("roster", [])
        if (v := _per_dollar(ppg.get(_text(r.get("sleeper_player_id"))), _f(r.get("contract_cap_hit") or r.get("cap_hit")))) is not None
    )
    if len(values) < 6:
        return None
    return values[len(values) * 2 // 3], values[len(values) // 3]


def value_board(players: list[dict[str, Any]], cuts: tuple[float, float] | None, season: int) -> list[dict[str, Any]]:
    """Every contract, best value first; players without games yet go last."""
    out = []
    for p in players:
        value = _per_dollar(p.get("ppg"), p["contract_salary"])
        if value is None:
            grade = "stash" if p.get("designation") == "taxi" or p.get("is_rookie") else None
        elif cuts is None:
            grade = None
        else:
            grade = "bargain" if value >= cuts[0] else "overpaid" if value < cuts[1] else "fair"
        out.append({**p, "through": season + max(p["years_left"], 1) - 1, "per_dollar": value, "grade": grade})
    out.sort(key=lambda p: (p["per_dollar"] is None, -(p["per_dollar"] or 0), -p["contract_salary"]))
    return out


def contracts_view(players: list[dict[str, Any]], state: dict[str, Any], team_id: str, later: list[dict[str, Any]] | None = None,
                   cuts: tuple[float, float] | None = None) -> dict[str, Any]:
    """`later` is the team state for the seasons after this one, used to count how long each dead cap charge runs."""
    players = [p for p in players if not p.get("no_contract")]
    biggest = sorted(players, key=lambda p: -p["contract_salary"])[:8]
    season = int(state["season"])
    charged = [{_dead_key(r) for r in _dead_rows(s, team_id)} for s in later or []]
    dead = []
    for r in _dead_rows(state, team_id):
        years = 1
        for keys in charged:  # consecutive seasons still charged
            if _dead_key(r) not in keys:
                break
            years += 1
        dead.append({
            "player": _text(r.get("player_name")) or "Player", "amount": _f(r.get("amount")),
            # Lets the app open the drop or trade this charge came from on the Activity page.
            "player_id": _text(r.get("sleeper_player_id") or r.get("player_id")) or None,
            "source": "trade" if r.get("adjustment_type") == "trade_retained_salary" else "drop",
            "years_left": years, "through": season + years - 1,
            "more": bool(later) and years == len(later) + 1,  # still charged in the last season loaded
        })
    return {
        "biggest": [{**p, "through": season + max(p["years_left"], 1) - 1} for p in biggest],
        "all": value_board(players, cuts, season),
        "expiring": [p for p in players if p["years_left"] <= 1],
        "dead_cap": dead,
    }


def picks_view(state: dict[str, Any], team_id: str) -> dict[str, Any]:
    owned, traded_away = [], []
    for row in state.get("draft_picks", []):
        if _text(row.get("asset_status")) not in {"", "tradable", "active", "available", "owned"}:
            continue
        current = _text(row.get("current_owner_league_team_id"))
        original = _text(row.get("original_league_team_id"))
        pick = {
            "year": int(row.get("draft_year") or 0),
            "round": int(row.get("round_number") or 0),
            "original_owner": _text(row.get("original_owner_name")),
            "current_owner": _text(row.get("current_owner_name")),
            "own": current == original,
        }
        if current == team_id:
            owned.append(pick)
        elif original == team_id:
            traded_away.append(pick)
    key = lambda p: (p["year"], p["round"], p["original_owner"])  # noqa: E731
    return {"owned": sorted(owned, key=key), "traded_away": sorted(traded_away, key=key)}


def activity_view(state: dict[str, Any], team_id: str, limit: int = 25) -> list[dict[str, Any]]:
    rows = [r for r in state.get("activity", []) if _text(r.get("league_team_id")) == team_id]
    return [
        {
            "kind": "SIGN" if r.get("event_type") == "signed" else "CUT",
            "player": _text(r.get("player_name")) or "Player",
            "at": r.get("effective_at") or r.get("created_at"),
        }
        for r in rows[:limit]
    ]


def head_to_head(sleeper_id: str, weeks: int, me: int | None, them: int | None) -> dict[str, Any] | None:
    if me is None or them is None or me == them:
        return None
    wins = losses = ties = 0
    last = None
    for week in range(1, weeks + 1):
        rows = sleeper.get(f"league/{sleeper_id}/matchups/{week}", ttl=86400) or []
        mine = next((r for r in rows if r.get("roster_id") == me), None)
        if not mine or mine.get("matchup_id") is None:
            continue
        theirs = next((r for r in rows if r.get("roster_id") == them and r.get("matchup_id") == mine["matchup_id"]), None)
        if not theirs:
            continue
        a, b = _f(mine.get("points")), _f(theirs.get("points"))
        wins, losses, ties = wins + (a > b), losses + (a < b), ties + (a == b)
        last = {"week": week, "me": a, "them": b}
    if last is None:
        return None
    return {"wins": wins, "losses": losses, "ties": ties, "last": last}


TRADE_TYPES = {"trade"}


def moves(sleeper_id: str, roster_id: int | None, weeks: int) -> dict[str, int]:
    """Completed Sleeper transactions this season that involve this roster: all moves, and trades."""
    if roster_id is None:
        return {"moves": 0, "trades": 0}
    seen: set[str] = set()
    total = trades = 0
    with ThreadPoolExecutor(max_workers=8) as pool:  # one call per week, cached for an hour
        weekly = list(pool.map(lambda w: sleeper.get(f"league/{sleeper_id}/transactions/{w}", ttl=3600) or [], range(0, max(weeks, 0) + 1)))
    for rows in weekly:
        for tx in rows:
            tid = str(tx.get("transaction_id") or "")
            if tx.get("status") != "complete" or roster_id not in (tx.get("roster_ids") or []) or tid in seen:
                continue
            seen.add(tid)
            total += 1
            trades += tx.get("type") in TRADE_TYPES
    return {"moves": total, "trades": trades}


# IR takes only a player with an injury designation (Tommy, 2026-12-03), checked in persist_injured_reserve_assignment_authenticated.
IR_NOT_INJURED = "Only a player with an injury tag (Q, D, Out, IR, PUP or Suspended) can go on IR."


def faab(sleeper_id: str, lineup: dict[str, Any]) -> dict[str, Any] | None:
    """Sleeper FAAB left this season: the league's waiver budget minus what this roster has spent."""
    budget = _f(((sleeper.get(f"league/{sleeper_id}") or {}).get("settings") or {}).get("waiver_budget"))
    if not budget or not lineup:
        return None
    used = _f((lineup.get("settings") or {}).get("waiver_budget_used"))
    return {"left": round(budget - used, 2), "budget": budget}


def rookie_deals(client: Any, league_id: str) -> dict[str, dict[str, Any]]:
    """Every player taken in any of the league's rookie drafts (2025 under the old league id, 2026 and on under this one),
    with where his rookie deal really ends and his one-time team option (Tommy, 2026-11-20):
      R1 2 seasons then a $25 option year, R2 2 seasons then $15, R3 1 season then $7;
      each season on taxi adds a season to the rookie deal (Mendoza, taxi 2026: rookie deal runs through 2028).
    read_rookie_deals_authenticated follows league_lineage back to earlier leagues and checks the player's current
    contract is still that rookie deal (same salary, not re-signed). Older databases without it fall back to the board."""
    try:
        rows = client.rpc("read_rookie_deals_authenticated", {"p_league_id": league_id}).execute().data or []
        return {_text(r.get("player_id")): {
            "rookie_deal": bool(r.get("rookie_deal")),
            "expected_end": int(r["expected_end"]) if r.get("expected_end") is not None else None,
            "option_salary": _f(r.get("option_salary")),
            "option_consumed": bool(r.get("option_consumed")),
            "taxi_seasons": int(r.get("taxi_seasons") or 0),
        } for r in rows if r.get("player_id")}
    except Exception as exc:
        print(f"APP_ROOKIE_DEALS_RPC {type(exc).__name__}", flush=True)
    rows = (client.table("rookie_draft_board_assignments")
            .select("player_id,option_consumed,one_time_option_salary,rookie_contract_provenance").execute().data or [])
    return {_text(r.get("player_id")): {
        "rookie_deal": True, "expected_end": None, "option_salary": _f(r.get("one_time_option_salary")),
        "option_consumed": bool(r.get("option_consumed")), "taxi_seasons": 0,
    } for r in rows if r.get("rookie_contract_provenance")}


def apply_rookie_deal(p: dict[str, Any], deal: dict[str, Any] | None, season: int) -> None:
    """Mark a roster/contract row that is still on its rookie deal: R tag, the deal's real end year
    (taxi seasons added), and the team option price for when it ends."""
    p["rookie_option"] = False
    if not deal or not deal.get("rookie_deal") or p.get("no_contract"):
        return
    p["is_rookie"] = True
    end = deal.get("expected_end")
    if end is not None and end >= season:
        left = end - season + 1
        if left > int(p.get("years_left") or 0):
            p["total_years"] = int(p.get("total_years") or 0) + left - int(p.get("years_left") or 0)
            p["years_left"] = left
    if not deal.get("option_consumed") and (deal.get("option_salary") or 0) > 0:
        p["rookie_option"] = True
        p["option_salary"] = deal["option_salary"]


def points_view(standing: dict[str, Any] | None) -> dict[str, Any] | None:
    """Season points for the My Team PF / PA chips and their pop-up (ranks: 1 = the most in the league)."""
    if not standing or "points_ranks" not in standing:
        return None
    keys = ("pf", "pa", "pf_per_game", "pa_per_game", "top5", "games", "vs_avg_wins", "vs_avg_losses", "best_week", "worst_week")
    return {**{k: standing.get(k) for k in keys}, "ranks": standing["points_ranks"]}


def team_detail(
    *,
    team: dict[str, Any],
    summary: dict[str, Any],
    standing: dict[str, Any] | None,
    state: dict[str, Any],
    sleeper_id: str,
    slots: list[str],
    info: dict[str, dict[str, Any]],
    ppg: dict[str, float],
    h2h: dict[str, Any] | None,
    later: list[dict[str, Any]] | None = None,
    weeks: int = 0,
    power: dict[str, Any] | None = None,
    app_lineup: Callable[[set[str], list[str]], tuple[list[tuple[str, str | None]], dict[str, Any]]] | None = None,
    rookie_deals: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    lineup = _sleeper_roster(sleeper_id, team["roster_id"])
    roster = roster_rows(state, team["team_id"], lineup, slots, info, ppg)
    lineup_view = None
    if app_lineup is not None:  # lineups set in the app: who can start (not taxi or IR), then this week's lineup
        active = {p["player_id"] for p in roster["starters"] + roster["bench"]}
        pairs, lineup_view = app_lineup(active, [_text(p) for p in lineup.get("starters") or []])
        roster = roster_rows(state, team["team_id"], {**lineup, "app_lineup": pairs}, slots, info, ppg)
    everyone = roster["starters"] + roster["bench"] + roster["taxi"] + roster["ir"]
    if rookie_deals is not None:  # still on a rookie deal from any of our drafts: R tag, real end year, option price
        for p in everyone:
            apply_rookie_deal(p, rookie_deals.get(p.get("player_id")), int(state["season"]))
    return {
        **team,
        "is_me": summary["is_me"],
        "lean": summary["lean"],
        "record": {
            "wins": summary["wins"], "losses": summary["losses"], "ties": summary["ties"],
            "rank": summary["rank"], "standing_points": summary["standing_points"],
            "pf_per_game": (standing or {}).get("pf_per_game"),
        },
        "points": points_view(standing),
        "cap": {"space": summary["cap_space"], "by_year": summary["cap_by_year"]},
        "roster": roster,
        "contracts": contracts_view(everyone, state, team["team_id"], later, league_value_cuts(state, ppg)),
        "picks": picks_view(state, team["team_id"]),
        "activity": activity_view(state, team["team_id"]),
        "moves": moves(sleeper_id, team["roster_id"], weeks),
        "faab": faab(sleeper_id, lineup),
        "power": power,
        "head_to_head": h2h,
        "lineup": lineup_view,
    }


def box_score(
    sleeper_id: str,
    week: int,
    matchup_id: int,
    names: dict[int, str],
    slots: list[str],
    info: dict[str, dict[str, Any]] | None = None,
    ttl: int = 60,
    held: dict[int, dict[str, list[str]]] | None = None,
) -> dict[str, Any] | None:
    """Both lineups of one game, slot by slot. `held` = each roster's taxi/IR players from our database."""
    rows = [r for r in (sleeper.get(f"league/{sleeper_id}/matchups/{week}", ttl=ttl) or []) if r.get("matchup_id") == matchup_id]
    if len(rows) < 2:
        return None
    lineup_slots = [s for s in slots if s in LINEUP_SLOTS]
    sides = []
    for row in rows[:2]:
        starters = [_text(p) for p in row.get("starters") or []]
        points = row.get("starters_points") or []
        players = []
        for index, pid in enumerate(starters):
            meta = (info or {}).get(pid, {})
            slot = lineup_slots[index] if index < len(lineup_slots) else ""
            players.append({
                "player_id": pid,
                "name": _text(meta.get("full_name")) or (pid if pid and pid != "0" else "Empty"),
                "slot": "FLX" if "FLEX" in slot else slot,
                "points": _f(points[index]) if index < len(points) else 0.0,
            })
        all_points = row.get("players_points") or {}
        def entry(pid: str, slot: str, designation: str | None = None) -> dict[str, Any]:
            return {"player_id": pid, "name": _text((info or {}).get(pid, {}).get("full_name")) or pid, "slot": slot,
                    "points": _f(all_points.get(pid)), **({"designation": designation} if designation else {})}

        bench = [entry(pid, "BN") for pid in bench_ids(sleeper_id, row, starters, held)]
        # taxi and IR players can't play: listed on their own (taxi first, then IR) so the page can show them apart
        h = held_ids(sleeper_id, row, held)
        reserve = [entry(pid, "TX", "taxi") for pid in h["taxi"] if pid not in starters] + [entry(pid, "IR", "ir") for pid in h["ir"] if pid not in starters]
        sides.append({
            "roster_id": row.get("roster_id"),
            "name": names.get(row.get("roster_id"), f"Roster {row.get('roster_id')}"),
            "score": _f(row.get("points")) or round(sum(p["points"] for p in players), 2),
            "players": players,
            "bench": bench,
            "reserve": reserve,
        })
    return {"week": week, "matchup_id": matchup_id, "teams": sides}


def held_by_roster(state: dict[str, Any], team_rows: Iterable[dict[str, Any]]) -> dict[int, dict[str, list[str]]]:
    """Each roster's taxi and IR players from our own contracts (roster_designation), keyed by Sleeper roster id."""
    roster_of = {_text(t.get("team_id")): t.get("roster_id") for t in team_rows}
    out: dict[int, dict[str, list[str]]] = {}
    for row in state.get("roster", []):
        kind = roster_designation(row)
        rid = roster_of.get(_text(row.get("league_team_id")))
        pid = _text(row.get("sleeper_player_id"))
        if kind and rid is not None and pid:
            out.setdefault(rid, {"taxi": [], "ir": []})[kind].append(pid)
    return out


def held_ids(sleeper_id: str, row: dict[str, Any], held: dict[int, dict[str, list[str]]] | None = None) -> dict[str, list[str]]:
    """A matchup row's taxi and IR players: from our database when `held` is given (Tommy, 2026-11-15),
    else Sleeper's roster lists (only if our read failed)."""
    if held is not None:
        mine = held.get(row.get("roster_id")) or {}
        return {"taxi": list(mine.get("taxi") or []), "ir": [p for p in mine.get("ir") or [] if p not in (mine.get("taxi") or [])]}
    roster = next((r for r in (sleeper.get(f"league/{sleeper_id}/rosters", ttl=300) or []) if r.get("roster_id") == row.get("roster_id")), {})
    taxi = [pid for pid in (_text(p) for p in roster.get("taxi") or []) if pid and pid != "0"]
    ir = [pid for pid in (_text(p) for p in roster.get("reserve") or []) if pid and pid != "0" and pid not in taxi]
    return {"taxi": taxi, "ir": ir}


def bench_ids(sleeper_id: str, row: dict[str, Any], starters: Iterable[str], held: dict[int, dict[str, list[str]]] | None = None) -> list[str]:
    """A matchup row's bench: its players minus starters and the roster's taxi and IR players (they can't play)."""
    h = held_ids(sleeper_id, row, held)
    skip = set(starters) | set(h["taxi"]) | set(h["ir"])
    return [pid for pid in (_text(p) for p in row.get("players") or []) if pid and pid != "0" and pid not in skip]


def starter_ids(sleeper_id: str, week: int, matchup_id: int, ttl: int = 60) -> list[str]:
    rows = sleeper.get(f"league/{sleeper_id}/matchups/{week}", ttl=ttl) or []
    return [_text(p) for r in rows if r.get("matchup_id") == matchup_id for p in (r.get("starters") or [])]


def matchup_player_ids(sleeper_id: str, week: int, matchup_id: int, ttl: int = 60, held: dict[int, dict[str, list[str]]] | None = None) -> list[str]:
    """Every player on both rosters of one game (starters and everyone else), for name and position lookups."""
    rows = [r for r in (sleeper.get(f"league/{sleeper_id}/matchups/{week}", ttl=ttl) or []) if r.get("matchup_id") == matchup_id]
    held_pids = [pid for r in rows for ids in held_ids(sleeper_id, r, held).values() for pid in ids]  # taxi/IR, in case the row leaves them out
    return [_text(p) for r in rows for p in (r.get("starters") or []) + (r.get("players") or [])] + held_pids


def ir_rows(state: dict[str, Any], team_id: str) -> list[dict[str, Any]]:
    """The team's IR designation rows (one at most, by league rule)."""
    return [
        r for r in state.get("cap_adjustments", [])
        if r.get("adjustment_type") == "ir_adjustment" and _text(r.get("league_team_id")) == team_id and r.get("id")
    ]


OPEN_WEEK_TTL = 15  # same as the live team page


def weekly_points(sleeper_id: str, weeks: int, player_id: str, open_from: int | None = None) -> list[dict[str, Any]]:
    """Week 1..weeks of his league points and whether he started. Weeks from open_from on are still being
    played (Sleeper hasn't closed them), so their matchups are re-read every minute instead of once a day."""
    out = []
    for week in range(1, weeks + 1):
        ttl = OPEN_WEEK_TTL if open_from is not None and week >= open_from else 86400
        rows = sleeper.get(f"league/{sleeper_id}/matchups/{week}", ttl=ttl) or []
        row = next((r for r in rows if player_id in (r.get("players") or []) or player_id in (r.get("players_points") or {})), None)
        points = (row or {}).get("players_points", {}).get(player_id)
        started = bool(row) and player_id in (row.get("starters") or [])
        out.append({"week": week, "points": _f(points) if points is not None else None, "started": started})
    return out


def player_detail(
    player_id: str,
    state: dict[str, Any],
    meta: dict[str, Any],
    weeks: list[dict[str, Any]],
    my_team_id: str | None,
    deal: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    contract = next((r for r in state.get("roster", []) if _text(r.get("sleeper_player_id")) == player_id), None)
    if contract is None and not meta:
        return None
    scored = [w["points"] for w in weeks if w["points"]]
    years = int((contract or {}).get("contract_years_left") or 0)
    season = int(state.get("season") or 0)
    if contract is not None and deal and deal.get("rookie_deal") and deal.get("expected_end") is not None:
        years = max(years, int(deal["expected_end"]) - season + 1)  # taxi seasons extend the rookie deal
    on_rookie_deal = contract is not None and bool(deal and deal.get("rookie_deal"))
    return {
        "player_id": player_id,
        "name": _text((contract or {}).get("player_name")) or _text(meta.get("full_name")) or player_id,
        "pos": _text((contract or {}).get("pos")) or _text(meta.get("position")),
        "nfl_team": _text(meta.get("team")) or "FA",
        # out of the NFL (retired, or marked inactive with no team): no bids, no injury report, no transfer target
        "inactive": contract is None and not _text(meta.get("team")) and (meta.get("active") is False or _text(meta.get("status")).lower() in ("inactive", "retired")),
        "age": meta.get("age"),
        "injury": _text(meta.get("injury_status")) or None,
        "injury_detail": _text(meta.get("injury_body_part")) or None,
        "ppg": round(sum(scored) / len(scored), 1) if scored else None,
        "weeks": weeks[-8:],
        "contract": None if contract is None else {
            "team_id": _text(contract.get("league_team_id")),
            "owner_name": _text(contract.get("owner_name")),
            "salary": _f(contract.get("contract_cap_hit") or contract.get("cap_hit")),
            "cap_hit": _f(contract.get("cap_hit")),
            "years_left": years,
            "through": season + max(years, 1) - 1,
            "designation": roster_designation(contract),
            "is_rookie": bool(contract.get("is_rookie")) or on_rookie_deal,
            "rookie_option": on_rookie_deal and not deal.get("option_consumed") and (deal.get("option_salary") or 0) > 0,
            "option_salary": deal.get("option_salary") if on_rookie_deal else None,
        },
        "is_mine": bool(contract) and _text(contract.get("league_team_id")) == _text(my_team_id),
    }
