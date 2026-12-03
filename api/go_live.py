"""The league goes live in the app on the right week, by itself (Tommy, 2026-12-03: week 15, never during week 14).

The commissioner arms the league switch (league_app_transactions.armed) with the first app week (own_from_week).
Every few minutes the live watcher calls run(): once our own game week (api/game_week.py) shows the week before
own_from_week is final, it gathers each team's FAAB left and last lineup from Sleeper one final time, then hands both
to go_live_handoff (supabase/migrations/20261228_go_live_after_week.sql), which seeds them, pauses the Sleeper sync
and turns the switch on in one transaction. Then every owner gets one push. A league that isn't due costs one read.
"""
from __future__ import annotations

from typing import Any, Callable, Mapping

from api import alerts


def due(row: Mapping[str, Any], week_state: Mapping[str, Any] | None) -> bool:
    """Armed, not live yet, and the week before its first app week is final by our own game week."""
    if not row.get("armed") or row.get("enabled") or not row.get("own_from_week") or not week_state:
        return False
    return int(week_state.get("last_final") or 0) >= int(row["own_from_week"]) - 1


def faab_rows(teams: list[Mapping[str, Any]], rosters: list[Mapping[str, Any]], budget: float | None) -> list[dict[str, Any]]:
    """[{league_team_id, amount}]: the league's waiver budget minus what each Sleeper roster has spent."""
    if not budget:
        return []
    by_roster = {int(r["roster_id"]): r for r in rosters if r.get("roster_id") is not None}
    out = []
    for t in teams:
        try:
            roster = by_roster[int(t["sleeper_roster_id"])]
        except (KeyError, TypeError, ValueError):
            continue
        used = float(((roster.get("settings") or {}).get("waiver_budget_used")) or 0)
        out.append({"league_team_id": str(t["id"]), "amount": round(float(budget) - used, 2)})
    return out


def lineup_rows(teams: list[Mapping[str, Any]], matchups: list[Mapping[str, Any]], slots: list[str]) -> list[dict[str, Any]]:
    """[{league_team_id, slots: [{slot, player_id}]}]: each team's last Sleeper starters in the league's slot order.
    Sleeper marks an empty slot "0"; players who since left or went to taxi/IR drop out when the lineup is read."""
    if not slots:
        return []
    by_roster = {int(m["roster_id"]): m for m in matchups if m.get("roster_id") is not None}
    out = []
    for t in teams:
        try:
            starters = list(by_roster[int(t["sleeper_roster_id"])].get("starters") or [])
        except (KeyError, TypeError, ValueError):
            continue
        starters += [None] * (len(slots) - len(starters))
        out.append({"league_team_id": str(t["id"]),
                    "slots": [{"slot": s, "player_id": (str(p) if p and str(p) != "0" else None)} for s, p in zip(slots, starters)]})
    return out


