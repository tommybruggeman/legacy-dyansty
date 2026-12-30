"""Cheaper-model test: can simple lookup questions go to Haiku instead of Sonnet without losing accuracy? Costs money.

Each simple question (built from this week's real rosters, like answer_eval) is answered by the current GM model and
by ROUTE_MODEL. Both answers are fact checked (league_ai.fact_check) and a blind judge picks the more accurate and
useful one. It also measures how big each tool's output is, to see what trimming tool data would save.

Nothing is written to owners' chats, notes or track records. The public Actions log gets numbers only (no names,
no answers); the full answers go to league_ai_experiments ('route_eval_v1') under the system user.

    EVAL_BUDGET=3 python -m league_ai.route_eval
"""
from __future__ import annotations

import json
import os
import random
import sys
import time
import uuid
from collections import defaultdict
from typing import Any, Mapping

from league_ai.answer_eval import JUDGE_MODEL, STAND_IN, SYSTEM_USER, _quiet, _state, judge

EXPERIMENT = "route_eval_v1"
BUDGET = float(os.environ.get("EVAL_BUDGET", "3") or 3)
OWNERS = int(os.environ.get("EVAL_OWNERS", "2") or 2)
CHEAP = os.environ.get("ROUTE_MODEL", "claude-haiku-5-5")
PAIR_MAX = 0.30  # the most one simple question (both answers, checks, judge) should cost
HARD_PAIR_MAX = 0.50
MAX_QUESTIONS = int(os.environ.get("EVAL_MAX", "0") or 0)  # 0 = no cap
WITH_HARD = os.environ.get("EVAL_HARD", "0") == "1"  # also judgment questions (start/sit, trades, contracts) from answer_eval


