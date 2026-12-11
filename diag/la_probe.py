# Diagnostic: timings only (public logs). Runs on a GitHub runner.
import os, sys, time, cProfile, pstats, io
sys.path.insert(0, os.getcwd())
from supabase import create_client
from scripts import live_activity_watcher as w
from api import box_score, live_activity
c = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
r = c.table("live_activities").select("*").order("updated_at", desc=True).limit(1).execute().data[0]
t = time.time(); ctx = w.league_ctx(c, r["league_id"]); rows = w.team_rows(c, r["league_id"]); print("ctx", round(time.time()-t, 2))
def one(m):
    t = time.time(); w.fresh_scores(c, ctx); a = time.time()
    box_score.game(c, ctx, int(r["week"]), m, rows); b = time.time()
    return round(a - t, 2), round(b - a, 2)
print("first", one(int(r["matchup_id"])))
for m in range(1, 6): print("matchup", m, one(m))
time.sleep(16)
print("after 16s", one(int(r["matchup_id"])))
time.sleep(16)
pr = cProfile.Profile(); pr.enable(); print("profiled pass", [one(m) for m in range(1, 6)]); pr.disable()
s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("cumulative").print_stats(40); print(s.getvalue()[-6000:])
s = io.StringIO(); pstats.Stats(pr, stream=s).sort_stats("tottime").print_stats(15); print(s.getvalue()[-3000:])
