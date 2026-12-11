"""Grade the side-by-side model test (league_ai.shadow_model) and report it. Grading costs a little money.

grade : every saved pair not judged yet goes to a neutral judge (JUDGE_MODEL, a third model, so neither side judges
        itself). It sees the question, the data both answers looked up, and both answers in random order, and says
        whether they reach the same call, which is more accurate and useful, and why. The verdict is saved on the row.
report: numbers only, by question type: how often the two agree, judge wins, wrong facts, cost and speed.

    python -m league_ai.shadow_grade            # grade then report
    python -m league_ai.shadow_grade --report   # report only (free)
"""
from __future__ import annotations

import json
import os
import random
import sys
from collections import defaultdict
from typing import Any

from league_ai.shadow_model import EXPERIMENT

JUDGE_MODEL = os.getenv("SHADOW_JUDGE_MODEL", "claude-opus-5-5")
BUDGET = float(os.getenv("SHADOW_GRADE_BUDGET", "3") or 3)  # per run

JUDGE_SYSTEM = """You compare two answers a fantasy football co-GM gave an owner to the same question, using the data
the answers looked up. Decide: (1) do they reach the same call or the same facts (a different wording of the same answer
counts as same), (2) which is better: more accurate first (numbers match the data, nothing invented, nothing important
missed), then more useful (a clear call, the right reasons, short enough for a phone). Say 'tie' when neither is
clearly better. Answer with JSON."""
SCHEMA = {"type": "object", "properties": {
    "same_call": {"type": "boolean"},
    "better": {"type": "string", "enum": ["A", "B", "tie"]},
    "accuracy_gap": {"type": "string", "enum": ["none", "small", "big"]},
    "why": {"type": "string"}},
    "required": ["same_call", "better", "accuracy_gap", "why"], "additionalProperties": False}


def _rows(client: Any) -> list[dict[str, Any]]:
    rows, start = [], 0
    while True:
        page = (client.table("league_ai_experiments").select("id, league_id, created_at, question, result, cost_usd").eq("experiment", EXPERIMENT)
                .order("id").range(start, start + 999).execute().data or [])
        rows += page
        if len(page) < 1000:
            return rows
        start += 1000


def judge(sdk: Any, question: str, data: str, a: str, b: str) -> tuple[dict[str, Any], dict[str, int]]:
    from league_ai.fact_check import _usage

    resp = sdk.messages.create(model=JUDGE_MODEL, max_tokens=1500, system=JUDGE_SYSTEM,
                               messages=[{"role": "user", "content": f"QUESTION\n{question}\n\nDATA THE ANSWERS LOOKED UP\n{data[:30000]}\n\nANSWER A\n{a}\n\nANSWER B\n{b}"}],
                               output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}})
    raw = "".join(getattr(x, "text", "") for x in resp.content if getattr(x, "type", "") == "text")
    return json.loads(raw), _usage(resp)


def grade(client: Any) -> float:
    import anthropic

    from league_ai.config import api_key
    from league_ai.usage import cost_usd, record, usage_row

    sdk = anthropic.Anthropic(api_key=api_key(), timeout=120.0, max_retries=2)
    spent = 0.0
    done = 0
    for r in _rows(client):
        res = dict(r.get("result") or {})
        p, s = res.get("primary") or {}, res.get("shadow") or {}
        if res.get("judge") or not (p.get("ok") and s.get("ok") and p.get("text") and s.get("text")):
            continue
        if spent + 0.08 > BUDGET:
            print(f"[shadow] budget stop at ${spent:.2f}", flush=True)
            break
        flip = random.Random(int(r["id"])).random() < 0.5
        a, b = (s, p) if flip else (p, s)
        try:
            verdict, usage = judge(sdk, r.get("question") or "", f"{p.get('evidence') or ''}\n{s.get('evidence') or ''}", a["text"], b["text"])
        except Exception as exc:
            print(f"[shadow] judge failed ({type(exc).__name__})", flush=True)
            continue
        c = cost_usd(JUDGE_MODEL, **usage) or 0.0
        spent += c
        winner = {"A": a, "B": b}.get(verdict.get("better"))
        res["judge"] = {**verdict, "winner": winner.get("model") if winner else "tie", "judge_model": JUDGE_MODEL, "cost": round(c, 5)}
        client.table("league_ai_experiments").update({"result": res}).eq("id", r["id"]).execute()
        record(client, usage_row(league_id=r.get("league_id"), user_id=None, feature="shadow_judge", model=JUDGE_MODEL, **usage))
        done += 1
    print(f"[shadow] judged {done} pairs for ${spent:.2f}", flush=True)
    return spent


def report(client: Any) -> dict[str, Any]:
    rows = _rows(client)
    by: dict[str, dict[str, Any]] = defaultdict(lambda: {"pairs": 0, "judged": 0, "same": 0, "wins": defaultdict(int), "big_gap": 0,
                                                         "wrong": defaultdict(int), "checked": defaultdict(int), "cost": defaultdict(float),
                                                         "secs": defaultdict(float), "fail": defaultdict(int)})
    for r in rows:
        res = r.get("result") or {}
        for key in ("all", f"topic={res.get('topic')}", f"effort={res.get('effort')}"):
            b = by[key]
            b["pairs"] += 1
            for side in ("primary", "shadow"):
                x = res.get(side) or {}
                m = str(x.get("model") or side)[7:]
                if not x.get("ok"):
                    b["fail"][m] += 1
                    continue
                b["cost"][m] += x.get("cost") or 0
                b["secs"][m] += x.get("seconds") or 0
                if x.get("facts_wrong") is not None:
                    b["checked"][m] += 1
                    b["wrong"][m] += 1 if x["facts_wrong"] else 0
            j = res.get("judge")
            if j:
                b["judged"] += 1
                b["same"] += 1 if j.get("same_call") else 0
                b["wins"][str(j.get("winner"))[7:] or "tie"] += 1
                b["big_gap"] += 1 if j.get("accuracy_gap") == "big" else 0
    out: dict[str, Any] = {}
    for k, b in sorted(by.items()):
        ok = {m: b["pairs"] - b["fail"].get(m, 0) for m in set(b["cost"]) | set(b["fail"])}
        out[k] = {"pairs": b["pairs"], "judged": b["judged"],
                  "same_call": f"{b['same'] / b['judged']:.0%}" if b["judged"] else None,
                  "judge_wins": dict(b["wins"]), "big_accuracy_gaps": b["big_gap"],
                  "answers_with_a_wrong_fact": {m: f"{b['wrong'][m] / b['checked'][m]:.0%}" for m in b["checked"] if b["checked"][m]},
                  "avg_cost": {m: round(b["cost"][m] / ok[m], 4) for m in b["cost"] if ok.get(m)},
                  "avg_seconds": {m: round(b["secs"][m] / ok[m], 1) for m in b["secs"] if ok.get(m)},
                  "failed": dict(b["fail"])}
    print("[shadow] REPORT " + json.dumps(out, indent=1, sort_keys=True), flush=True)
    return out


def main(argv: list[str] | None = None) -> int:
    from supabase import create_client

    args = argv if argv is not None else sys.argv[1:]
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    if "--report" not in args:
        grade(client)
    report(client)
    return 0


if __name__ == "__main__":
    sys.exit(main())
