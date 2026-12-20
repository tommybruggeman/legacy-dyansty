"""Which leagues are live in the app, names-free counts (companion to move_check)."""
import os
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
for a in c.table("league_app_transactions").select("*").execute().data or []:
    lid = a["league_id"]
    lg = (c.table("leagues").select("*").eq("id", lid).execute().data or [{}])[0]
    m = c.table("league_memberships").select("league_team_id,role").eq("league_id", lid).execute().data or []
    lu = c.table("league_lineups").select("week").eq("league_id", lid).eq("season", 2026).execute().data or []
    print("[league]", lid[:8], "is_test" if "test" in str(lg.get("name", "")).lower() else "not_test", {k: a.get(k) for k in ("enabled", "armed", "own_from_week", "went_live_at")},
          "members", len(m), "with_team", sum(1 for x in m if x["league_team_id"]), "lineup_weeks", sorted({x["week"] for x in lu}))
    for pid in ("8205", "13424", "9506"):
        r = c.table("contract_agreements").select("league_team_id,status,superseded_by_contract_id").eq("league_id", lid).eq("player_id", pid).in_("status", ["active", "scheduled"]).is_("superseded_by_contract_id", "null").execute().data
        print("   ", pid, [(str(x["league_team_id"])[:8], x["status"]) for x in r])
    team = next((x["league_team_id"] for x in (c.table("contract_agreements").select("league_team_id").eq("league_id", lid).eq("player_id", "13424").eq("status", "active").is_("superseded_by_contract_id", "null").execute().data or [])), None)
    if team:
        users = [x["user_id"] for x in c.table("league_memberships").select("user_id").eq("league_id", lid).eq("league_team_id", team).execute().data or []]
        print("    owners of benched player's team:", len(users))
        for i, u in enumerate(users):
            v = c.table("app_screen_views").select("viewed_at,kind,screen,detail,build").eq("user_id", u).gte("viewed_at", "2026-12-19T12:00:00Z").in_("kind", ["screen", "action", "fail", "error", "feedback"]).order("viewed_at").execute().data or []
            print(f"    [owner {i+1}] {len(v)} events")
            for x in v:
                d = x.get("detail") or {}
                d = {k: d[k] for k in d if k in ("api", "error", "method", "status", "ms")}
                print("      ", str(x["viewed_at"])[:19], x["build"], x["kind"], x["screen"], d)
        lw = c.table("league_lineups").select("week,slots,updated_at").eq("league_id", lid).eq("league_team_id", team).eq("season", 2026).gte("week", 15).execute().data or []
        for l in lw:
            print("    [lineup]", l["week"], l["updated_at"], [(s.get("slot"), s.get("player_id")) for s in l["slots"]])
