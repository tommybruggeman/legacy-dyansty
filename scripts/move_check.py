"""Taxi rows the app reads (rookie_taxi_assignments) vs the ones roster room used to read (season_roster_assignments); ids only. League AI checks: move_check."""
import os
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in c.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
sid = c.table("league_seasons").select("id").eq("league_id", lid).eq("season", 2026).execute().data[0]["id"]
rows = c.table("rookie_taxi_assignments").select("*").eq("league_id", lid).execute().data or []
for r in rows:
    print("[rookie_taxi]", r["player_id"], str(r["league_team_id"])[:8], "season_row", r["league_season_id"] == sid, "locked", r.get("locked"), "unlocked_at", r.get("unlocked_at"))
sra = c.table("season_roster_assignments").select("roster_designation").eq("league_season_id", sid).execute().data or []
from collections import Counter
print("[season_roster_assignments 2026]", Counter(x["roster_designation"] for x in sra))
