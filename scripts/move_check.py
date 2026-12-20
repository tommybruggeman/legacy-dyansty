"""Was the old commissioner drop key already used for one player this season? (ids only)"""
import os
from supabase import create_client
svc = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in svc.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
r = svc.table("contract_events").select("event_type,source,created_at,league_team_id").eq("idempotency_key", f"manual-drop:{lid}:2026:8205").execute().data
print("[old key used]", [(x["event_type"], x["source"], str(x["created_at"])[:19], str(x["league_team_id"])[:8]) for x in r])
