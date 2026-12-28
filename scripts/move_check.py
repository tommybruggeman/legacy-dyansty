"""Monday free agency check (read-only, ids only): is the window open in the database, and what could block an instant add. League AI checks: move_check."""
import os
from collections import Counter
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
print("[free_agency_open_private]", c.rpc("free_agency_open_private", {}).execute().data)
for x in c.table("league_app_transactions").select("league_id,went_live_at,enabled").execute().data:
    lid = x["league_id"]
    claims = c.table("app_waiver_claims").select("player_id,status,process_at,created_at").eq("league_id", lid).eq("status", "pending").execute().data or []
    print("[league]", str(lid)[:8], "live", bool(x.get("went_live_at")), "enabled", x.get("enabled"), "pending_bids", len(claims))
    for r in claims:
        print("   pending bid on", r["player_id"], "placed", r["created_at"], "runs", r["process_at"])
        try:
            print("     locked", c.rpc("player_locked_this_week_private", {"p_player_id": r["player_id"]}).execute().data)
        except Exception as e:
            print("     locked ?", type(e).__name__)
