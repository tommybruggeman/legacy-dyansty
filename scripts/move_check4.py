"""Roster counts per team vs the league's spots (ids only): is one team over, or is the limit off for everyone?"""
import os
from collections import Counter
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in c.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
slots = [s for s in c.table("league_ai_settings").select("roster_positions").eq("league_id", lid).execute().data[0]["roster_positions"] if s not in ("TAXI", "IR")]
sid = c.table("league_seasons").select("id").eq("league_id", lid).eq("season", 2026).execute().data[0]["id"]
taxi = {r["sleeper_player_id"] for r in c.table("season_roster_assignments").select("sleeper_player_id,roster_designation").eq("league_season_id", sid).eq("roster_designation", "taxi").execute().data or []}
ir = {r["sleeper_player_id"] for r in c.table("cap_adjustments").select("sleeper_player_id").eq("league_id", lid).eq("season", 2026).eq("adjustment_type", "ir_adjustment").execute().data or []}
ags = c.table("contract_agreements").select("id,player_id,league_team_id").eq("league_id", lid).eq("status", "active").is_("superseded_by_contract_id", "null").execute().data or []
act = set()
ids = [a["id"] for a in ags]
for i in range(0, len(ids), 150):
    act |= {r["contract_id"] for r in c.table("contract_seasons").select("contract_id").in_("contract_id", ids[i:i+150]).eq("season", 2026).eq("obligation_status", "active").execute().data or []}
n = Counter(a["league_team_id"][:8] for a in ags if a["id"] in act and a["player_id"] not in taxi and a["player_id"] not in ir)
print("[spots]", len(slots), "taxi", len(taxi), "ir", len(ir))
for t, k in sorted(n.items()):
    print("  team", t, k, "OVER" if k > len(slots) else "")
ev = c.table("contract_events").select("event_type,player_id,source,created_at,league_team_id").eq("league_id", lid).gte("created_at", "2026-12-14T00:00:00Z").execute().data or []
for e in ev:
    if e["league_team_id"] and e["league_team_id"].startswith("bfc43a46"):
        print("[event this team]", e["event_type"], e["player_id"], e["source"], str(e["created_at"])[:19])
