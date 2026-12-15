"""Freeze the bid tie order (reverse standings) for every live league whose order is missing.
The go-live step's save_priority runs own_league.sync first, which needs an owner sign-in; the regular season
standings come straight from the finished weeks, so this skips it. Prints counts only."""
import os

from supabase import create_client

from api import go_live, league
from season_engine.resolver import SeasonResolver

client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
for n, row in enumerate(client.table("league_app_transactions").select("league_id").eq("enabled", True).execute().data or [], 1):
    lid = str(row["league_id"])
    have = client.table("waiver_priority").select("league_team_id").eq("league_id", lid).execute().data or []
    active = SeasonResolver(client).get_active_season(lid)
    sid = str(active.sleeper_league_id or "")
    if have or not sid:
        print(f"league {n}: {len(have)} priority rows already, skipped")
        continue
    teams = client.table("league_teams").select("id,sleeper_roster_id").eq("league_id", lid).execute().data or []
    rows = go_live.priority_rows(teams, league.standings(sid, {}, None)["rows"])
    saved = client.rpc("set_waiver_priority", {"p_league_id": lid, "p_rows": rows}).execute().data if rows else 0
    print(f"league {n}: {len(rows)} teams ranked, saved {saved}")
