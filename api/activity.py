"""The league's activity feed: every trade, pickup, drop, commissioner move and draft pick in one place, newest first.

Shared by the app server (/league/activity, League > Activity and Home's "Latest in the league") and the website's
Activity page. Past seasons come from league_history_events (synced nightly); this season is read straight from
Sleeper's transactions (cached a couple of minutes), so a move shows up within minutes of happening. Once the league
runs in the app (league_app_transactions.went_live_at), moves come from the app's own records instead (app_rows:
contract_events + app_waiver_claims), and anything done in Sleeper after that moment is left out.
Trades carry the full trade card (api/trade_feed.py).
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Iterable, Mapping

from api import sleeper, trade_feed

KINDS = ("trade", "add", "waiver", "drop", "commissioner", "draft_pick")
MOVE_KINDS = {"add", "waiver", "drop", "commissioner"}
MAX_WEEKS = 18


def _f(value: Any) -> float | None:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def history_rows(client: Any, league_id: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    start = 0
    while True:
        page = (client.table("league_history_events")
                .select("event_id, kind, season, week, occurred_at, owner_name, player_id, player_name, position, faab_bid, contract_salary, contract_years, details")
                .eq("league_id", league_id).in_("kind", list(KINDS)).range(start, start + 999).execute().data or [])
        out += page
        if len(page) < 1000:
            return out
        start += 1000


def waiver_bids(txs: Iterable[Mapping[str, Any]], owners: Any) -> dict[tuple[int, str], list[dict[str, Any]]]:
    """(week, player id) -> every blind bid on that player in that waiver run, winner first then highest.
    Sleeper keeps the losing claims as 'failed' waiver transactions."""
    out: dict[tuple[int, str], list[dict[str, Any]]] = defaultdict(list)
    for t in txs:
        if t.get("type") != "waiver" or t.get("status") not in {"complete", "failed"}:
            continue
        week = int(t.get("leg") or t.get("week") or 0)
        amount = _f((t.get("settings") or {}).get("waiver_bid")) or 0.0
        for pid, rid in (t.get("adds") or {}).items():
            out[(week, str(pid))].append({"owner": owners.name(rid), "amount": amount, "won": t.get("status") == "complete"})
    for bids in out.values():
        bids.sort(key=lambda b: (not b["won"], -b["amount"]))
    return dict(out)


def live_rows(league_id: str, sleeper_id: str, season: int, week: int, league_teams: list[Mapping[str, Any]],
              players: Callable[[Iterable[str]], Mapping[str, Mapping[str, Any]]], contracts: Mapping[str, Mapping[str, Any]],
              get: Callable[..., Any] = sleeper.get) -> tuple[list[dict[str, Any]], dict[tuple[int, str], list[dict[str, Any]]]]:
    """This season's transactions straight from Sleeper, shaped like league_history_events rows, plus the waiver bids."""
    from pipeline.league_history.build import OwnerMap, build_transaction_events

    txs: list[dict[str, Any]] = []
    for w in range(1, max(1, min(week, MAX_WEEKS)) + 1):
        txs += get(f"league/{sleeper_id}/transactions/{w}", ttl=120 if w >= week - 1 else 3600) or []
    owners = OwnerMap(get(f"league/{sleeper_id}/users", ttl=600) or [], get(f"league/{sleeper_id}/rosters", ttl=600) or [], list(league_teams))
    ids = {str(p) for t in txs for p in list((t.get("adds") or {})) + list((t.get("drops") or {}))}
    info = {pid: {"full_name": r.get("full_name"), "position": r.get("position")} for pid, r in players(ids).items()}
    return build_transaction_events(league_id, season, txs, owners, info, contracts), waiver_bids(txs, owners)


def _group(key: str) -> tuple[str, str]:
    """(transaction id, leg) from an app move's idempotency key: an add and the drop made for it share one id."""
    k = str(key or "")
    for prefix, leg in (("waiver-drop:", "d"), ("waiver:", "a"), ("owner-drop:", "d")):
        if k.startswith(prefix):
            return k[len(prefix):].split(":")[0], leg
    if k.startswith("owner-add:"):
        rest = k[len("owner-add:"):].split(":")
        return rest[0], ("d" if rest[1:2] == ["drop"] else "a")
    return "", ""


def week_of(when: str, gamedays: Mapping[int, str]) -> int:
    """The NFL week a move belongs to: the first week whose last game day is on or after it (gamedays: week -> last day)."""
    day = str(when or "")[:10]
    return next((w for w in sorted(gamedays) if gamedays[w] >= day), max(gamedays, default=0))


