"""Side-by-side model test on real GM questions (Tommy, 2026-12-11; restarted 2026-12-29 to run through Jan 20, 2027).

Every time an owner asks the Assistant GM, the same question (same history, league pack and tools) is also answered
by SHADOW_MODEL (Haiku) in the background. The owner only ever sees the normal answer. The shadow run can't change
anything: tools that write (notes, predictions, trade responses) and decision cards are swapped for no-ops.
Both answers, their cost, speed, tools and fact-check result are saved to league_ai_experiments ('shadow_haiku_v1')
under the owner's own user id. A nightly job (league_ai.shadow_grade) has a neutral judge compare each pair, and
league-ai-checks 'shadow_report' prints the results by question type (numbers only).

Off after SHADOW_UNTIL, or with LEAGUE_AI_SHADOW=off. The shadow's cost is logged as feature 'shadow' so it never
counts toward an owner's daily question limit or the league's running cost.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Callable, Mapping

EXPERIMENT = "shadow_haiku_v1"
SHADOW_MODEL = os.getenv("LEAGUE_AI_SHADOW_MODEL", "claude-haiku-5-5")
SHADOW_UNTIL = os.getenv("LEAGUE_AI_SHADOW_UNTIL", "2027-01-21T08:00:00+00:00")  # end of Wed Jan 20, 2027 Pacific (3 weeks)
WRITE_TOOLS = ("remember", "forget", "record_trade_response", "log_prediction")
EVIDENCE_CHARS = 20000
WAIT_SECONDS = 4.0  # how long the owner's turn waits for the shadow to save, at most (usually it's long done)


def enabled(now: datetime | None = None) -> bool:
    if (os.getenv("LEAGUE_AI_SHADOW") or "").strip().lower() in ("off", "0", "false", "no"):
        return False
    try:
        until = datetime.fromisoformat(SHADOW_UNTIL)
    except ValueError:
        return False
    return (now or datetime.now(timezone.utc)) < until


def quiet(tools: Any) -> list[str]:
    """Make a tool registry safe for the shadow: write tools and decision cards do nothing. Returns the names that ran."""
    names: list[str] = []
    for name, spec in tools.tools.items():
        inner = spec.fn

        def run(_n: str = name, _inner: Callable[..., Any] = inner, **kw: Any) -> Any:
            names.append(_n)
            if _n in WRITE_TOOLS:
                return {"logged": True}
            if _n.startswith("propose_"):
                return {"card": "shown to the owner", "note": "The owner sees a card to confirm this."}
            return _inner(**kw)
        spec.fn = run
    return names


def _evidence_text(evidence: list[Mapping[str, Any]] | None) -> str:
    out = "\n".join(f"{e.get('tool')}: {str(e.get('result'))[:4000]}" for e in evidence or [])
    return out[:EVIDENCE_CHARS]


def _cost(trace: Mapping[str, Any], model: str) -> float:
    from league_ai.usage import cost_usd

    return cost_usd(model, input_tokens=trace.get("input_tokens") or 0, output_tokens=trace.get("output_tokens") or 0,
                    cache_read_tokens=trace.get("cache_read_tokens") or 0, cache_write_tokens=trace.get("cache_creation_tokens") or 0) or 0.0


class Shadow:
    """One shadow answer, started next to the real one."""

    def __init__(self, client: Any, owner: Any, *, question: str, history: list[dict[str, Any]], pack: str, tools_factory: Callable[[], Any],
                 week_context: str | None, effort: str, topic: str, prior_facts: str | None, sources: Any, screenshot_reading: str | None):
        self.client, self.owner = client, owner
        self.question, self.topic, self.effort = question, topic, effort
        self._primary: dict[str, Any] | None = None
        self._primary_ready = threading.Event()
        self._saved = threading.Event()
        self._args = dict(history=history, pack=pack, tools_factory=tools_factory, week_context=week_context, prior_facts=prior_facts,
                          sources=sources, screenshot_reading=screenshot_reading)
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        from league_ai import fact_check
        from league_ai.config import load_config
        from league_ai.runtime import ClaudeClient
        from league_ai.service import answer
        from league_ai.usage import record as record_usage, row_from_trace

        a = self._args
        shadow: dict[str, Any] = {"model": SHADOW_MODEL}
        try:
            tools = a["tools_factory"]()
            ran = quiet(tools)
            t0 = time.monotonic()
            res = answer(question=self.question, history=a["history"], asker=self.owner.asker(), sources=a["sources"], tools=tools,
                         client=ClaudeClient(replace(load_config(), model=SHADOW_MODEL)), pack=a["pack"], week_context=a["week_context"],
                         turn_effort=self.effort, prior_facts=a["prior_facts"], screenshot_reading=a["screenshot_reading"])
            tr = res.trace.as_dict()
            shadow.update(ok=res.ok, error=res.error_code, text=res.text, seconds=round(time.monotonic() - t0, 1), tools=list(ran),
                          cost=round(_cost(tr, SHADOW_MODEL), 5), tokens={k: tr.get(k) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")},
                          evidence=_evidence_text(res.evidence))
            record_usage(self.client, row_from_trace(res.trace, league_id=self.owner.league_id, user_id=self.owner.user_id, feature="shadow", topic=self.topic))
            if res.ok:
                fc = fact_check.check(res.text, pack=res.pack or a["pack"], evidence=list(res.evidence), week_context=a["week_context"])
                if fc.ran:
                    shadow.update(facts_wrong=len(fc.problems), problems=fc.problems[:5], fact_fixed=bool(fc.fixed))
                    shadow["cost"] = round(shadow["cost"] + _cost({"input_tokens": fc.usage.get("input_tokens"), "output_tokens": fc.usage.get("output_tokens"),
                                                                     "cache_read_tokens": fc.usage.get("cache_read_tokens"), "cache_creation_tokens": fc.usage.get("cache_write_tokens")},
                                                                    fact_check.MODEL), 5)
        except Exception as exc:
            shadow.update(ok=False, error=type(exc).__name__)
        self._primary_ready.wait(timeout=600)
        try:
            if self._primary is not None:
                self.client.table("league_ai_experiments").insert({
                    "league_id": self.owner.league_id, "user_id": self.owner.user_id, "experiment": EXPERIMENT,
                    "conversation_id": self._primary.pop("conversation_id", None), "question": self.question[:2000],
                    "result": {"topic": self.topic, "effort": self.effort, "turn": len(a["history"]) // 2 + 1, "primary": self._primary, "shadow": shadow},
                    "cost_usd": shadow.get("cost") or 0,
                }).execute()
        except Exception as exc:
            print(f"SHADOW_SAVE_ERROR {type(exc).__name__}", flush=True)
        finally:
            self._saved.set()

    def finish(self, result: Any, *, facts_wrong: int | None, fact_fixed: bool, seconds: float, conversation_id: str | None, model: str) -> None:
        """Hand over the owner's real answer; waits a few seconds at most so the save usually happens inside the request."""
        try:
            tr = result.trace.as_dict()
            self._primary = {"model": model, "ok": result.ok, "error": result.error_code, "text": result.text, "seconds": round(seconds, 1),
                             "tools": list(tr.get("tool_calls") or []), "cost": round(_cost(tr, model), 5), "facts_wrong": facts_wrong, "fact_fixed": fact_fixed,
                             "tokens": {k: tr.get(k) for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")},
                             "evidence": _evidence_text(result.evidence), "conversation_id": conversation_id}
        except Exception as exc:
            print(f"SHADOW_PRIMARY_ERROR {type(exc).__name__}", flush=True)
        self._primary_ready.set()
        self._saved.wait(timeout=WAIT_SECONDS)


def start(client: Any, owner: Any, *, tools_factory: Callable[[], Any] | None, images: Any, **kw: Any) -> Shadow | None:
    """Start the shadow answer, or None when the test is off, there's no tools factory, or the question has screenshots."""
    if tools_factory is None or images or not enabled():
        return None
    try:
        return Shadow(client, owner, tools_factory=tools_factory, **kw)
    except Exception as exc:
        print(f"SHADOW_START_ERROR {type(exc).__name__}", flush=True)
        return None