def questions(mine: Mapping[str, Any], rankings: list[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """(kind, question) lookups an owner might ask; answers live in the app's own data."""
    lineup = [dict(p) for p in mine.get("week_lineup") or []]
    top = sorted(lineup, key=lambda p: -float(p.get("pts") or 0))
    p1 = top[0]["name"] if top else "my best player"
    p2 = top[2]["name"] if len(top) > 2 else p1
    p3 = top[-1]["name"] if top else p1
    others = [r for r in rankings if r.get("team_id") != mine.get("team_id")]
    other = others[len(others) // 3]["owner"] if others else "the league leader"
    return [
        ("cap", "How much cap space do I have this season and next season?"),
        ("contract", f"How much is {p1} paid and when does his contract end?"),
        ("matchup", "Who am I playing this week and what's their projected score?"),
        ("standings", "What's my record and where am I in the standings?"),
        ("stats", f"How many points did {p2} score last week?"),
        ("injury", f"Is {p3} injured or questionable this week?"),
        ("picks", "What draft picks do I own?"),
        ("roster", "Who's my most expensive player?"),
        ("other_team", f"Who are {other}'s running backs?"),
        ("leaders", "Who are the top 5 scoring quarterbacks in our league this season?"),
        ("rules", "How many points do we get per reception?"),
        ("schedule", f"When does {p1} play this week?"),
    ]


def main() -> int:
    import anthropic
    from supabase import create_client
    from dataclasses import replace

    from api import front_office as fo_api
    from league_ai import fact_check, runtime
    from league_ai.config import api_key, load_config
    from league_ai.front_office import week_context
    from league_ai.routing import effort_for, topic
    from league_ai.service import LeagueDataSources, answer
    from league_ai.sleeper_roster import fill_from_sleeper
    from league_ai.usage import cost_usd

    os.environ["LEAGUE_AI_IDEA_LOG"] = "off"
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    sdk = anthropic.Anthropic(api_key=api_key(), timeout=120.0, max_retries=2)
    seasons = client.table("league_seasons").select("league_id, season").eq("is_active", True).order("season", desc=True).limit(1).execute().data or []
    if not seasons:
        print("no active league season")
        return 0
    lid, season = str(seasons[0]["league_id"]), int(seasons[0]["season"])
    league = next(iter(client.table("leagues").select("id, sleeper_league_id").eq("id", lid).limit(1).execute().data or []), {})
    sid = str(league.get("sleeper_league_id") or "")
    base = load_config().model
    shared = fill_from_sleeper(client, _state(client, lid, season), sid, lid) if sid else _state(client, lid, season)
    teams = client.table("league_teams").select("id, owner_name, team_name, sleeper_roster_id").eq("league_id", lid).execute().data or []
    random.Random(season).shuffle(teams)
    picked: list[tuple[Any, Any, Any, list[tuple[str, str]]]] = []
    for t in teams:
        if len(picked) >= OWNERS:
            break
        o = runtime.Owner(user_id=str(uuid.uuid5(uuid.UUID(STAND_IN), str(t["id"]))), league_id=lid, league_team_id=str(t["id"]), season=season,
                          owner_name=t.get("owner_name") or "Owner", team_name=t.get("team_name") or "Team")
        try:
            s = fo_api.Session(client, o, sid)
            s.state = lambda: shared
            fo = s.front_office()
            mine = next((r for r in fo.get("rankings") or [] if str(r.get("team_id")) == o.league_team_id), None)
            if mine:
                qs = questions(mine, fo.get("rankings") or [])
                if WITH_HARD:
                    from league_ai.answer_eval import candidates
                    hard = [(k, c[0]["q"]) for k, c in candidates(mine, fo.get("rankings") or []).items() if c]
                    hard += [("start_sit", c["q"]) for c in (candidates(mine, fo.get("rankings") or []).get("start_sit") or [])[1:3]]
                    mixed: list[tuple[str, str]] = []
                    for i in range(max(len(qs), len(hard))):  # alternate so a budget stop still leaves a mix
                        mixed += qs[i:i + 1] + hard[i:i + 1]
                    qs = mixed
                picked.append((o, s, fo, qs))
        except Exception as exc:
            print(f"skip an owner: {type(exc).__name__}", flush=True)
    print(f"{len(picked)} owners x {len(picked[0][3]) if picked else 0} questions, {base} vs {CHEAP}, budget ${BUDGET:.2f}", flush=True)

    spent = 0.0
    items: list[dict[str, Any]] = []
    tool_chars: dict[str, list[int]] = defaultdict(list)

    def ask(o: Any, s: Any, fo: Any, q: str, model: str) -> dict[str, Any]:
        nonlocal spent
        tools = runtime.chat_tools(client, o, state=s.state(), rules=s.rules(), league=s.league, week=s.week(), positions=s.positions,
                                   playoff_week=s.playoff_start, question=lambda: q, conversation_id=lambda: None,
                                   odds=lambda: fo_api._gm_odds(s, fo), extra=[fo_api.matchup_tool(s, fo)])
        ran = _quiet(tools)
        cfg = replace(load_config(), model=model)
        t0 = time.monotonic()
        wc = week_context(fo, o.owner_name)
        res = answer(question=q, history=[], asker=o.asker(), sources=LeagueDataSources(client=client, league_id=lid, season=season), tools=tools,
                     client=runtime.ClaudeClient(cfg), pack=s.pack(), week_context=runtime.with_question_focus(wc, q), turn_effort=effort_for(q))
        tr = res.trace.as_dict()
        cost = cost_usd(model, input_tokens=tr["input_tokens"], output_tokens=tr["output_tokens"],
                        cache_read_tokens=tr["cache_read_tokens"], cache_write_tokens=tr["cache_creation_tokens"]) or 0.0
        fc = fact_check.check(res.text, pack=res.pack or s.pack(), evidence=res.evidence, week_context=wc, sdk_client=sdk) if res.ok else None
        check_cost = (cost_usd(fact_check.MODEL, **fc.usage) or 0.0) if fc and fc.ran else 0.0
        spent += cost + check_cost
        for e in res.evidence or []:
            tool_chars[str(e.get("tool"))].append(len(json.dumps(e.get("result"), default=str)))
        return {"model": model, "ok": res.ok, "error": res.error_code, "answer": res.text, "cost": round(cost, 5), "seconds": round(time.monotonic() - t0, 1),
                "tools": list(ran), "facts_wrong": len(fc.problems) if fc and fc.ran else None, "problems": fc.problems if fc else [],
                "tokens": {k: tr.get(k) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")},
                "data": "\n".join(f"{e.get('tool')}: {str(e.get('result'))[:3000]}" for e in res.evidence)}

    n = 0
    for o, s, fo, qs in picked:
        for kind, q in qs:
            n += 1
            hard_kind = kind in ("start_sit", "trade_find", "trade_target", "buy_sell", "contract", "pickup", "playoffs", "owner_style")
            if MAX_QUESTIONS and n > MAX_QUESTIONS:
                print(f"question cap reached ({MAX_QUESTIONS})", flush=True)
                break
            if spent + (HARD_PAIR_MAX if hard_kind else PAIR_MAX) > BUDGET:
                print(f"budget stop before question {n}: spent ${spent:.2f}", flush=True)
                break
            item: dict[str, Any] = {"n": n, "kind": kind, "hard": hard_kind, "question": q, "router_topic": topic(q), "router_effort": effort_for(q), "answers": []}
            for model in (base, CHEAP):
                try:
                    item["answers"].append(ask(o, s, fo, q, model))
                except Exception as exc:
                    item["answers"].append({"model": model, "ok": False, "error": type(exc).__name__})
            if all(a.get("ok") for a in item["answers"]):
                flip = random.Random(n).random() < 0.5
                a, b = item["answers"][::-1] if flip else item["answers"]
                try:
                    better, usage = judge(sdk, q, (a.get("data") or "") + "\n" + (b.get("data") or ""), a["answer"], b["answer"])
                    spent += cost_usd(JUDGE_MODEL, **usage) or 0.0
                    w = {"A": a, "B": b}.get(better)
                    item["winner"] = w["model"] if w else "tie"
                except Exception as exc:
                    item["winner"] = f"judge failed ({type(exc).__name__})"
            items.append(item)
            line = " | ".join(f"{x['model'][7:]} ok={x.get('ok')}{'' if x.get('ok') else ' err=' + str(x.get('error'))} wrong={x.get('facts_wrong')} ${x.get('cost', 0):.4f} {x.get('seconds')}s tools={len(x.get('tools') or [])}"
                              for x in item["answers"])
            print(f"{n:>2}. {kind:<10} router={item['router_topic']}/{item['router_effort']} | {line} | winner={str(item.get('winner'))[7:]} | total ${spent:.2f}", flush=True)
        else:
            continue
        break

    for it in items:  # keep the saved row small: the judge already used the raw tool data
        for a in it.get("answers") or []:
            a.pop("data", None)
    summary = summarize(items)
    summary["tool_output_chars"] = {k: {"calls": len(v), "avg_chars": round(sum(v) / len(v)), "approx_tokens": round(sum(v) / len(v) / 4)}
                                    for k, v in sorted(tool_chars.items(), key=lambda kv: -sum(kv[1]))}
    print("SUMMARY " + json.dumps(summary, sort_keys=True, indent=1), flush=True)
    try:
        client.table("league_ai_experiments").insert({"league_id": lid, "user_id": SYSTEM_USER, "experiment": EXPERIMENT,
                                                      "question": f"route eval {time.strftime('%Y-%m-%d')}",
                                                      "result": {"summary": summary, "items": items}, "cost_usd": round(spent, 4)}).execute()
    except Exception as exc:
        print(f"save failed: {type(exc).__name__}", flush=True)
    return 0


def summarize(items: list[Mapping[str, Any]]) -> dict[str, Any]:
    by: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for it in items:
        for a in it.get("answers") or []:
            by[str(a.get("model"))].append(a)
    out: dict[str, Any] = {}
    for model, rows in by.items():
        ok = [r for r in rows if r.get("ok")]
        checked = [r for r in ok if r.get("facts_wrong") is not None]
        out[model] = {"answers": len(rows), "ok": len(ok),
                      "clean_share": round(sum(1 for r in checked if not r["facts_wrong"]) / len(checked), 3) if checked else None,
                      "wrong_per_answer": round(sum(r["facts_wrong"] for r in checked) / len(checked), 3) if checked else None,
                      "avg_cost": round(sum(r.get("cost") or 0 for r in ok) / len(ok), 5) if ok else None,
                      "avg_seconds": round(sum(r.get("seconds") or 0 for r in ok) / len(ok), 1) if ok else None,
                      "avg_words": round(sum(len((r.get("answer") or "").split()) for r in ok) / len(ok)) if ok else None}
    wins: dict[str, int] = defaultdict(int)
    for it in items:
        if it.get("winner"):
            wins[str(it["winner"])] += 1
    out["judge_wins"] = dict(wins)
    by_kind: dict[str, str] = {it["kind"] + f"#{it['n']}": str(it.get("winner")) for it in items}
    out["winner_by_question"] = by_kind
    kinds: dict[str, dict[str, Any]] = defaultdict(lambda: {"n": 0, "wins": defaultdict(int), "wrong": defaultdict(int), "cost": defaultdict(float), "secs": defaultdict(float)})
    for it in items:
        k = kinds[str(it.get("kind"))]
        k["n"] += 1
        if it.get("winner"):
            k["wins"][str(it["winner"])[7:]] += 1
        for a in it.get("answers") or []:
            m = str(a.get("model"))[7:]
            k["wrong"][m] += a.get("facts_wrong") or 0
            k["cost"][m] += a.get("cost") or 0
            k["secs"][m] += a.get("seconds") or 0
    out["by_kind"] = {name: {"questions": v["n"], "judge": dict(v["wins"]), "wrong_facts": dict(v["wrong"]),
                             "avg_cost": {m: round(c / v["n"], 4) for m, c in v["cost"].items()},
                             "avg_seconds": {m: round(t / v["n"], 1) for m, t in v["secs"].items()}} for name, v in sorted(kinds.items())}
    return out


if __name__ == "__main__":
    sys.exit(main())
