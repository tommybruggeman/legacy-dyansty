"""Sleeper's last roster per team (counts only) vs ours: taxi and IR players."""
import os
import requests
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in c.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
s = c.table("league_seasons").select("*").eq("league_id", lid).eq("season", 2026).execute().data[0]
sl = s.get("sleeper_league_id")
lg = requests.get(f"https://api.sleeper.app/v1/league/{sl}", timeout=20).json()
pos = lg.get("roster_positions") or []
print("[sleeper positions]", len(pos), {p: pos.count(p) for p in set(pos)}, "taxi_slots", (lg.get("settings") or {}).get("taxi_slots"), "reserve_slots", (lg.get("settings") or {}).get("reserve_slots"))
teams = {t["sleeper_roster_id"]: t["id"][:8] for t in c.table("league_teams").select("id,sleeper_roster_id").eq("league_id", lid).execute().data}
for r in requests.get(f"https://api.sleeper.app/v1/league/{sl}/rosters", timeout=20).json():
    tid = teams.get(r["roster_id"]) or teams.get(str(r["roster_id"]))
    print("  team", tid, "players", len(r.get("players") or []), "taxi", r.get("taxi") or [], "reserve", r.get("reserve") or [])
