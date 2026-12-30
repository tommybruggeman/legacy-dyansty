"""Sync every league's full Sleeper history (all seasons via previous_league_id) into
league_history_events and league_matchups.

    python -m pipeline.league_history.run            # all leagues with a Sleeper id
    python -m pipeline.league_history.run --league <uuid>
"""
from __future__ import annotations

import argparse
import sys
import traceback
from typing import Any

from pipeline.league_history.build import OwnerMap, build_draft_events, build_season_results, build_lineup_events, build_matchups, build_transaction_events
from pipeline.nfl_data.common import fetch_json, log_run, now_iso, service_client, upsert_rows

SLEEPER = "https://api.sleeper.app/v1"
MAX_WEEKS = 18


def _get(url: str) -> Any:
    try:
        return fetch_json(url, timeout=60)
    except Exception as exc:
        print(f"[league_history] {url}: {type(exc).__name__}", flush=True)
        return None


def league_chain(sleeper_league_id: str) -> list[dict[str, Any]]:
    """Current league first, then each previous season's league."""
    chain = []
    seen = set()
    lid = sleeper_league_id
    while lid and lid not in seen and len(chain) < 15:
        seen.add(lid)
        league = _get(f"{SLEEPER}/league/{lid}")
        if not league:
            break
        chain.append(league)
        lid = league.get("previous_league_id")
    return chain


def load_players() -> dict[str, dict[str, Any]]:
    return _get(f"{SLEEPER}/players/nfl") or {}


def contract_map(client: Any, league_ids: list[str], season: int | None = None) -> dict[str, dict[str, Any]]:
    """sleeper_player_id -> {salary, years} (best effort).

    With a season: the salary each player's contract paid that season, read from every app league given. Last
    season's contracts live under last season's league row, so pass both to get what owners actually paid then.
    Without one: the first-season salary of the latest agreement in the first league (the old behaviour).
    """
    out: dict[str, dict[str, Any]] = {}
    for league_id in [l for l in league_ids if l]:
        try:
            agreements = client.table("contract_agreements").select("id, sleeper_player_id, status, created_at").eq("league_id", league_id).order("created_at").execute().data or []
            ids = [a["id"] for a in agreements]
            seasons = []
            for i in range(0, len(ids), 200):
                seasons += client.table("contract_seasons").select("contract_id, season, salary, obligation_status").in_("contract_id", ids[i:i + 200]).execute().data or []
        except Exception as exc:
            print(f"[league_history] contract map unavailable ({type(exc).__name__})", flush=True)
            continue
        by_contract: dict[str, list[dict[str, Any]]] = {}
        for s in seasons:
            by_contract.setdefault(str(s["contract_id"]), []).append(s)
        for a in agreements:
            rows = by_contract.get(str(a["id"]), [])
            pid = str(a.get("sleeper_player_id"))
            if season is None:
                if rows:
                    first = min(rows, key=lambda r: r.get("season") or 0)
                    out[pid] = {"salary": first.get("salary"), "years": len(rows)}
                continue
            that = [r for r in rows if r.get("season") == season and r.get("obligation_status") not in ("voided",)]
            if that and pid not in out:  # first league listed wins
                out[pid] = {"salary": that[0].get("salary"), "years": len(rows)}
        if season is None:
            break
    return out


def finished_weeks(client: Any, season: int) -> set[int] | None:
    """Weeks of this season whose every NFL game has a final score in our schedule (nfl_games), so a week still being
    played never lands in league_matchups as a result. None when the season isn't in our schedule (older seasons:
    every week is long over)."""
    try:
        games = (client.table("nfl_games").select("week,home_score,away_score").eq("season", int(season))
                 .limit(400).execute().data or [])
    except Exception:
        return None
    if not games:
        return None
    weeks: dict[int, bool] = {}
    for g in games:
        if g.get("week") is None:
            continue
        w = int(g["week"])
        weeks[w] = weeks.get(w, True) and g.get("home_score") is not None and g.get("away_score") is not None
    final = {w for w, ok in weeks.items() if ok}
    # fantasy weeks past the NFL's last week (none in practice) count as done once the last one is
    return final | ({w for w in range(max(weeks) + 1, MAX_WEEKS + 1)} if weeks and all(weeks.values()) else set())


