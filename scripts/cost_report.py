"""What the league costs to run: AI spend from league_ai_usage plus Supabase sizes and activity counts.

Run by League AI checks (check: cost_report). The repo and its Actions logs are public, so this prints
numbers only: totals by month, feature and model, and counts of owners; never names, emails or ids.

    python -m scripts.cost_report
"""
from __future__ import annotations

import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from supabase import create_client


def _all(query, size: int = 1000) -> list[dict]:
    rows, start = [], 0
    while True:
        page = query.range(start, start + size - 1).execute().data or []
        rows += page
        if len(page) < size:
            return rows
        start += size


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def ai_spend(client) -> None:
    rows = _all(client.table("league_ai_usage").select(
        "created_at,feature,model,cost_usd,user_id,league_id,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,web_searches,batch,ok").order("id"))
    print(f"[cost] league_ai_usage rows: {len(rows)}")
    if not rows:
        return
    leagues = {r.get("league_id") for r in rows}
    print(f"[cost] distinct leagues in usage: {len(leagues)} (incl. none: {None in leagues})")
    unpriced = [r for r in rows if r.get("cost_usd") is None]
    print(f"[cost] rows with no price: {len(unpriced)} models={sorted({r.get('model') or '?' for r in unpriced})}")
    first, last = min(r["created_at"] for r in rows), max(r["created_at"] for r in rows)
    print(f"[cost] first {first[:10]} last {last[:10]}")

    by_month: dict[str, dict] = defaultdict(lambda: {"cost": 0.0, "calls": 0, "users": set(), "chat": 0})
    by_feat: dict[str, dict] = defaultdict(lambda: {"cost": 0.0, "calls": 0})
    by_feat_month: dict[tuple[str, str], float] = defaultdict(float)
    by_model: dict[str, dict] = defaultdict(lambda: {"cost": 0.0, "calls": 0})
    by_day: dict[str, float] = defaultdict(float)
    for r in rows:
        m, c = r["created_at"][:7], _f(r.get("cost_usd"))
        f = r.get("feature") or "?"
        by_month[m]["cost"] += c
        by_month[m]["calls"] += 1
        if r.get("user_id"):
            by_month[m]["users"].add(r["user_id"])
        if f == "chat":
            by_month[m]["chat"] += 1
        by_feat[f]["cost"] += c
        by_feat[f]["calls"] += 1
        by_feat_month[(f, m)] += c
        by_model[r.get("model") or "?"]["cost"] += c
        by_model[r.get("model") or "?"]["calls"] += 1
        by_day[r["created_at"][:10]] += c

    total = sum(v["cost"] for v in by_month.values())
    print(f"\n[cost] AI TOTAL ${total:,.2f} over {len(rows)} calls")
    print("[cost] by month: month | cost | calls | chat calls | users with calls")
    for m in sorted(by_month):
        v = by_month[m]
        print(f"  {m} | ${v['cost']:,.2f} | {v['calls']} | {v['chat']} | {len(v['users'])}")
    months = sorted(by_month)
    print("\n[cost] by feature (all time): feature | cost | calls | per call | " + " | ".join(months))
    for f, v in sorted(by_feat.items(), key=lambda kv: -kv[1]["cost"]):
        per = v["cost"] / v["calls"] if v["calls"] else 0
        print(f"  {f} | ${v['cost']:,.2f} | {v['calls']} | ${per:.4f} | " + " | ".join(f"${by_feat_month[(f, m)]:.2f}" for m in months))
    print("\n[cost] by model: model | cost | calls")
    for k, v in sorted(by_model.items(), key=lambda kv: -kv[1]["cost"]):
        print(f"  {k} | ${v['cost']:,.2f} | {v['calls']}")

    now = datetime.now(timezone.utc)
    for days in (7, 30):
        since = (now - timedelta(days=days)).strftime("%Y-%m-%d")
        s = sum(c for d, c in by_day.items() if d >= since)
        print(f"[cost] last {days} days: ${s:,.2f}")
    print("[cost] last 21 days by day:")
    for d in sorted(by_day)[-21:]:
        print(f"  {d} ${by_day[d]:.2f}")

    # per-user spread, unnamed: how uneven is chat use?
    per_user: dict[str, float] = defaultdict(float)
    since30 = (now - timedelta(days=30)).strftime("%Y-%m-%d")
    for r in rows:
        if r.get("user_id") and r["created_at"][:10] >= since30:
            per_user[r["user_id"]] += _f(r.get("cost_usd"))
    spread = sorted(per_user.values(), reverse=True)
    print(f"[cost] last 30 days, spend per owner with calls (unnamed, high to low): " + ", ".join(f"${v:.2f}" for v in spread))


