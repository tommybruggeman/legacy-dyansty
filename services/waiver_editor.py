"""Website pickups and drops: the same bids, Sunday/Monday adds and drops the iOS app makes, through the same database calls.

Only shows while the league's switch (league_app_transactions.enabled) is on. Wording and rules come from
api.waivers so the website and the app say the same thing.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Iterable, Mapping

import streamlit as st

from api import teams, waivers


def _error(exc: Exception) -> str:
    body = getattr(getattr(exc, "response", None), "text", "")  # PostgREST puts the database's error code in the body
    return waivers.friendly(Exception(f"{exc} {body}"))


def cap_left(client: Any, league_id: str, team_id: str, season: int) -> float:
    """Cap space left this season: what a bid comes out of (Tommy, 2026-12-03), same number as the app's bid sheet."""
    state = teams.load_team_state(client, league_id, season, team_id)
    return teams.cap_by_year([state], teams.salary_cap(client, league_id), team_id)[0]["space"]


def _freed(client: Any, league_id: str, team_id: str, season: int, drop: Mapping[str, Any]) -> float:
    """Cap a drop frees this season: his salary minus the dead cap that stays behind (the league's rate, $1 free)."""
    salary = float(drop.get("salary") or 0)
    rows = client.table("league_rules").select("default_dead_cap_pct").eq("league_id", league_id).limit(1).execute().data or []
    pct = float(rows[0]["default_dead_cap_pct"]) if rows and rows[0].get("default_dead_cap_pct") is not None else 50.0
    return salary - (0.0 if salary <= 1 else round(salary * pct / 100, 2))


def render_waiver_card(client: Any, *, league_id: str, team_id: str, season: int, players: Iterable[Mapping[str, Any]]) -> None:
    """players: the Market list (api.market.all_players rows): free agents have no team_id, mine have is_mine."""
    try:
        on = client.table("league_app_transactions").select("enabled").eq("league_id", league_id).limit(1).execute().data or []
    except Exception:
        on = []
    if not (on and on[0].get("enabled")) or not team_id:
        return
    players = list(players)
    free = [p for p in players if not p.get("team_id")]
    # IR and taxi players can be dropped with an add too, as long as the roster stays within its limit (Tommy, 2026-12-20);
    # they don't hold a roster spot, so the server still says "roster full" if the roster has no room.
    mine = sorted((p for p in players if p.get("is_mine")), key=lambda p: bool(p.get("designation")))
    label = lambda p: f"{p['name']} ({p.get('pos') or '?'}, {p.get('nfl_team') or 'FA'})" + (f" · {str(p['designation']).upper()}" if p.get("designation") else "")
    now = datetime.now(timezone.utc)
    left = cap_left(client, league_id, team_id, season)
    cap = teams.salary_cap(client, league_id)
    open_now = waivers.free_agency_open(now)

    with st.container(border=True, key="fa_waiver_card"):
        st.markdown("### Pickups")
        st.caption(f"{waivers.usd(left) if left >= 0 else '-' + waivers.usd(-left)} cap space left (bids come out of it). " + ("Free agency is open (Sunday and Monday): adds go through now at $1."
                                                if open_now else f"Bids run {waivers.run_label(waivers.next_run(now))}. Highest bid wins; a tie goes to the earlier bid."))
        target = st.selectbox("Free agent", [None] + free, format_func=lambda p: "Choose a player" if p is None else label(p), key="waiver_target")
        drop = st.selectbox("Drop (optional)", [None] + mine, format_func=lambda p: "Nobody" if p is None else label(p), key="waiver_drop")
        bid = 1 if open_now else st.number_input("Bid ($)", min_value=0, max_value=int(cap), value=1, step=1, key="waiver_bid")
        if not open_now and bid > left + (_freed(client, league_id, team_id, season, drop) if drop else 0):
            st.warning("A win puts you over the cap. Get under before Sunday's first kickoff or you forfeit that week.")
        if st.button("Add now for $1" if open_now else "Place bid", key="waiver_send", use_container_width=True, disabled=target is None):
            request = {"league_id": league_id, "player_id": target["player_id"], "drop_player_id": drop["player_id"] if drop else None}
            try:
                if open_now:
                    client.rpc("add_free_agent_authenticated", {"p_request": request}).execute()
                    st.success(f"{target['name']} signed for $1 this season.")
                else:
                    client.rpc("place_waiver_claim_authenticated", {"p_request": {**request, "bid": int(bid)}}).execute()
                    st.success(f"${int(bid)} bid placed on {target['name']}.")
            except Exception as exc:
                st.error(_error(exc))

        claims = (client.table("app_waiver_claims").select("id,player_id,bid,status").eq("league_team_id", team_id)
                  .eq("status", "pending").execute().data or [])
        names = {p["player_id"]: p["name"] for p in players}
        for c in claims:
            col, button = st.columns([3, 1])
            col.write(f"{names.get(str(c['player_id']), 'Player')}: ${float(c['bid']):g}")
            if button.button("Cancel", key=f"waiver_cancel_{c['id']}"):
                try:
                    client.rpc("cancel_waiver_claim_authenticated", {"p_request": {"claim_id": c["id"]}}).execute()
                    st.rerun()
                except Exception as exc:
                    st.error(_error(exc))

        st.markdown("#### Drop a player")
        gone = st.selectbox("Player", [None] + mine, format_func=lambda p: "Choose a player" if p is None else label(p), key="waiver_drop_only")
        if gone is not None and st.button(f"Drop {gone['name']}", key="waiver_drop_send"):
            try:
                out = client.rpc("drop_player_authenticated", {"p_request": {"league_id": league_id, "player_id": gone["player_id"]}}).execute().data or {}
                dead = float((out or {}).get("dead_cap") or 0)
                st.success(f"{gone['name']} dropped. " + (f"${dead:g} dead cap in total." if dead else "No dead cap."))
            except Exception as exc:
                st.error(_error(exc))
