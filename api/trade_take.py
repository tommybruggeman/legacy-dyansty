"""The GM's take on a trade being built: a few sentences on how it changes YOUR team (Tommy, 2026-12-03:
"instead of what this does for you we should have ai analysis of the trade... how does this help my team").

Everything the model sees is worked out here first (lineup points by position, long-term value, cap left), so the
model only writes it up: one small Haiku call with no tools, about a hundredth of a cent. The same trade asked again
within a few hours comes from memory and costs nothing. The app and the website both call `take`.

Like every trade read here, it never says who wins or whether the deal is fair (Tommy, 2026-11-17).
"""
from __future__ import annotations

import math
import time
from typing import Any, Iterable, Mapping

from league_ai import trade_fit

MODEL = "claude-haiku-5-5"
FEATURE = "trade_take"

SYSTEM = """You are the GM for one owner in a 12-team dynasty fantasy football league with salary-cap contracts.
The owner is building a trade. In 2 or 3 short sentences (60 words at most), tell them how this trade changes THEIR team:
their starting lineup now, their run at this season, and their future (long-term value, contracts, cap).
Talk to the owner as "you". Plain sentences only: no headings, bullets, bold or emoji.
Use only the facts given. Never say who wins the trade, never call it fair, unfair, a steal or an overpay,
and never tell them to send it or not."""


def _money(x: float) -> str:
    return f"${x:,.1f}"


def _last(name: str) -> str:
    parts = str(name or "").split()
    return parts[-1] if parts else str(name or "")


def facts(*, me: Mapping[str, Any], gives: list[Mapping[str, Any]], gets: list[Mapping[str, Any]], slots: list[str], season: int,
          record: str | None = None, place: str | None = None, cap_left: Mapping[int, float] | None = None,
          their_cap_left: Mapping[int, float] | None = None, partner: str = "them") -> dict[str, Any]:
    """The numbers behind the take. me = your trade side (players with player_id, pos, ppg, value); gives/gets are
    the players and picks moving (same shape as trade_offers.side rows)."""
    def asset(a: Mapping[str, Any]) -> dict[str, Any]:
        if "pick_id" in a and "contract_id" not in a:
            return {"pick": True, "market": float(a.get("value") or 0), "pid": None}
        return {"pid": str(a.get("player_id")), "pos": a.get("pos"), "ppg": a.get("ppg"), "market": float(a.get("value") or 0),
                "cap": float(a.get("salary") or 0)}

    roster = [asset(p) for p in me.get("players", [])]
    side = trade_fit.side_features(roster, [asset(a) for a in gives], [asset(a) for a in gets], "middle", slots or list(trade_fit.DEFAULT_SLOTS))
    has_ppg = any(p.get("ppg") for p in list(gives) + list(gets) if "contract_id" in p)
    value = math.exp(float(side["future"])) - 1

    def line(p: Mapping[str, Any]) -> str:
        if "contract_id" not in p:
            return str(p.get("label") or "a pick")
        ppg = f", {float(p['ppg']):.1f} pts a game" if p.get("ppg") is not None else ""
        last = season + max(1, int(p.get("years") or 1)) - 1
        return f"{p.get('name')} ({p.get('pos')}{ppg}, {_money(float(p.get('salary') or 0))} a year through {last})"

    out: dict[str, Any] = {
        "you_get": [line(p) for p in gets] or ["nothing"],
        "you_give": [line(p) for p in gives] or ["nothing"],
        "long_term_value": "about the same" if abs(value) < 0.05 else f"{100 * value:+.0f}%",
    }
    if has_ppg:
        g = float(side["lineup_gain"])
        pos = ", ".join(f"{k} {v:+.1f}" for k, v in sorted(side["by_pos"].items(), key=lambda kv: -abs(kv[1])) if abs(v) >= 0.3)
        out["starting_lineup"] = ("about the same" if abs(g) < 0.3 else f"{g:+.1f} pts a week") + (f" ({pos})" if pos else "")
    if record:
        out["your_record"] = record + (f", {place}" if place else "")
    if cap_left:
        out["your_cap_left_after"] = ", ".join(f"{_money(v)} in {y}" + (" (over the cap)" if v < 0 else "") for y, v in sorted(cap_left.items()))
    if their_cap_left and any(v < 0 for v in their_cap_left.values()):
        out["note"] = f"{partner} would be over the cap, so they could not accept this as built"
    return out


def prompt(f: Mapping[str, Any]) -> str:
    rows = []
    for k, v in f.items():
        rows.append(f"{k.replace('_', ' ')}: {'; '.join(v) if isinstance(v, list) else v}")
    return "The trade, from your side:\n" + "\n".join(rows)


def cap_after(cap_space: float, gives: Iterable[Mapping[str, Any]], gets: Iterable[Mapping[str, Any]], cap_in: float, cap_out: float) -> float:
    """This season's cap room after the trade: salaries that leave come back, salaries that arrive count, cap space sent moves."""
    out = sum(float(p.get("salary") or 0) for p in gives if "contract_id" in p)
    inn = sum(float(p.get("salary") or 0) for p in gets if "contract_id" in p)
    return round(float(cap_space) + out - inn + float(cap_in or 0) - float(cap_out or 0), 2)


_memory: dict[tuple, tuple[float, str]] = {}
KEEP_SECONDS = 6 * 3600


def key_of(league_id: str, team_id: str, gives: Iterable[Mapping[str, Any]], gets: Iterable[Mapping[str, Any]], caps: Any = None) -> tuple:
    ids = lambda xs: tuple(sorted(str(x.get("contract_id") or x.get("pick_id")) for x in xs))  # noqa: E731
    return (league_id, team_id, ids(gives), ids(gets), repr(caps))


def take(f: Mapping[str, Any], *, key: tuple | None = None, sdk: Any = None, client: Any = None, league_id: str | None = None,
         user_id: str | None = None) -> dict[str, Any]:
    """{"text", "cached", "cost"}. Remembered by key for a few hours; logged in league_ai_usage as feature trade_take."""
    now = time.monotonic()
    if key is not None and key in _memory and _memory[key][0] > now:
        return {"text": _memory[key][1], "cached": True, "cost": 0.0}
    from league_ai import usage

    if sdk is None:
        import anthropic

        from league_ai.config import api_key

        sdk = anthropic.Anthropic(api_key=api_key(), timeout=30.0, max_retries=1)
    started = time.monotonic()
    # Room for the model's own thinking before the few sentences: with a small cap it used every token thinking and
    # wrote nothing, so the card fell back to the plain numbers (2026-12-04). Effort low keeps it fast and cheap.
    resp = sdk.messages.create(model=MODEL, max_tokens=1500, system=SYSTEM, output_config={"effort": "low"},
                               messages=[{"role": "user", "content": prompt(f)}])
    text = " ".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()
    if not text:
        print(f"TRADE_TAKE_EMPTY stop={getattr(resp, 'stop_reason', None)}", flush=True)
    u = usage.response_usage(resp)
    if client is not None:
        usage.record(client, usage.usage_row(league_id=league_id, user_id=user_id, feature=FEATURE, model=MODEL,
                                             input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0),
                                             latency_ms=int((time.monotonic() - started) * 1000)))
    cost = usage.cost_usd(MODEL, input_tokens=u.get("input_tokens", 0), output_tokens=u.get("output_tokens", 0))
    if key is not None and text:
        if len(_memory) > 500:
            _memory.clear()
        _memory[key] = (now + KEEP_SECONDS, text)
    return {"text": text, "cached": False, "cost": cost}
