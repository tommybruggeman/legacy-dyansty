"""Read-only check of league_ai.news_timeline over every player on ESPN's injury table: how many news blurbs give a
return timeline, of what kind, and how it compares with ESPN's own return date. Saves nothing. NFL players only (no
league data).

    python -m scripts.news_return_check
"""
from __future__ import annotations

import os
import sys
from collections import Counter
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from league_ai import news_timeline  # noqa: E402
from league_ai.nfl_data import season_games, team_code  # noqa: E402


def main() -> int:
    from supabase import create_client
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    today = date.today()
    games = season_games(client, today.year if today.month >= 3 else today.year - 1)
    rows = client.table("nfl_injuries").select("sleeper_id, player_name, status, short_comment, long_comment, reported_at, return_date").limit(3000).execute().data or []
    ids = [str(r["sleeper_id"]) for r in rows if r.get("sleeper_id")]
    teams: dict[str, str] = {}
    for i in range(0, len(ids), 200):
        for p in client.table("nfl_players").select("sleeper_id, team").in_("sleeper_id", ids[i:i + 200]).execute().data or []:
            teams[str(p["sleeper_id"])] = p.get("team")
    kinds: Counter = Counter()
    fresh = 0
    rows = [r for r in rows if news_timeline.is_hurt(r.get("status"))]
    for r in rows:
        if r.get("reported_at") and (today - date.fromisoformat(str(r["reported_at"])[:10])).days <= news_timeline.STALE_DAYS:
            fresh += 1
        got = news_timeline.read(r.get("short_comment"), r.get("long_comment"), r.get("reported_at"), games, teams.get(str(r.get("sleeper_id"))), today, code=team_code)
        kinds[(got or {}).get("kind", "none")] += 1
        if got:
            print(f"{r.get('player_name')} [{r.get('status')}] ESPN {str(r.get('return_date') or '-')[:10]} -> {got['label']}"
                  f"{' not ' + str(got.get('not_weeks')) if got.get('not_weeks') else ''} | {(got.get('quote') or '')[:300]}")
    print(f"\n{len(rows)} injured rows, {fresh} with news in the last {news_timeline.STALE_DAYS} days: " + ", ".join(f"{k} {v}" for k, v in kinds.most_common()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
