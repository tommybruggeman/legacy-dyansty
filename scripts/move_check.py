"""One team's contracts for three players + its week 15 lineup (ids only). League AI checks: move_check."""
import os
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in c.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
for pid in ("8205", "9506", "13424"):
    r = c.table("contract_agreements").select("league_team_id,status,superseded_by_contract_id,updated_at").eq("league_id", lid).eq("player_id", pid).order("updated_at", desc=True).limit(3).execute().data
    print("[contract]", pid, [(str(x["league_team_id"])[:8], x["status"], bool(x["superseded_by_contract_id"]), str(x["updated_at"])[:19]) for x in r])
for l in c.table("league_lineups").select("league_team_id,week,slots,updated_at").eq("league_id", lid).eq("season", 2026).eq("week", 15).execute().data:
    if str(l["league_team_id"]).startswith("bfc43a46"):
        print("[lineup]", l["updated_at"], [(s.get("slot"), s.get("player_id")) for s in l["slots"]])
ev = c.table("contract_events").select("event_type,player_id,source,created_at").eq("league_id", lid).in_("player_id", ["8205", "9506"]).gte("created_at", "2026-12-20T00:00:00Z").execute().data
print("[events today]", ev)