def app_rows(events: Iterable[Mapping[str, Any]], claims: Mapping[str, Mapping[str, Any]], owner_of: Mapping[str, str],
             info: Mapping[str, Mapping[str, Any]], league_id: str, season: int, gamedays: Mapping[int, str]) -> list[dict[str, Any]]:
    """The app's pickups and drops shaped like league_history_events rows. events: contract_events rows (signed /
    released) made by app moves; claims: app_waiver_claims by id (for the winning bid)."""
    out = []
    for e in events:
        tid, leg = _group(e.get("idempotency_key"))
        if not tid or (leg == "a") != (e.get("event_type") == "signed"):
            continue
        pid = str(e.get("player_id") or "")
        p = info.get(pid) or {}
        claim = claims.get(tid) if str(e.get("idempotency_key") or "").startswith("waiver") else None
        kind = "drop" if leg == "d" else ("waiver" if claim else "add")
        bid = _f(claim.get("bid")) if claim and kind == "waiver" else None
        out.append({"league_id": league_id, "event_id": f"app:{tid}:{leg}{pid}", "kind": kind, "season": season,
                    "week": week_of(str(e.get("created_at") or ""), gamedays), "occurred_at": e.get("created_at"),
                    "owner_name": owner_of.get(str(e.get("league_team_id"))), "player_id": pid, "player_name": p.get("full_name") or pid,
                    "position": p.get("position"), "faab_bid": bid, "contract_salary": (max(bid, 1.0) if bid is not None else (1.0 if kind == "add" else None)),
                    "contract_years": 1 if kind != "drop" else None, "details": {"type": "waiver" if kind == "waiver" else "free_agent", "source": "app"}})
    return out


def app_since(client: Any, league_id: str) -> str | None:
    """When the league moved into the app (None while it still runs on Sleeper)."""
    try:
        row = (client.table("league_app_transactions").select("enabled,went_live_at").eq("league_id", league_id)
               .limit(1).execute().data or [{}])[0]
    except Exception:  # before the go-live SQL (20261228)
        return None
    return str(row["went_live_at"]) if row.get("enabled") and row.get("went_live_at") else None


