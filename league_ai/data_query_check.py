"""Real-data check for query_league_data and the contract outlook (league-ai-checks option data_query_check).

Free part: runs a few queries through the real tool and prints only shapes, row counts and timings.
Paid part (DQ_ASK=1, a few answers, about $0.10-0.30 each): asks the GM questions that need the new tool and prints the
answers and tool calls ENCRYPTED (the repo and its Action logs are public), readable only with the project's results key.

    python -m league_ai.data_query_check
"""
from __future__ import annotations

import base64
import json
import os
import time
import uuid
from typing import Any

PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAtKiqokBl1nFHPDBCOJhi
57tCt0qtvds3GR+FvBo5YYn+eN4KWhFz9ivDDZ0eERmvGeZw3Nks6tnG/zzDheFl
zhEX95GHz9wJFRLVq8anVaSFj7B2oF7txpxYdP/TzePykO5YCAR6wHT7vXmjnRsO
2BJaCZmbdHA3ouzhSkk90DEiTAkH9gp3mAyIWEZ6U7uPi/QaAjwjj3N65uCeX6aL
HnX6RznPHCwza4Hwqoh5dzdX7j7gbLrtLGp+zUiFeyVCy4PlxX6bIrPdg8L45rw5
33z7XVUP7Av6HctfKaoujuJrOrWIYwBN8M6VFIIch/I1+TUuvMttnNqqIyDNAS8w
jZVZT1XjIQAbXLw5MpW2KehUO9NKIznrQNC8bww3Sh9aTvhkWGx+kcswYO1X5/iB
2r2565v10M71XP9v9ho+AvN2CfyFeCO0QyDn3dMhLgQWyqY0Q7kJKoqIrXZ2gW+x
j8fRsnOxN8D2O3OsFFjAtyKoxql8P7xEmOWd7hjfPLJ9AgMBAAE=
-----END PUBLIC KEY-----
"""

QUERIES = {
    "wr2_4_vs_each_defense": "SELECT opponent, COUNT(*) AS games, ROUND(AVG(COALESCE(league_points, fantasy_points_ppr)), 1) AS pts "
                             "FROM player_games WHERE season = 2026 AND season_type = 'REG' AND position = 'WR' AND depth_rank BETWEEN 2 AND 4 "
                             "GROUP BY opponent ORDER BY pts DESC",
    "league_points_coverage": "SELECT season, COUNT(*) AS rows, SUM(league_points IS NOT NULL) AS with_league_pts FROM player_games GROUP BY season",
    "next_season_by_team": "SELECT owner, players_signed, committed_salary, cap_room, options_cost FROM team_seasons WHERE season = 2027 ORDER BY cap_room DESC",
    "option_players": "SELECT COUNT(*) FROM contracts WHERE option_salary IS NOT NULL",
    "multi_season": "SELECT season, COUNT(DISTINCT gsis_id) FROM player_games WHERE season IN (2023, 2024) GROUP BY season",
}
QUESTIONS = [
    "What does Mekel's roster look like next year? Who is still under contract, who has rookie options, and how much cap room will he have?",
    "How have teams' second, third and fourth wide receivers done against Carolina this season, game by game?",
    "Which defenses gave up the most fantasy points to tight ends who weren't their team's TE1 this season?",
]


def seal(obj: Any) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    key, nonce = AESGCM.generate_key(bit_length=256), os.urandom(12)
    pub = serialization.load_pem_public_key(PUBLIC_KEY.encode())
    wrapped = pub.encrypt(key, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None))
    body = AESGCM(key).encrypt(nonce, json.dumps(obj, default=str).encode(), None)
    return base64.b64encode(json.dumps({"k": base64.b64encode(wrapped).decode(), "n": base64.b64encode(nonce).decode(),
                                        "b": base64.b64encode(body).decode()}).encode()).decode()


def service_rookie_deals(client: Any, league_id: str, state: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """read_rookie_deals_authenticated, ported for a service-role job (same rules, approximated on current salary)."""
    chain, lid = [league_id], league_id
    for _ in range(20):
        prev = client.table("league_lineage").select("previous_league_id").eq("league_id", lid).limit(1).execute().data or []
        if not prev or not prev[0].get("previous_league_id"):
            break
        lid = str(prev[0]["previous_league_id"])
        chain.append(lid)
    board: dict[str, dict[str, Any]] = {}
    for b in client.table("rookie_draft_board_assignments").select("*").in_("league_id", chain).execute().data or []:
        if b.get("rookie_contract_provenance") and (b["player_id"] not in board or int(b.get("draft_year") or 0) > int(board[b["player_id"]].get("draft_year") or 0)):
            board[b["player_id"]] = b
    taxi: dict[str, set[str]] = {}
    for t in client.table("rookie_taxi_assignments").select("player_id, league_season_id").in_("league_id", chain).execute().data or []:
        taxi.setdefault(str(t["player_id"]), set()).add(str(t["league_season_id"]))
    salary = {str(r.get("sleeper_player_id")): float(r.get("contract_cap_hit") or r.get("cap_hit") or 0) for r in state.get("roster") or []}
    out = {}
    for pid, b in board.items():
        n = len(taxi.get(pid, ()))
        end = int(b.get("draft_year") or 0) + int(b.get("original_contract_term") or 0) - 1 + n
        out[pid] = {"rookie_deal": pid in salary and abs(salary[pid] - float(b.get("original_salary") or 0)) < 0.01,
                    "expected_end": end, "option_salary": float(b.get("one_time_option_salary") or 0),
                    "option_consumed": bool(b.get("option_consumed")), "taxi_seasons": n}
    return out


def main() -> int:
    from supabase import create_client

    from api import front_office as fo_api
    from league_ai import runtime
    from league_ai.answer_eval import _quiet, _state
    from league_ai.sleeper_roster import fill_from_sleeper

    os.environ["LEAGUE_AI_IDEA_LOG"] = "off"
    client = create_client(os.environ["SUPABASE_URL"], os.environ["SUPABASE_SERVICE_ROLE_KEY"])
    seasons = client.table("league_seasons").select("league_id, season").eq("is_active", True).order("season", desc=True).limit(1).execute().data or []
    lid, season = str(seasons[0]["league_id"]), int(seasons[0]["season"])
    league = next(iter(client.table("leagues").select("id, sleeper_league_id").eq("id", lid).limit(1).execute().data or []), {})
    sid = str(league.get("sleeper_league_id") or "")
    base = fill_from_sleeper(client, _state(client, lid, season), sid, lid) if sid else _state(client, lid, season)
    shared = fo_api.with_outlook(client, lid, season, base)
    if not any(r.get("option_salary") for r in shared.get("roster") or []):
        # the rookie-deal RPC only answers a signed-in member; this job runs as the service role, so rebuild it here
        from league_ai.contract_outlook import annotate
        shared = annotate(base, service_rookie_deals(client, lid, base), season, 1)
    print(f"rookie deals source: {'app RPC' if any(r.get('option_salary') for r in fo_api.with_outlook(client, lid, season, base).get('roster') or []) else 'service port'}", flush=True)
    signed = sum(1 for r in shared.get("roster") or [] if r.get("signed_thru"))
    options = sum(1 for r in shared.get("roster") or [] if r.get("option_salary"))
    print(f"season {season}: {len(shared.get('roster') or [])} roster rows, {signed} with signed_thru, {options} with a rookie option", flush=True)

    teams = client.table("league_teams").select("id, owner_name, team_name, sleeper_roster_id").eq("league_id", lid).execute().data or []
    t = next((t for t in teams if "tommy" in str(t.get("owner_name") or "").lower()), None) or next(t for t in teams if t.get("sleeper_roster_id") is not None)
    o = runtime.Owner(user_id=str(uuid.uuid5(uuid.UUID("00000000-0000-0000-0000-00000000beef"), str(t["id"]))), league_id=lid,
                      league_team_id=str(t["id"]), season=season, owner_name=t.get("owner_name") or "Owner", team_name=t.get("team_name") or "Team")
    s = fo_api.Session(client, o, sid)
    s.state = lambda: shared
    tool = runtime.league_data_tool(client, o, shared, s.rules())
    sealed: dict[str, Any] = {}
    for name, sql in QUERIES.items():
        t0 = time.monotonic()
        out = tool.fn(sql=sql)
        print(f"QUERY {name}: {time.monotonic() - t0:.2f}s rows={len(out.get('rows') or [])} error={'error' in out} truncated={'truncated' in out}", flush=True)
        sealed[name] = out
    print("SEALED_QUERIES " + seal(sealed), flush=True)
    pack = s.pack()
    print(f"pack chars {len(pack)}; next-season lines {pack.count('Next season:')}", flush=True)

    if os.environ.get("DQ_ASK") != "1":
        return 0
    from league_ai.config import load_config
    from league_ai.front_office import week_context
    from league_ai.routing import effort_for
    from league_ai.service import LeagueDataSources, answer
    from league_ai.usage import cost_usd

    fo = s.front_office()
    results, spent = [], 0.0
    for q in QUESTIONS:
        tools, _ = fo_api.gm_tools(s, fo, question=lambda q=q: q, conversation_id=lambda: None, state=shared)
        ran = _quiet(tools)
        t0 = time.monotonic()
        wc = week_context(fo, o.owner_name)
        res = answer(question=q, history=[], asker=o.asker(), sources=LeagueDataSources(client=client, league_id=lid, season=season), tools=tools,
                     client=runtime.ClaudeClient(load_config()), pack=pack, week_context=runtime.with_question_focus(wc, q), turn_effort=effort_for(q))
        tr = res.trace.as_dict()
        cost = cost_usd(tr.get("model") or load_config().model, input_tokens=tr["input_tokens"], output_tokens=tr["output_tokens"],
                        cache_read_tokens=tr["cache_read_tokens"], cache_write_tokens=tr["cache_creation_tokens"]) or 0.0
        spent += cost
        print(f"ANSWER ok={res.ok} tools={len(ran)} used_query={'query_league_data' in ran} cost=${cost:.3f} secs={time.monotonic() - t0:.0f}", flush=True)
        results.append({"q": q, "answer": res.text, "tools": ran, "cost": cost,
                        "data": [f"{e.get('tool')}: {json.dumps(e.get('input'), default=str)[:600]} -> {str(e.get('result'))[:2500]}" for e in res.evidence]})
    print(f"spent ${spent:.2f}", flush=True)
    print("SEALED_ANSWERS " + seal(results), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
