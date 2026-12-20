"""Why an owner's Sunday drop + add didn't go through (names-free: prints player ids, team markers and error codes).

    MOVE_PLAYERS="drop_id,add_id,benched_id" python -m scripts.move_check
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from supabase import create_client


def main() -> int:
    c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    drop_id, add_id, bench_id = (os.environ.get("MOVE_PLAYERS") or "8205,9506,13424").split(",")
    now = datetime.now(timezone.utc)
    print("[now]", now.isoformat())
    on = {r["league_id"]: r["enabled"] for r in c.table("league_app_transactions").select("league_id,enabled").execute().data or []}
    rows = (c.table("contract_agreements").select("*")
            .in_("player_id", [drop_id, add_id, bench_id]).in_("status", ["active", "scheduled"]).execute().data or [])
    team = None
    for r in rows:
        if r["superseded_by_contract_id"]:
            continue
        print("[contract]", r["player_id"], "league", r["league_id"][:8], "team", r["league_team_id"][:8], r["status"], str(r.get("created_at"))[:19],
              "app_moves_on" if on.get(r["league_id"]) else "app_moves_OFF")
        if r["player_id"] == bench_id and on.get(r["league_id"]):
            team, lid = r["league_team_id"], r["league_id"]
    if not team:
        print("[stop] no live team holds the benched player")
        return 1
    for pid in (drop_id, add_id, bench_id):
        p = c.table("nfl_players").select("sleeper_id,team,position,status,injury_status").eq("sleeper_id", pid).execute().data
        print("[nfl_players]", pid, p)
    games = c.table("nfl_games").select("week,gameday,gametime,home_team,away_team").eq("season", 2026).in_("week", [15, 16]).execute().data or []
    for g in games:
        if {g["home_team"], g["away_team"]} & {"DET", "TB", "IND", "KC"}:
            print("[game]", g)
    claims = c.table("app_waiver_claims").select("*").eq("league_id", lid) \
        .gte("created_at", (now - timedelta(days=6)).isoformat()).execute().data or []
    for cl in claims:
        mine = cl["league_team_id"] == team
        if mine or cl["player_id"] in (drop_id, add_id, bench_id):
            print("[claim]", "MY_TEAM" if mine else "other", cl["player_id"], cl["bid"], cl["drop_player_id"], cl["status"], cl["process_at"], cl.get("created_at"), cl.get("outcome") or cl.get("reason") or cl.get("result"))
    ev = c.table("contract_events").select("*").eq("league_id", lid) \
        .gte("created_at", (now - timedelta(days=2)).isoformat()).execute().data or []
    for e in ev:
        print("[event]", e["event_type"], e["player_id"], e["source"], str(e.get("created_at"))[:19], "MY_TEAM" if e["league_team_id"] == team else "other")
    lu = c.table("league_lineups").select("week,slots,updated_at").eq("league_id", lid).eq("league_team_id", team).gte("week", 14).execute().data or []
    for l in lu:
        print("[lineup]", l["week"], l["updated_at"], [(s.get("slot"), s.get("player_id")) for s in l["slots"]])
    allm = c.table("league_memberships").select("*").eq("league_id", lid).execute().data or []
    tr = (c.table("league_teams").select("*").eq("id", team).execute().data or [{}])[0]
    print("[team row keys]", sorted(k for k, v in tr.items() if v not in (None, "")))
    oname = tr.get("owner_name")
    for m in allm:
        print("[membership]", "team", str(m.get("league_team_id"))[:8], "role", m.get("role"),
              "owner_name_matches_this_team" if oname and (m.get("owner_name") or m.get("sleeper_username")) == oname else "",
              "THIS_TEAM" if m.get("league_team_id") == team else "")
    users = [m["user_id"] for m in allm if m.get("league_team_id") == team
             or (oname and (m.get("owner_name") or m.get("sleeper_username")) == oname)]
    lw = c.table("league_lineups").select("league_team_id,week,updated_at").eq("league_id", lid).execute().data or []
    print("[lineups in league]", sorted((str(x["league_team_id"])[:8], x["week"]) for x in lw))
    print("[owners on team]", len(users))
    since = (now - timedelta(hours=20)).isoformat()
    for i, u in enumerate(users):
        v = c.table("app_screen_views").select("viewed_at,kind,screen,detail,build,source").eq("user_id", u).gte("viewed_at", since) \
            .neq("kind", "frame").neq("kind", "tap").neq("kind", "swipe").order("viewed_at").execute().data or []
        print(f"[owner {i+1}] {len(v)} events since {since[:16]}")
        for x in v:
            d = x.get("detail") or {}
            d = {k: d[k] for k in d if k in ("api", "error", "path", "method", "status", "ms", "message", "route", "screen")}
            print("  ", str(x["viewed_at"])[:19], x["source"], x["build"], x["kind"], x["screen"], d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