def app_switch(client: Any, league_id: str) -> dict[str, Any]:
    """{own_from_week, since, since_ms} once the league runs in the app, else {}."""
    from datetime import datetime
    try:
        row = (client.table("league_app_transactions").select("enabled,own_from_week,went_live_at").eq("league_id", league_id)
               .limit(1).execute().data or [{}])[0]
    except Exception:  # before the go-live SQL (20261228)
        return {}
    if not (row.get("enabled") and row.get("went_live_at") and row.get("own_from_week")):
        return {}
    since = str(row["went_live_at"])
    return {"own_from_week": int(row["own_from_week"]), "since": since,
            "since_ms": int(datetime.fromisoformat(since.replace("Z", "+00:00")).timestamp() * 1000)}


def sync_league(client: Any, league: dict[str, Any], players: dict[str, dict[str, Any]]) -> int:
    league_id = str(league["id"])
    sleeper_id = str(league.get("sleeper_league_id") or "")
    if not sleeper_id:
        return 0
    teams = client.table("league_teams").select("id, owner_name, team_name, sleeper_roster_id, sleeper_user_id").eq("league_id", league_id).execute().data or []
    settings_rows = client.table("league_ai_settings").select("*").eq("league_id", league_id).limit(1).execute().data or []
    ai = settings_rows[0] if settings_rows else {}
    # an app league row per Sleeper season (last season's league keeps its own row and its own contracts)
    app_league = {str(l.get("sleeper_league_id")): str(l["id"]) for l in client.table("leagues").select("id, sleeper_league_id").execute().data or [] if l.get("sleeper_league_id")}
    fallback = contract_map(client, [league_id])
    written = 0
    for sl in league_chain(sleeper_id):
        season = int(sl.get("season") or 0)
        sid = sl["league_id"]
        contracts = contract_map(client, [app_league.get(str(sid), ""), league_id], season)
        if str(sid) == sleeper_id:  # today's contracts only label this season's moves, never an older season's
            contracts = {**fallback, **contracts}
        # Once the league runs in the app (week 15 on), its weeks and moves are the app's: matchups and lineups from
        # api.own_league (our lineups, our points, our bracket), moves from the app's records, and anything done in
        # Sleeper after the switch is ignored.
        app = app_switch(client, league_id) if str(sid) == sleeper_id else {}
        get_matchups = (lambda w: _get(f"{SLEEPER}/league/{sid}/matchups/{w}"))
        if app:
            from api import own_league, sleeper as api_sleeper
            own_league.sync(client, league_id, sid, season)
            get_matchups = (lambda w, base=get_matchups: api_sleeper.get(f"league/{sid}/matchups/{w}", ttl=60) if w >= app["own_from_week"] else base(w))
        users = _get(f"{SLEEPER}/league/{sid}/users") or []
        rosters = _get(f"{SLEEPER}/league/{sid}/rosters") or []
        owners = OwnerMap(users, rosters, teams)
        playoff_start = (sl.get("settings") or {}).get("playoff_week_start")
        events: list[dict[str, Any]] = []
        matchups: list[dict[str, Any]] = []
        done = finished_weeks(client, season)
        week_rows: dict[int, list[dict[str, Any]]] = {}
        for week in range(1, MAX_WEEKS + 1):
            txs = _get(f"{SLEEPER}/league/{sid}/transactions/{week}") or []
            if app:
                txs = [t for t in txs if int(t.get("created") or 0) < app["since_ms"]]
            events.extend(build_transaction_events(league_id, season, txs, owners, players, contracts))
            ms = get_matchups(week) or []
            week_rows[week] = ms
            events.extend(build_lineup_events(league_id, season, week, ms, owners, players, sl.get("roster_positions") or []))
            if done is not None and week not in done:
                continue  # a week still being played: its partial scores would read as a final result
            matchups.extend(build_matchups(league_id, season, week, ms, owners, top_n=int(ai.get("top_scorer_bonus_count", 5) or 5),
                                           win_points=int(ai.get("win_points", 2) or 2), bonus_points=int(ai.get("top_scorer_bonus_points", 1) or 1), playoff_start_week=playoff_start))
        if app:
            from api import activity
            events.extend(app_history_rows(activity.load_app_rows(client, league_id, season, app["since"], teams)))
        for draft in _get(f"{SLEEPER}/league/{sid}/drafts") or []:
            picks = _get(f"{SLEEPER}/draft/{draft['draft_id']}/picks") or []
            events.extend(build_draft_events(league_id, season, draft, picks, owners, players))
        written += upsert_rows(client, "league_history_events", events, on_conflict="league_id,event_id")
        written += upsert_rows(client, "league_matchups", matchups, on_conflict="league_id,season,week,owner_name")
        written += sync_results(client, league_id, season, sid, app, week_rows, owners, players)
        print(f"[league_history] {league.get('name')} {season}: {len(events)} events, {len(matchups)} matchup rows", flush=True)
    return written


