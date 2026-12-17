"""Prospect Power Rankings: a weekly GM article ranking the next rookie class (Tuesdays, .github/workflows/prospect-rankings.yml).

    python -m league_ai.prospect_rankings              # write this week's edition
    python -m league_ai.prospect_rankings --dry-run    # build the candidate list, call nothing, save nothing

How an edition is made:
1. Candidates come from our own college table (nfl_prospects, filled from cfbfastR-data by the NFL data sync): every
   QB/RB/WR/TE with real production this college season (weighted by level of play), plus anyone on last week's board.
   Players our data says aren't draft-eligible (fewer than three years out of high school) are left out.
2. One Claude Sonnet 5.5 call with web search copies every QB/RB/WR/TE pick from up to 10 recent NFL mock drafts, tags
   each player senior/declared/undecided/returning, and writes 3-4 sentences on each of its top 30.
3. Our consensus: we average the mocks ourselves (a mock that skips a player counts him 8 picks after its last pick)
   and order the board by that average slot. Draft slot was the best predictor at every position in our backtest
   (league_ai/prospect_model.py, draft classes 2016-2024), and ordering all positions by it did as well as anything.
4. A QB needs a round 1-2 consensus slot to make the top 20 (one exception): about 2 QBs a class become starters.
5. Within each position, the order is a 50/50 blend of the consensus and our model (QB rushing/YPA, RB production and
   youth, WR youth). Every fact shown beside a writeup comes from our table, never the model; returning players drop.
6. The edition (with each player's consensus slot, so we keep a week-by-week history) is saved to prospect_rankings and
   shared by every league (it holds no league data).

Cost: about $0.50-0.80 a week (Sonnet 5.5 tokens plus up to 12 web searches at $0.01).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
from datetime import date, datetime, timezone
from typing import Any

from league_ai import usage

MODEL = os.getenv("PROSPECT_MODEL", "claude-sonnet-5-5")
EFFORT = os.getenv("PROSPECT_EFFORT", "medium")
POSITIONS = ("QB", "RB", "WR", "TE")
BOARD_SIZE = 20
RANK_ASKED = 30            # Claude ranks a few extra so the QB limit and dropped players can be backfilled
# 2016-2023 classes: ~2 QBs a class became fantasy starters, 13 of 16 were first-round NFL picks, and QBs averaged 3 of a
# class's 20 best fantasy careers. So a QB needs a round 1-2 mock slot to make the top 20, with one exception allowed.
QB_MOCK_MAX = 64
QB_EXCEPTIONS = 1
STATUSES = ("senior", "declared", "undecided", "returning")
PER_POSITION = 30          # candidates sent per position (by competition-weighted production)
# Raw yards favour small schools (an FCS QB out-throws most SEC starters), so production is weighted by level of play.
POWER = {"SEC", "Big Ten", "Big 12", "ACC", "Pac-12", "FBS Independents"}
GROUP_OF_FIVE = {"American Athletic", "Sun Belt", "Mid-American", "Mountain West", "Conference USA"}
LEVEL_WEIGHT = {"power": 1.0, "g5": 0.8, "other": 0.55}
MAX_SEARCHES = 12
MAX_MOCKS = 10             # mock drafts averaged into our consensus each week
# Tommy (2026-11-22): the first edition comes out in playoff week 1, Tuesday of NFL week 15. Earlier runs skip.
FIRST_EDITION = date.fromisoformat(os.getenv("PROSPECT_FIRST_EDITION", "2026-12-15"))
HEADSHOT = "https://a.espncdn.com/i/headshots/college-football/players/full/{id}.png"
COLUMNS = ("cfbd_athlete_id, season, name, search_name, position, college, conference, class_year, draft_eligible, height, weight, "
           "recruit_year, recruit_stars, usage_overall, pass_att, pass_yds, pass_td, pass_int, rush_att, rush_yds, rush_td, receptions, rec_yds, rec_td, scrimmage_yds")

SYSTEM = """You are the GM of a superflex dynasty fantasy football league writing the weekly Prospect Power Rankings: the top
20 offensive prospects (QB, RB, WR, TE) for next spring's NFL draft, ranked for a superflex rookie draft.