def priority_rows(teams: list[Mapping[str, Any]], standing: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """[{league_team_id, priority}]: reverse standings, so the last-place team wins a tied bid (Sleeper's waiver
    priority; Tommy, 2026-12-03). standing: standings rows best first, with roster_id."""
    team_of = {int(t["sleeper_roster_id"]): str(t["id"]) for t in teams if t.get("sleeper_roster_id") is not None}
    order = [team_of[int(r["roster_id"])] for r in reversed(list(standing)) if r.get("roster_id") is not None and int(r["roster_id"]) in team_of]
    return [{"league_team_id": tid, "priority": i} for i, tid in enumerate(order, start=1)]


def save_priority(client: Any, league_id: str, sleeper_id: str, season: int) -> int:
    """Freeze the bid tie order from our standings (the regular season is over when the league goes live)."""
    from api import league, own_league
    own_league.sync(client, league_id, sleeper_id, season)  # our points behind the standings
    teams = client.table("league_teams").select("id,sleeper_roster_id").eq("league_id", league_id).execute().data or []
    rows = priority_rows(teams, league.standings(sleeper_id, {}, None)["rows"])
    return int(client.rpc("set_waiver_priority", {"p_league_id": league_id, "p_rows": rows}).execute().data or 0) if rows else 0


def go_live_alert(*, season: int, week: int, league_name: str | None) -> alerts.Alert:
    return alerts.Alert("playoffs", f"golive:{season}", f"{league_name or 'Your league'} now runs in the app",
                        f"Set your Week {week} lineup on My Team and place bids in Market. Moves made in Sleeper no longer count.",
                        "/my-team")


def handoff(client: Any, league_id: str, row: Mapping[str, Any], *, get: Callable[..., Any]) -> dict[str, Any]:
    """Gather the last Sleeper FAAB and lineups, then flip the league live in one database call."""
    from api import lineups
    from league_ai.settings_store import load_settings

    from season_engine.resolver import SeasonResolver
    active = SeasonResolver(client).get_active_season(league_id)
    season, sid = int(active.season), str(active.sleeper_league_id or "")
    week = int(row["own_from_week"])
    teams = client.table("league_teams").select("id,sleeper_roster_id").eq("league_id", league_id).execute().data or []
    faab, lineup = [], []
    if sid:  # a league with no Sleeper league just goes live with nothing to carry over
        try:
            info = get(f"league/{sid}", ttl=60) or {}
            faab = faab_rows(teams, get(f"league/{sid}/rosters", ttl=60) or [], (info.get("settings") or {}).get("waiver_budget"))
        except Exception as exc:
            print(f"GO_LIVE_FAAB_ERROR {type(exc).__name__}", flush=True)
        try:
            slots = lineups.starter_slots(load_settings(client, league_id).roster_positions)
            lineup = lineup_rows(teams, get(f"league/{sid}/matchups/{week - 1}", ttl=60) or [], slots)
        except Exception as exc:
            print(f"GO_LIVE_LINEUP_ERROR {type(exc).__name__}", flush=True)
    out = client.rpc("go_live_handoff", {"p_league_id": league_id, "p_season": season, "p_faab": faab, "p_lineups": lineup}).execute().data or {}
    if out.get("changed"):
        if sid:
            try:
                out["priority"] = save_priority(client, league_id, sid, season)
            except Exception as exc:
                print(f"GO_LIVE_PRIORITY_ERROR {type(exc).__name__}", flush=True)
        name = (client.table("leagues").select("name").eq("id", league_id).limit(1).execute().data or [{}])[0].get("name")
        members = [m["user_id"] for m in client.table("league_memberships").select("user_id").eq("league_id", league_id)
                   .execute().data or [] if m.get("user_id")]
        out["pushed"] = alerts.enqueue(client, go_live_alert(season=season, week=week, league_name=name), league_id=league_id, user_ids=members)
    return out


def run(client: Any, *, week_state: Callable[[], Mapping[str, Any] | None] | None = None,
        get: Callable[..., Any] | None = None, sync: Callable[[str], None] | None = None) -> int:
    """Flip every league that's due. sync(league_id) runs one last Sleeper sync first. Returns how many went live."""
    from api import game_week, sleeper
    rows = client.table("league_app_transactions").select("league_id,enabled,armed,own_from_week").eq("armed", True).execute().data or []
    if not rows:
        return 0
    state = (week_state or (lambda: game_week.state(client)))()
    flipped = 0
    for n, row in enumerate(rows, start=1):
        if not due(row, state):
            continue
        try:
            if sync:
                sync(str(row["league_id"]))  # pick up any last Sleeper move before the sync is paused
            out = handoff(client, str(row["league_id"]), row, get=get or sleeper.raw)
        except Exception as exc:
            print(f"GO_LIVE_ERROR league {n} {type(exc).__name__}", flush=True)
            continue
        if out.get("changed"):
            flipped += 1
            print(f"go live: league {n} live from week {out.get('week')}, faab {out.get('faab')}, lineups {out.get('lineups')}, pushed {out.get('pushed')}", flush=True)
    return flipped