def app_history_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The app's pickups and drops (api.activity.app_rows) completed into league_history_events rows: source and a
    one-line summary, which the table requires/shows like the Sleeper moves (source is NOT NULL; without it every
    sync after the first app pickup failed)."""
    stamp = now_iso()
    out = []
    for r in rows:
        owner, name, pos = r.get("owner_name") or "?", r.get("player_name") or r.get("player_id") or "?", r.get("position") or "?"
        if r.get("kind") == "drop":
            summary = f"{owner} dropped {name} ({pos})"
        else:
            price = f" for ${r['faab_bid']:g} FAAB" if r.get("kind") == "waiver" and r.get("faab_bid") is not None else ""
            summary = f"{owner} added {name} ({pos}){price}"
        out.append({"counterparty_names": [], "summary": summary, **r, "source": "app", "refreshed_at": stamp})
    return out


def sync_results(client: Any, league_id: str, season: int, sid: str, app: dict[str, Any], week_rows: dict[int, list[dict[str, Any]]],
                 owners: OwnerMap, players: dict[str, dict[str, Any]]) -> int:
    """Each finished season's final places and title roster (league_season_results), for History. While the league runs
    in the app the bracket is ours (api.own_league puts it in place of Sleeper's)."""
    if app:
        from api import sleeper as api_sleeper
        bracket = api_sleeper.get(f"league/{sid}/winners_bracket", ttl=60) or []
    else:
        bracket = _get(f"{SLEEPER}/league/{sid}/winners_bracket") or []
    title_week = max((w for w, ms in week_rows.items() if any((r.get('points') or r.get('custom_points') or 0) for r in ms)), default=0)
    rows = build_season_results(league_id, season, bracket, week_rows.get(title_week) or [], owners, players)
    if not rows:
        return 0
    try:
        return upsert_rows(client, "league_season_results", rows, on_conflict="league_id,season,owner_name")
    except Exception as exc:  # before the History SQL is run
        print(f"[league_history] season results not saved ({type(exc).__name__})", flush=True)
        return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--league", default=None, help="league uuid (default: every league with a Sleeper id)")
    args = parser.parse_args(argv)
    client = service_client()
    q = client.table("leagues").select("id, name, sleeper_league_id")
    if args.league:
        q = q.eq("id", args.league)
    leagues = [l for l in (q.execute().data or []) if l.get("sleeper_league_id")]
    players = load_players()
    ok = True
    for i, league in enumerate(leagues, start=1):
        started = now_iso()
        try:
            n = sync_league(client, league, players)
            log_run(client, "league_history", started_at=started, rows_written=n, ok=True, detail=str(league.get("name")))
        except Exception as exc:
            ok = False
            log_run(client, "league_history", started_at=started, rows_written=0, ok=False, detail=f"{league.get('name')}: {type(exc).__name__}: {exc}\n{traceback.format_exc()[-1200:]}")
            # Type and database error code only: this log is public, and a database error repeats the failing row
            # (owner and player names). The full message stays in the private run log above.
            print(f"[league_history] league {i}: FAILED {type(exc).__name__} {getattr(exc, 'code', '') or ''}".rstrip(), flush=True)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
