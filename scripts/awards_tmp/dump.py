"""READ-ONLY dump of the tables the season awards need. Writes awards-dump.json.tmp (gitignored) next to this file.
Run from the repo root:  python3 awards_dump.py.tmp
Only SELECTs. Prints table names and row counts only."""
import json, os, sys
sys.path.insert(0, os.getcwd())
from pipeline.nfl_data.common import service_client

c = service_client()
out = {}

def rows(table, cols="*", **eq):
    data, start = [], 0
    while True:
        q = c.table(table).select(cols)
        for k, v in eq.items():
            q = q.in_(k, v) if isinstance(v, list) else q.eq(k, v)
        b = q.range(start, start + 999).execute().data or []
        data += b
        if len(b) < 1000:
            return data
        start += 1000

def grab(name, table, cols="*", **eq):
    try:
        out[name] = rows(table, cols, **eq)
        print(f"{name}: {len(out[name])}", flush=True)
    except Exception as e:
        out[name] = None
        print(f"{name}: FAILED {type(e).__name__}", flush=True)

grab("leagues", "leagues")
ids = [l["id"] for l in out["leagues"] or [] if not l.get("is_test")]
for t in ["league_matchups", "league_history_events", "league_season_results", "league_ai_odds_history", "league_lineups",
          "app_waiver_claims", "faab_ledger", "contract_agreements", "contracts", "contract_events", "league_rules",
          "league_draft_results", "league_app_transactions", "league_ai_settings"]:
    grab(t, t, league_id=ids)
cids = [a["id"] for a in out.get("contract_agreements") or []]
cs = []
try:
    for i in range(0, len(cids), 200):
        cs += rows("contract_seasons", "*", contract_id=cids[i:i + 200])
    print(f"contract_seasons: {len(cs)}")
except Exception as e:
    print(f"contract_seasons: FAILED {type(e).__name__}")
out["contract_seasons"] = cs
pids = set()
for e in out.get("league_history_events") or []:
    if e.get("player_id"):
        pids.add(str(e["player_id"]))
    for k in ("starters", "bench"):
        for p in (e.get("details") or {}).get(k) or []:
            if p.get("id"):
                pids.add(str(p["id"]))
for a in out.get("contract_agreements") or []:
    if a.get("sleeper_player_id"):
        pids.add(str(a["sleeper_player_id"]))
pl = []
try:
    pl_ids = sorted(pids)
    for i in range(0, len(pl_ids), 300):
        pl += rows("sleeper_players", "sleeper_id,full_name,position,team,years_exp,age", sleeper_id=pl_ids[i:i + 300])
    print(f"sleeper_players: {len(pl)}")
except Exception as e:
    print(f"sleeper_players: FAILED {type(e).__name__}")
out["players"] = pl
with open("awards-dump.json.tmp", "w") as f:
    json.dump(out, f, default=str)
print("wrote awards-dump.json.tmp", os.path.getsize("awards-dump.json.tmp"), "bytes")