Use web search to find the 10 newest full NFL mock drafts you can (published in the last few weeks, from different
outlets: ESPN, The Athletic, CBS, NFL.com, PFF, The Ringer, Yahoo, Bleacher Report, Pro Football Network, Draft
Network and the like), plus a dynasty rookie big board or two. For every mock you read, copy every QB, RB, WR and TE it
has, with the overall pick number exactly as written. We average the mocks into our own consensus and order the board
from it, so copy them faithfully; never guess a pick.

Then rank the top players for a superflex rookie draft as your own view (NFL draft capital, college production and
role, age and size, the boards). Quarterbacks gain value in superflex. Only rank players eligible for the coming draft.

Eligibility: a player is eligible once he is three years out of high school. The class in the candidate list is the
roster year and does NOT show redshirts, so a listed "So" is often a redshirt sophomore who is eligible. Go by the
boards and mock drafts: never leave out a player the boards rank only because he is listed So. When the candidate list
gives his high-school class, that settles eligibility (players who are not eligible are already left out).
Give each player a status: "senior" (out of eligibility or a senior), "declared" (an underclassman who has announced
he is entering the draft), "undecided" (an eligible underclassman who has not announced), or "returning" (he has said
he will stay in school). Search for declarations. Put an undecided underclassman a little lower than his board slot.

Quarterbacks: in 2016-2023 only about two QBs a class became fantasy starters, nearly all first-round NFL picks. Rank a
QB in the top 20 only if the mocks have him in round 1 or 2, unless the boards make a strong case for one more.

Each candidate carries our college grade (0-100: how his college season compares with past drafted players at his
position in our own model; for QBs it is a real signal, for other positions draft capital matters far more).

Prefer players from the candidate list and copy his name and athlete id exactly. If the boards rank a player highly who
is missing from the list, you may still rank him: leave athlete_id empty and give his full name exactly. Use only
facts from the candidate list or from pages you read: never invent stats, quotes, injuries or mock slots.

Each writeup is 3 or 4 sentences, plain and confident, for a fantasy manager on a phone: how he is used, what stands out
in his production, where the boards and mocks have him, and his fantasy outlook. No hype words, no emoji.

Reply with only a JSON object, no other text:
{"headline": "<at most 90 characters>",
 "dek": "<one sentence on this week's story>",
 "lede": "<2-3 sentences opening the article>",
 "mocks": [{"title": "<outlet · author>", "url": "<url you read>", "date": "<YYYY-MM-DD>", "rounds": <rounds it covers>,
            "picks": [{"pick": <overall pick>, "name": "<player>"}]}],
 "players": [{"rank": 1, "athlete_id": "<id from the list>", "name": "<name>", "role": "<2-4 words, e.g. Alpha WR1>",
              "tags": ["<0-2 of: Rising, Falling, Injury, Consensus No. 1>"], "mock": "<e.g. Pick 12 · Jets, or Not in mocks>",
              "mock_pick": <his average overall pick in this week's mock drafts as a number, or null if not in mocks>,
              "status": "<senior, declared, undecided or returning>",
              "boards": "<short, e.g. DN 3 · DS 5, or empty>", "text": "<3-4 sentences>"}],
 "sources": [{"title": "<site · article (date)>", "url": "<url you read>"}]}"""


def _n(v: Any) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _norm(name: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\b(jr|sr|ii|iii|iv)\b\.?", "", (name or "").lower()))


def level(r: dict[str, Any]) -> str:
    conf = r.get("conference") or ""
    return "power" if conf in POWER else "g5" if conf in GROUP_OF_FIVE else "other"


def production(r: dict[str, Any]) -> float:
    """One number to sort a position's candidates by: yards with touchdowns worth 20, weighted by level of play."""
    if r.get("position") == "QB":
        raw = _n(r.get("pass_yds")) + 20 * _n(r.get("pass_td")) - 25 * _n(r.get("pass_int")) + _n(r.get("rush_yds")) + 20 * _n(r.get("rush_td"))
    else:
        raw = _n(r.get("scrimmage_yds")) + 20 * (_n(r.get("rush_td")) + _n(r.get("rec_td")))
    return raw * LEVEL_WEIGHT[level(r)]


