"""Roster room for one team, counted the way the app sheet and the database each count it (ids only)."""
import os
from supabase import create_client

c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
lid = next(x["league_id"] for x in c.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))
team = c.table("contract_agreements").select("league_team_id").eq("league_id", lid).eq("player_id", "13424").eq("status", "active").is_("superseded_by_contract_id", "null").execute().data[0]["league_team_id"]
slots = c.table("league_ai_settings").select("roster_positions").eq("league_id", lid).execute().data[0]["roster_positions"]
print("[slots]", len(slots), slots)
sid = c.table("league_seasons").select("id").eq("league_id", lid).eq("season", 2026).execute().data[0]["id"]
des = {r["sleeper_player_id"]: r["roster_designation"] for r in c.table("season_roster_assignments").select("sleeper_player_id,roster_designation").eq("league_season_id", sid).execute().data or []}
ir = {r["sleeper_player_id"] for r in c.table("cap_adjustments").select("sleeper_player_id").eq("league_id", lid).eq("season", 2026).eq("adjustment_type", "ir_adjustment").execute().data or []}
ags = c.table("contract_agreements").select("id,player_id,status").eq("league_id", lid).eq("league_team_id", team).in_("status", ["active", "scheduled"]).is_("superseded_by_contract_id", "null").execute().data or []
seas = {r["contract_id"]: r for r in c.table("contract_seasons").select("contract_id,season,obligation_status,salary,cap_hit").in_("contract_id", [a["id"] for a in ags]).eq("season", 2026).execute().data or []}
n = 0
for a in ags:
    s = seas.get(a["id"]) or {}
    counts = a["status"] == "active" and s.get("obligation_status") == "active" and des.get(a["player_id"]) != "taxi" and a["player_id"] not in ir
    n += counts
    print("  ", a["player_id"], a["status"], s.get("obligation_status"), s.get("cap_hit") or s.get("salary"), "desig", des.get(a["player_id"]), "IRadj" if a["player_id"] in ir else "", "COUNTS" if counts else "")
print("[db roster_room]", len([x for x in slots if x not in ("TAXI", "IR")]) - n)
try:
    st = c.rpc("read_canonical_team_state_service", {"p_request": {"league_id": lid, "season": 2026, "league_team_id": team}}).execute().data
    rows = [r for r in st.get("roster", []) if str(r.get("league_team_id")) == team and r.get("contract_agreement_id")]
    print("[app roster rows]", len(rows), "no designation:", sum(1 for r in rows if (r.get("roster_designation") or "").lower() not in ("taxi", "ir")))
    for r in rows:
        print("   app", r.get("sleeper_player_id"), r.get("roster_designation"))
except Exception as exc:
    print("[app state] failed", type(exc).__name__, str(exc)[:200])