def chat_breakdown(client) -> None:
    """Where GM chat money goes: by question topic and effort, and reading vs writing (numbers only)."""
    from league_ai.usage import PRICES
    rows = _all(client.table("league_ai_usage").select(
        "created_at,feature,model,effort,topic,cost_usd,input_tokens,output_tokens,cache_read_tokens,cache_write_tokens,tool_calls,rounds,user_id").eq("feature", "chat").order("id"))
    if not rows:
        return
    print(f"\n[chat] {len(rows)} chat answers")
    by: dict[str, dict] = defaultdict(lambda: {"n": 0, "cost": 0.0})
    parts = defaultdict(float)
    toks = defaultdict(int)
    tools: dict[str, int] = defaultdict(int)
    ntools, rounds = [], []
    for r in rows:
        c = _f(r.get("cost_usd"))
        for key in (f"topic={r.get('topic') or '?'}", f"effort={r.get('effort') or '?'}", f"model={r.get('model')}"):
            by[key]["n"] += 1
            by[key]["cost"] += c
        pr = PRICES.get(r.get("model") or "")
        if pr:
            parts["fresh input (new words read)"] += (r.get("input_tokens") or 0) * pr[0] / 1e6
            parts["output (thinking + answer)"] += (r.get("output_tokens") or 0) * pr[1] / 1e6
            parts["cache write (first read of pack)"] += (r.get("cache_write_tokens") or 0) * pr[2] / 1e6
            parts["cache read (re-read pack)"] += (r.get("cache_read_tokens") or 0) * pr[3] / 1e6
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
            toks[k] += r.get(k) or 0
        tc = r.get("tool_calls") or []
        ntools.append(len(tc))
        rounds.append(r.get("rounds") or 0)
        for t in tc:
            tools[str(t)] += 1
    for k in sorted(by, key=lambda k: (k.split("=")[0], -by[k]["cost"])):
        v = by[k]
        print(f"  {k} | {v['n']} answers | ${v['cost']:.2f} | ${v['cost'] / v['n']:.3f} each")
    tot = sum(parts.values()) or 1
    print("[chat] cost by token type:")
    for k, v in sorted(parts.items(), key=lambda kv: -kv[1]):
        print(f"  {k}: ${v:.2f} ({v / tot:.0%})")
    n = len(rows)
    print("[chat] avg tokens per answer: " + ", ".join(f"{k} {toks[k] / n:,.0f}" for k in toks))
    print(f"[chat] avg tool calls {sum(ntools) / n:.1f}, avg rounds {sum(rounds) / n:.1f}, answers with 0 tools {sum(1 for x in ntools if not x)}")
    print("[chat] tool use counts: " + ", ".join(f"{k} {v}" for k, v in sorted(tools.items(), key=lambda kv: -kv[1])[:25]))


def storage(client) -> None:
    for bucket in ("replays",):
        try:
            total, files, stack = 0, 0, [""]
            while stack and files < 200_000:
                prefix = stack.pop()
                off = 0
                while True:
                    items = client.storage.from_(bucket).list(prefix, {"limit": 1000, "offset": off}) or []
                    for it in items:
                        name = f"{prefix}/{it['name']}" if prefix else it["name"]
                        meta = it.get("metadata")
                        if meta is None or it.get("id") is None:
                            stack.append(name)
                        else:
                            files += 1
                            total += int(meta.get("size") or 0)
                    if len(items) < 1000:
                        break
                    off += 1000
            print(f"[cost] storage bucket {bucket}: {files} files, {total / 1e6:,.1f} MB")
        except Exception as exc:
            print(f"[cost] storage bucket {bucket}: can't list ({type(exc).__name__})")
    try:
        bks = client.storage.list_buckets()
        print(f"[cost] buckets: {len(bks)}")
    except Exception as exc:
        print(f"[cost] buckets: can't list ({type(exc).__name__})")


def table_counts(client) -> None:
    for t in ("app_screen_views", "league_ai_usage", "live_stat_lines", "final_stat_lines", "league_history_events", "nfl_player_stats",
              "nfl_prospects", "league_ai_experiments", "app_feedback"):
        try:
            n = client.table(t).select("*", count="exact").limit(1).execute().count
            print(f"[cost] rows in {t}: {n:,}")
        except Exception as exc:
            print(f"[cost] rows in {t}: n/a ({type(exc).__name__})")


def owners_active(client) -> None:
    now = datetime.now(timezone.utc)
    try:
        since = (now - timedelta(days=30)).isoformat()
        rows = _all(client.table("app_screen_views").select("user_id,source").gte("viewed_at", since).order("id"))
        users = {r["user_id"] for r in rows if r.get("user_id")}
        print(f"[cost] owners active in app/website last 30 days: {len(users)} ({len(rows):,} events)")
    except Exception as exc:
        print(f"[cost] active owners: n/a ({type(exc).__name__})")
    try:
        leagues = client.table("leagues").select("id", count="exact").limit(1).execute().count
        print(f"[cost] league rows: {leagues}")
    except Exception as exc:
        print(f"[cost] league rows: n/a ({type(exc).__name__})")


def main() -> int:
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    ai_spend(client)
    chat_breakdown(client)
    print()
    owners_active(client)
    table_counts(client)
    storage(client)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