def stat_line(r: dict[str, Any]) -> str:
    """'2,410 pass yds · 21 TD · 6 INT · 310 rush yds' from our table (season so far)."""
    def f(v: Any) -> str:
        return f"{int(_n(v)):,}"
    parts = []
    if r.get("position") == "QB" and _n(r.get("pass_att")):
        parts += [f"{f(r.get('pass_yds'))} pass yds", f"{f(r.get('pass_td'))} TD", f"{f(r.get('pass_int'))} INT"]
        if _n(r.get("rush_yds")) >= 100:
            parts.append(f"{f(r.get('rush_yds'))} rush yds")
        return " · ".join(parts)
    if _n(r.get("rush_att")) >= 20:
        parts += [f"{f(r.get('rush_att'))} car", f"{f(r.get('rush_yds'))} rush yds", f"{f(r.get('rush_td'))} rush TD"]
    if _n(r.get("receptions")):
        parts += [f"{f(r.get('receptions'))} rec", f"{f(r.get('rec_yds'))} rec yds", f"{f(r.get('rec_td'))} rec TD"]
    return " · ".join(parts) or "No stats in our college feed yet"


def size_line(r: dict[str, Any]) -> str:
    h, w, yr = _n(r.get("height")), _n(r.get("weight")), int(_n(r.get("class_year")))
    out = []
    if h:
        out.append(f"{int(h) // 12}'{int(h) % 12}\"")
    if w:
        out.append(str(int(w)))
    if yr:
        out.append({1: "Fr", 2: "So", 3: "Jr", 4: "Sr"}.get(yr, "Sr"))
    return " · ".join(out)


# ---- data -------------------------------------------------------------------------------------------

def latest_season(client: Any) -> int | None:
    top = client.table("nfl_prospects").select("season").order("season", desc=True).limit(1).execute().data
    return int(top[0]["season"]) if top else None


def load_prospects(client: Any, season: int) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for pos in POSITIONS:
        rows += (client.table("nfl_prospects").select(COLUMNS).eq("season", season).eq("position", pos)
                 .gte("class_year", 2).limit(2000).execute().data or [])
    return [r for r in rows if eligible(r) is not False]


def eligible(r: dict[str, Any]) -> bool | None:
    """From his high-school recruiting class when we have it (three years out of high school); None when unknown."""
    return r.get("draft_eligible") if r.get("recruit_year") else None


def eligibility_text(r: dict[str, Any]) -> str:
    if r.get("recruit_year") and eligible(r):
        return f"HS class {int(_n(r['recruit_year']))}, eligible"
    return "HS class unknown"


def last_edition(client: Any) -> dict[str, Any] | None:
    try:
        rows = client.table("prospect_rankings").select("*").order("edition_date", desc=True).limit(1).execute().data
    except Exception:
        return None
    return rows[0] if rows else None


def candidates(rows: list[dict[str, Any]], keep_ids: set[str]) -> list[dict[str, Any]]:
    """The top producers at each position, plus anyone on last week's board."""
    out: list[dict[str, Any]] = []
    for pos in POSITIONS:
        at = sorted((r for r in rows if r.get("position") == pos), key=production, reverse=True)
        out += at[:PER_POSITION]
    have = {str(r["cfbd_athlete_id"]) for r in out}
    out += [r for r in rows if str(r["cfbd_athlete_id"]) in keep_ids and str(r["cfbd_athlete_id"]) not in have]
    return out