def load_app_rows(client: Any, league_id: str, season: int, since: str, league_teams: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    from api import teams
    events = (client.table("contract_events").select("idempotency_key,event_type,player_id,league_team_id,created_at")
              .eq("league_id", league_id).in_("event_type", ["signed", "released"]).gte("created_at", since)
              .order("created_at").limit(2000).execute().data or [])
    events = [e for e in events if _group(e.get("idempotency_key"))[0]]
    claims = {str(c["id"]): c for c in (client.table("app_waiver_claims").select("id,bid").eq("league_id", league_id)
                                         .eq("status", "won").gte("decided_at", since).execute().data or [])}
    games = client.table("nfl_games").select("week,gameday").eq("season", season).eq("game_type", "REG").limit(400).execute().data or []
    gamedays: dict[int, str] = {}
    for g in games:
        if g.get("week") and g.get("gameday"):
            gamedays[int(g["week"])] = max(gamedays.get(int(g["week"]), ""), str(g["gameday"])[:10])
    owner_of = {str(t.get("team_id") or t.get("id")): t.get("owner_name") for t in league_teams}
    info = teams.player_info(client, {str(e.get("player_id")) for e in events})
    return app_rows(events, claims, owner_of, info, league_id, season, gamedays)


def merge(history: list[Mapping[str, Any]], live: list[Mapping[str, Any]], season: int) -> list[Mapping[str, Any]]:
    """History for past seasons (and draft picks), Sleeper's live list for this season's transactions."""
    if not live:
        return list(history)
    keep = [r for r in history if not (r.get("season") == season and r.get("kind") != "draft_pick")]
    return keep + list(live)


def _tid(row: Mapping[str, Any]) -> str:
    parts = str(row.get("event_id") or "").split(":")
    return parts[1] if len(parts) >= 2 else str(row.get("event_id"))


def _player(row: Mapping[str, Any]) -> dict[str, Any]:
    return {"player_id": str(row.get("player_id") or ""), "name": row.get("player_name") or "Player", "pos": row.get("position") or "",
            "salary": _f(row.get("contract_salary")), "years": row.get("contract_years")}


def _drop_charges(state: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    from services.team_roster_state import state_cap_adjustments

    rows = state_cap_adjustments({"dead_cap": state.get("dead_cap", []), "cap_adjustments": state.get("cap_adjustments", [])})
    return [r for r in rows if r.get("adjustment_type") == "dropped_player_charge"]


def trade_cap_rows(states: list[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Every season's trade_carryover cap rows from the seasons' team state (api/teams.seasons_state), for the trade cards."""
    return [r for st in states for r in st.get("cap_adjustments", []) or [] if r.get("adjustment_type") == "trade_carryover"]


def _charge_keys(r: Mapping[str, Any]) -> set[str]:
    return {str(r.get("sleeper_player_id") or r.get("player_id") or ""), str(r.get("player_name") or "").casefold()} - {""}


def dead_cap_index(states: list[Mapping[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """(team id, player id or lower-case name) -> {amount, through} for this season's dropped-player charges;
    `states` is this season's team state and the seasons after it (api/teams.seasons_state)."""
    if not states:
        return {}
    season = int(states[0].get("season") or 0)
    later = [{(str(r.get("league_team_id")), k) for r in _drop_charges(s) for k in _charge_keys(r)} for s in states[1:]]
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for r in _drop_charges(states[0]):
        team, keys = str(r.get("league_team_id")), _charge_keys(r)
        years = 1
        for charged in later:  # consecutive seasons still charged
            if not any((team, k) in charged for k in keys):
                break
            years += 1
        for k in keys:
            out[(team, k)] = {"amount": _f(r.get("amount")) or 0.0, "through": season + years - 1}
    return out


def moves(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Adds, waiver claims, drops and commissioner moves, one item per transaction (an add and its drop together)."""
    by_tid: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("kind") in MOVE_KINDS:
            by_tid[_tid(r)].append(r)
    out = []
    for tid, legs in by_tid.items():
        first = legs[0]
        adds = [r for r in legs if r.get("kind") != "drop"]
        drops = [r for r in legs if r.get("kind") == "drop"]
        kind = next((r["kind"] for r in adds), None) or ("commissioner" if (first.get("details") or {}).get("type") == "commissioner" else "drop")
        out.append({
            "kind": "move", "type": {"waiver": "waiver", "add": "free_agent", "commissioner": "commissioner"}.get(kind, "drop"),
            "id": tid, "season": int(first.get("season") or 0), "week": int(first.get("week") or 0),
            "date": str(first.get("occurred_at") or "")[:10], "at": str(first.get("occurred_at") or ""),
            "owner": first.get("owner_name"), "owners": sorted({str(r.get("owner_name")) for r in legs if r.get("owner_name")}),
            "adds": [{**_player(r), "faab": _f(r.get("faab_bid"))} for r in adds], "drops": [_player(r) for r in drops],
        })
    return out


def drafts(rows: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One item per draft, picks in order."""
    by_draft: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get("kind") == "draft_pick":
            parts = str(r.get("event_id") or "").split(":")
            by_draft[parts[2] if len(parts) >= 3 else "draft"].append(r)
    out = []
    for did, picks in by_draft.items():
        picks = sorted(picks, key=lambda r: int((r.get("details") or {}).get("overall") or 0))
        first = picks[0]
        out.append({
            "kind": "draft", "id": did, "season": int(first.get("season") or 0), "week": 0,
            "date": str(first.get("occurred_at") or "")[:10], "at": str(first.get("occurred_at") or ""),
            "owners": sorted({str(r.get("owner_name")) for r in picks if r.get("owner_name")}),
            "picks": [{**_player(r), "owner": r.get("owner_name"), "round": (r.get("details") or {}).get("round"),
                       "slot": (r.get("details") or {}).get("slot"), "amount": _f((r.get("details") or {}).get("auction_amount"))} for r in picks],
        })
    return out


def app_trade_cards(rows: Iterable[Mapping[str, Any]], season: int, week: int, owner_of: Mapping[str, str],
                    contracts: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Accepted app trades -> the same trade cards as Sleeper trades (api/trade_feed.group's shape).
    Cap space sent in the trade shows where Sleeper trades showed FAAB."""
    out = []
    for r in rows:
        a, b = str(r.get("from_league_team_id")), str(r.get("to_league_team_id"))
        sides = []
        for team in (a, b):
            got = [i for i in r.get("players") or [] if str(i.get("to_league_team_id")) == team]
            gave = [i for i in r.get("players") or [] if str(i.get("from_league_team_id")) == team]
            pay = lambda i: float((contracts.get(str(i.get("player_id"))) or {}).get("salary") or 0)  # noqa: E731
            def cap_for(year: int | None) -> float:  # cap space received minus sent; items without a season are this season's
                got_cap = sum(float(c.get("amount") or 0) for c in r.get("cap") or []
                              if str(c.get("to_league_team_id")) == team and int(c.get("season") or season) == (year or season))
                sent_cap = sum(float(c.get("amount") or 0) for c in r.get("cap") or []
                               if str(c.get("from_league_team_id")) == team and int(c.get("season") or season) == (year or season))
                return round(got_cap - sent_cap, 2)
            later = sorted({int(c["season"]) for c in r.get("cap") or [] if c.get("season") and int(c["season"]) > season})
            sides.append({
                "owner": owner_of.get(team, "Another team"),
                "players": [{"player_id": str(i.get("player_id")), "name": i.get("name") or "Player", "pos": "",
                             "salary": pay(i) or None, "years": (contracts.get(str(i.get("player_id"))) or {}).get("years")} for i in got],
                "picks": [{"label": str(i.get("label") or "Pick"), "original_owner": None}
                          for i in r.get("picks") or [] if str(i.get("to_league_team_id")) == team],
                "faab": cap_for(None),
                "cap_years": [{"season": y, "amount": cap_for(y)} for y in later if cap_for(y)],
                "cap_change": round(sum(pay(i) for i in got) - sum(pay(i) for i in gave), 2),
            })
        at = str(r.get("decided_at") or "")
        out.append({"id": f"app-{r.get('id')}", "season": season, "week": week, "date": at[:10], "at": at,
                    "owners": [s["owner"] for s in sides], "sides": sides})
    return out


def app_trades(client: Any, league_id: str, season: int, week: int, league_teams: list[Mapping[str, Any]],
               contracts: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows = client.rpc("read_league_trades_authenticated", {"p_league_id": league_id}).execute().data or []
    owner_of = {str(t.get("team_id")): str(t.get("owner_name") or "") for t in league_teams}
    return app_trade_cards(rows, season, week, owner_of, contracts)


def feed(client: Any, league_id: str, sleeper_id: str, current: tuple[int, int], league_teams: list[Mapping[str, Any]],
         contracts: Mapping[str, Mapping[str, Any]], *, week: int, dead_cap: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
         cap_rows: Iterable[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """Everything, newest first: {items, seasons}. current = (season, last finished week); week = this NFL week."""
    from api import teams

    season = current[0]
    team_ids = {str(t["owner_name"]): str(t["team_id"]) for t in league_teams if t.get("owner_name")}
    rows = history_rows(client, league_id)
    try:
        live, bids = live_rows(league_id, sleeper_id, season, week,
                         [{"owner_name": t.get("owner_name"), "sleeper_roster_id": t.get("roster_id"), "sleeper_user_id": t.get("sleeper_user_id")} for t in league_teams],
                         lambda ids: teams.player_info(client, ids), contracts)
    except Exception as exc:
        print(f"ACTIVITY_LIVE_ERROR {type(exc).__name__}: {exc}", flush=True)
        live, bids = [], {}
    since = app_since(client, league_id)
    if since:  # the league runs in the app: Sleeper moves after the switch don't count, the app's own moves do
        live = [r for r in live if str(r.get("occurred_at") or "") < since]
        try:
            live += load_app_rows(client, league_id, season, since, league_teams)
        except Exception as exc:
            print(f"ACTIVITY_APP_ERROR {type(exc).__name__}", flush=True)
    rows = merge(rows, live, season)
    trades = trade_feed.group([r for r in rows if r.get("kind") == "trade"])
    if since:  # trades made in the app (Tommy: the league must be able to see all trades)
        try:
            trades += app_trades(client, league_id, season, week, league_teams, contracts)
        except Exception as exc:
            print(f"ACTIVITY_APP_TRADES_ERROR {type(exc).__name__}", flush=True)
    trade_feed.enrich(client, trades, sleeper_id, current, team_ids)
    trade_feed.add_future_cap(trades, cap_rows or [])
    items = trades + moves(rows) + drafts(rows)
    info = teams.player_info(client, {p["player_id"] for i in items if i["kind"] != "trade" for p in i.get("adds", []) + i.get("drops", []) + i.get("picks", [])})
    for i in items:
        if i["kind"] == "trade":
            continue
        i["team_id"] = team_ids.get(str(i.get("owner")))
        for p in i.get("adds", []) + i.get("drops", []) + i.get("picks", []):
            p["nfl_team"] = (info.get(p["player_id"]) or {}).get("team") or "FA"
            if "owner" in p:
                p["team_id"] = team_ids.get(str(p["owner"]))
        if i["kind"] == "move":
            for p in i["adds"]:
                if i["type"] == "waiver" and (i["week"], p["player_id"]) in bids and i["season"] == season:
                    p["bids"] = bids[(i["week"], p["player_id"])]
            for p in i["drops"]:
                hit = (dead_cap or {}).get((str(i.get("team_id")), p["player_id"])) or (dead_cap or {}).get((str(i.get("team_id")), str(p["name"]).casefold()))
                if hit and i["season"] == season:
                    p["dead_cap"] = hit["amount"]
                    p["dead_through"] = hit["through"]
    items.sort(key=lambda i: (i.get("at") or "", i["id"]), reverse=True)
    return {"items": items, "seasons": sorted({i["season"] for i in items if i["season"]}, reverse=True)}
