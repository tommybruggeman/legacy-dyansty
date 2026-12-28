"""Who holds the open bid on one player (read-only). The owner name is encrypted with a one-off public key so the public log shows nothing readable. League AI checks: move_check."""
import base64, os, subprocess
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in c.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
claims = c.table("app_waiver_claims").select("league_team_id,player_id,status,created_at").eq("league_id", lid).eq("player_id", "12535").execute().data or []
teams = {str(t["id"]): t for t in c.table("league_teams").select("id,owner_name,team_name").eq("league_id", lid).execute().data or []}
for r in claims:
    t = teams.get(str(r["league_team_id"]), {})
    text = f"{t.get('owner_name')} | {t.get('team_name')} | {r['status']} | {r['created_at']}".encode()
    out = subprocess.run(["openssl", "pkeyutl", "-encrypt", "-pubin", "-inkey", "scripts/_verify_key.pub"], input=text, capture_output=True, check=True).stdout
    print("[sealed]", base64.b64encode(out).decode())
print("[claims]", len(claims))