def candidate_text(cands: list[dict[str, Any]], grades: dict[str, float] | None = None) -> str:
    lines = []
    for r in cands:
        g = (grades or {}).get(str(r["cfbd_athlete_id"]))
        grade = f" | college grade {int(g)}" if g is not None else ""
        lines.append(f"{r['cfbd_athlete_id']} | {r['name']} | {r['position']} | {r.get('college') or ''} | {size_line(r)} | "
                     f"{eligibility_text(r)} | {stat_line(r)}{grade}")
    return "\n".join(lines)


def declare_note(today: date, season: int) -> str:
    """After the underclassman deadline (mid-January) the NFL's official early-entry list decides who is in the draft."""
    if today >= date(season + 1, 1, 18):
        return ("The underclassman declaration deadline has passed. Read the NFL's official list of early-entry players: an "
                "underclassman who is not on it is \"returning\" and must not be ranked.\n\n")
    return (f"Underclassmen have until mid-January {season + 1} to declare. Search for who has declared and who is "
            "returning to school.\n\n")


def prompt(cands: list[dict[str, Any]], prev: dict[str, Any] | None, today: date, season: int,
           grades: dict[str, float] | None = None) -> str:
    prev_lines = ""
    if prev:
        prev_lines = "\n\nLast week's board (rank, name):\n" + "\n".join(
            f"{p['rank']}. {p['name']}" for p in (prev.get("data") or {}).get("players", []))
    return (f"Today is {today.isoformat()}. College season {season}; the draft is in spring {season + 1}.\n\n"
            f"Candidates (athlete id | name | pos | school | size and class | high-school class | season stats from our feed; TD counts can run low"
            f" | our college grade):\n{candidate_text(cands, grades)}{prev_lines}\n\n{declare_note(today, season)}"
            f"Write this week's Prospect Power Rankings: rank the top {RANK_ASKED} (we show 20).")


# ---- writing ----------------------------------------------------------------------------------------

def _json_from(text: str) -> dict[str, Any] | None:
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError:
        return None


def write(ai: Any, user_prompt: str) -> tuple[dict[str, Any] | None, dict[str, int], int]:
    """(parsed article or None, summed token counts, latency ms). Web search can pause a long turn; resume it."""
    messages: list[dict[str, Any]] = [{"role": "user", "content": user_prompt}]
    totals = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "web_searches": 0}
    started = time.monotonic()
    text = ""
    for _ in range(4):
        with ai.messages.stream(
            model=MODEL, max_tokens=32000, system=SYSTEM, output_config={"effort": EFFORT},
            tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": MAX_SEARCHES}],
            messages=messages,
        ) as stream:
            resp = stream.get_final_message()
        for k, v in usage.response_usage(resp).items():
            totals[k] = totals.get(k, 0) + v
        if resp.stop_reason == "pause_turn":
            messages = [messages[0], {"role": "assistant", "content": resp.content}]
            continue
        if resp.stop_reason in ("end_turn", "stop_sequence"):
            text = "".join(b.text for b in resp.content if getattr(b, "type", "") == "text")
        break
    return _json_from(text), totals, int((time.monotonic() - started) * 1000)


# ---- assembling -------------------------------------------------------------------------------------

def _mock_pick(p: dict[str, Any]) -> float | None:
    v = p.get("mock_pick")
    if v is None:
        m = re.search(r"pick\s*(\d+)", str(p.get("mock") or ""), re.IGNORECASE)
        v = m.group(1) if m else None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if 1 <= f <= 300 else None


