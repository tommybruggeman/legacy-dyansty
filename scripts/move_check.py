"""One-time commissioner fix (Tommy, 2026-12-20, asked Claude to do it): drop 8205, add 9506 at $1 for 1 year to the
team holding 13424, and start 9506 in 13424's week 15 slot. Ids only in the log. Each step skips itself once done."""
import os
import time
from supabase import create_client

DROP, ADD, BENCH, SEASON, WEEK = "8205", "9506", "13424", 2026, 15
svc = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
bot = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_ANON_KEY"])
bot.auth.sign_in_with_password({"email": os.environ["SYNC_BOT_EMAIL"], "password": os.environ["SYNC_BOT_PASSWORD"]})
lid = next(x["league_id"] for x in svc.table("league_app_transactions").select("league_id,went_live_at").execute().data if x.get("went_live_at"))


def live(pid):
    return svc.table("contract_agreements").select("id,league_team_id").eq("league_id", lid).eq("player_id", pid) \
        .in_("status", ["active", "scheduled"]).is_("superseded_by_contract_id", "null").execute().data or []


team = live(BENCH)[0]["league_team_id"]
stamp = int(time.time())
d = live(DROP)
if d and d[0]["league_team_id"] == team:
    try:
        out = bot.rpc("release_offseason_player_authenticated", {"p_request": {
            "league_id": lid, "player_id": DROP, "league_team_id": team, "season": SEASON, "dead_cap": 0.0,
            "idempotency_key": f"manual-drop:{lid}:{SEASON}:{DROP}:{stamp}", "notes": "Commissioner drop (Sunday fix)"}}).execute().data
        print("[drop] ok", bool(out))
    except Exception as exc:
        print("[drop] FAILED", str(exc)[:300])
else:
    print("[drop] already done")
if not live(ADD):
    try:
        out = bot.rpc("acquire_offseason_player_authenticated", {"p_request": {
            "league_id": lid, "player_id": ADD, "league_team_id": team, "season": SEASON, "salary": 1.0, "years": 1,
            "acquisition_type": "commissioner_manual_add", "idempotency_key": f"manual-add:{lid}:{SEASON}:{ADD}:{stamp}",
            "notes": "Commissioner add (Sunday fix)"}}).execute().data
        print("[add] ok", bool(out))
    except Exception as exc:
        print("[add] FAILED", str(exc)[:300])
else:
    print("[add] already on a roster")
a = live(ADD)
if a and a[0]["league_team_id"] == team:
    row = svc.table("league_lineups").select("slots").eq("league_id", lid).eq("league_team_id", team).eq("season", SEASON).eq("week", WEEK).execute().data[0]
    slots = row["slots"]
    if any(s.get("player_id") == ADD for s in slots):
        print("[lineup] already starting")
    else:
        for s in slots:
            if s.get("player_id") == BENCH:
                s["player_id"] = ADD
        svc.table("league_lineups").update({"slots": slots}).eq("league_id", lid).eq("league_team_id", team).eq("season", SEASON).eq("week", WEEK).execute()
        print("[lineup] swapped")
row = svc.table("league_lineups").select("slots").eq("league_id", lid).eq("league_team_id", team).eq("season", SEASON).eq("week", WEEK).execute().data[0]
print("[final lineup]", [(s.get("slot"), s.get("player_id")) for s in row["slots"]])
print("[final] drop on team:", any(x["league_team_id"] == team for x in live(DROP)), "| add on team:", any(x["league_team_id"] == team for x in live(ADD)))