def blend_within_position(players: list[dict[str, Any]], values: dict[str, float | None], ai_weight: float = 0.5) -> list[dict[str, Any]]:
    """Keep each position's board slots where Claude put them, but fill them by a blend of Claude's order and our model's
    order at that position. Players our model can't value keep Claude's order."""
    slots: dict[str, list[int]] = {}
    for i, p in enumerate(players):
        slots.setdefault(p["pos"], []).append(i)
    out: list[dict[str, Any] | None] = [None] * len(players)
    for idx in slots.values():
        group = [players[i] for i in idx]
        valued = [p for p in group if values.get(p["athlete_id"]) is not None]
        model_rank = {p["athlete_id"]: r for r, p in enumerate(sorted(valued, key=lambda p: -values[p["athlete_id"]]))}

        def key(item: tuple[int, dict[str, Any]], model_rank: dict[str, int] = model_rank) -> tuple[float, int]:
            ai, p = item
            m = model_rank.get(p["athlete_id"])
            return (ai if m is None else ai_weight * ai + (1 - ai_weight) * m, ai)

        for slot, (_, p) in zip(idx, sorted(enumerate(group), key=key)):
            out[slot] = p
    return [p for p in out if p is not None]


def consensus(raw_mocks: list[dict[str, Any]], resolve: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    """Our own consensus from the mock drafts Claude read: each player's average overall pick across every mock.

    A mock that leaves a player out counts him at its last pick + 8 (a one-round mock that skips him says "after 32"),
    so a player in 2 of 10 mocks doesn't look like a top-10 pick. resolve(name) -> athlete id or None.
    Returns ({athlete id: {"pick", "listed", "mocks"}}, the mocks used with title/url/date)."""
    used: list[dict[str, Any]] = []
    listed: list[dict[str, float]] = []
    last: list[float] = []
    for m in raw_mocks or []:
        picks: dict[str, float] = {}
        deepest, entries = 0.0, 0
        for e in m.get("picks") or []:
            try:
                pick = float(e.get("pick"))
            except (TypeError, ValueError):
                continue
            if not 1 <= pick <= 300:
                continue
            deepest, entries = max(deepest, pick), entries + 1
            aid = resolve(str(e.get("name") or ""))
            if aid and aid not in picks:
                picks[aid] = pick
        url = str(m.get("url") or "")
        if entries < 3 or not picks or not url.startswith("https://"):
            continue
        used.append({"title": str(m.get("title") or "")[:120], "url": url, "date": str(m.get("date") or "")[:20], "rounds": m.get("rounds")})
        listed.append(picks)
        last.append(deepest)
        if len(used) == MAX_MOCKS:
            break
    out: dict[str, dict[str, Any]] = {}
    everyone = {aid for picks in listed for aid in picks}
    for aid in everyone:
        vals = [picks.get(aid, deepest + 8) for picks, deepest in zip(listed, last)]
        out[aid] = {"pick": round(sum(vals) / len(vals), 1), "listed": sum(1 for picks in listed if aid in picks), "mocks": len(listed)}
    return out, used


def assemble(raw: dict[str, Any], rows: list[dict[str, Any]], prev: dict[str, Any] | None,
             features: dict[str, dict[str, Any]] | None = None, weights: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build the board. Order: our consensus mock slot (draft slot is the best predictor we found for every position),
    then within each position a 50/50 blend with our model (college stats + youth). Claude only supplies the writeups and
    the mock drafts it read; every fact shown beside a writeup comes from our table."""
    by_id = {str(r["cfbd_athlete_id"]): r for r in rows}
    by_name: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_name.setdefault(_norm(r["name"]), []).append(r)

    def resolve(name: str, aid: str = "") -> str | None:
        if aid and aid in by_id:
            return aid
        named = by_name.get(_norm(name), [])
        return str(named[0]["cfbd_athlete_id"]) if len(named) == 1 else None

    cons, mocks_used = consensus(raw.get("mocks") or [], resolve)
    prev_data = (prev or {}).get("data") or {}
    prev_rank = {str(p.get("athlete_id")): int(p["rank"]) for p in prev_data.get("players", [])}
    prev_cons = {str(p.get("athlete_id")): p.get("consensus_pick") for p in prev_data.get("players", [])}

    cands: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in sorted(raw.get("players") or [], key=lambda x: _n(x.get("rank")) or 99):
        aid = resolve(str(p.get("name") or ""), str(p.get("athlete_id") or ""))
        status = str(p.get("status") or "").lower()
        if aid is None or aid in seen or not str(p.get("text") or "").strip() or status == "returning":
            continue
        seen.add(aid)
        r = by_id[aid]
        c = cons.get(aid) or {}
        tags = [t for t in (p.get("tags") or []) if t in ("Rising", "Falling", "Injury", "Consensus No. 1")][:2]
        cands.append({
            "athlete_id": aid, "name": r["name"], "pos": r["position"], "school": r.get("college") or "",
            "size": size_line(r), "line": stat_line(r), "role": str(p.get("role") or "")[:40], "tags": tags,
            "mock": (f"Avg pick {c['pick']:g} · {c['listed']}/{c['mocks']} mocks" if c.get("listed") else str(p.get("mock") or "Not in mocks"))[:48],
            "boards": str(p.get("boards") or "")[:40], "text": str(p["text"]).strip(), "photo": HEADSHOT.format(id=aid),
            "ai_rank": len(cands) + 1, "status": status if status in STATUSES else "",
            "consensus_pick": c.get("pick") if c.get("listed") else None, "mocks_listed": c.get("listed", 0),
            "consensus_was": prev_cons.get(aid),
            "slot": c.get("pick") if c.get("listed") else _mock_pick(p),   # Claude's own read only if no mock we kept has him
        })

    # 1. our consensus order (players no mock has yet follow, in Claude's order)
    cands.sort(key=lambda p: (p["slot"] is None, p["slot"] or 0, p["ai_rank"]))
    # 2. QB limit: a QB needs a round 1-2 consensus slot, one exception allowed
    kept: list[dict[str, Any]] = []
    qb_exceptions = 0
    for p in cands:
        if p["pos"] == "QB" and not (p["slot"] and p["slot"] <= QB_MOCK_MAX):
            if qb_exceptions >= QB_EXCEPTIONS:
                continue
            qb_exceptions += 1
        kept.append(p)
    players = kept[:BOARD_SIZE]
    # 3. within each position, blend with our model
    if features and weights:
        from league_ai import prospect_model as pm

        values = {}
        for p in players:
            f = features.get(p["athlete_id"])
            values[p["athlete_id"]] = pm.model_value({**f, **youth(by_id[p["athlete_id"]])}, weights, p["slot"]) if f else None
        players = blend_within_position(players, values)
        for p in players:
            f = features.get(p["athlete_id"])
            g = pm.college_grade({**f, **youth(by_id[p["athlete_id"]])}, weights) if f else None
            if g is not None:
                p["college_grade"] = int(g)
    for i, p in enumerate(players):
        rank = i + 1
        was = prev_rank.get(p["athlete_id"])
        p.pop("slot", None)
        p.update({"rank": rank, "was": was, "move": "new" if was is None else "up" if was > rank else "down" if was < rank else "same"})
    sources = [{"title": str(s.get("title") or "")[:120], "url": str(s.get("url") or "")} for s in (raw.get("sources") or [])
               if str(s.get("url") or "").startswith("https://")][:8]
    return {"headline": str(raw.get("headline") or "Prospect Power Rankings")[:110], "dek": str(raw.get("dek") or ""),
            "lede": str(raw.get("lede") or ""), "players": players, "sources": sources, "mocks": mocks_used}


def youth(r: dict[str, Any]) -> dict[str, Any]:
    """Years from high school to the draft (fewer = younger). Unknown (walk-ons, no recruiting record): 4, the norm."""
    ry, season = r.get("recruit_year"), r.get("season")
    return {"yrs_hs": min(7.0, max(2.0, float(int(season) + 1 - int(ry)))) if ry and season else 4.0}


def live_features(season: int) -> tuple[dict[str, dict[str, Any]], dict[str, Any] | None]:
    """Our model's college features for every player this season, straight from the free cfbfastR files (no AI, no key).
    Empty if the files can't be read, in which case the board is Claude's order alone."""
    from league_ai import prospect_model as pm

    weights = pm.load_weights()
    if not weights:
        return {}, None
    try:
        from pipeline.nfl_data.prospects_free import PLAY_COLS, ROSTER_URL, STATS_URL

        plays = pm._csv(STATS_URL.format(season=season), usecols=PLAY_COLS)
        roster = pm._csv(ROSTER_URL.format(season=season))
        table = pm.college_features(plays, roster)
    except Exception as exc:
        print(f"[prospects] college features unavailable ({type(exc).__name__}); Claude's order only", flush=True)
        return {}, weights
    return {str(r["pid"]): r for r in table.to_dict("records")}, weights


def run(client: Any, ai: Any, *, dry_run: bool = False, today: date | None = None, force: bool = False) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    if today < FIRST_EDITION and not force and not dry_run:
        return {"skipped": f"first edition is {FIRST_EDITION.isoformat()}"}
    season = latest_season(client)
    if season is None:
        return {"skipped": "no college prospects loaded"}
    rows = load_prospects(client, season)
    prev = last_edition(client)
    keep = {str(p.get("athlete_id")) for p in ((prev or {}).get("data") or {}).get("players", [])}
    cands = candidates(rows, keep)
    features, weights = live_features(season)
    grades: dict[str, float] = {}
    if features and weights:
        from league_ai import prospect_model as pm

        for r in cands:
            f = features.get(str(r["cfbd_athlete_id"]))
            g = pm.college_grade({**f, **youth(r)}, weights) if f else None
            if g is not None:
                grades[str(r["cfbd_athlete_id"])] = g
    try:  # no table yet (migration not run): stop before spending anything
        client.table("prospect_rankings").select("edition_date").limit(1).execute()
    except Exception:
        return {"skipped": "run supabase/migrations/20261227_prospect_rankings.sql first"}
    if dry_run or ai is None:
        return {"season": season, "candidates": len(cands), "graded": len(grades), "previous": (prev or {}).get("edition_date")}
    raw, tokens, latency = write(ai, prompt(cands, prev, today, season, grades))
    row = usage.usage_row(league_id=None, user_id=None, feature="prospect_rankings", model=MODEL, effort=EFFORT, latency_ms=latency,
                          ok=raw is not None, **tokens)
    usage.record(client, row)
    if raw is None:
        return {"season": season, "error": "no article came back", "cost_usd": row["cost_usd"]}
    data = assemble(raw, rows, prev, features, weights)
    if len(data["players"]) < 10:
        return {"season": season, "error": f"only {len(data['players'])} players matched our table", "cost_usd": row["cost_usd"]}
    number = int((prev or {}).get("number") or 0) + (0 if (prev or {}).get("edition_date") == today.isoformat() else 1)
    client.table("prospect_rankings").upsert({"edition_date": today.isoformat(), "season": season, "number": max(number, 1), "data": data,
                                              "model": MODEL, "cost_usd": row["cost_usd"]}, on_conflict="edition_date").execute()
    return {"season": season, "players": len(data["players"]), "cost_usd": row["cost_usd"], "searches": tokens.get("web_searches")}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--force", action="store_true", help="write an edition before the first-edition date")
    args = ap.parse_args(argv)
    from supabase import create_client

    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    ai = None
    if not args.dry_run:
        import anthropic
        from league_ai.config import api_key

        ai = anthropic.Anthropic(api_key=api_key() or None, max_retries=3)
    print(run(client, ai, dry_run=args.dry_run, force=args.force))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
