# pages/07_History.py
# ------------------------------------------------------------
# History
# Every season since the league began: champions and rings,
# all-time standings, each season's table, head to head,
# records, trades and rookie drafts. Same numbers as the app's
# Settings > History (api/league_history.py).
# ------------------------------------------------------------

import html
import os
import sys
from pathlib import Path

import streamlit as st

from auth import require_login, _sb
from components.sidebar_nav import render_nav
from services.app_context import get_user_id, resolve_my_team

ICON = Path(__file__).resolve().parents[1] / "assets" / "page_icon.png"

st.set_page_config(page_title="Legacy Dynasty — History", page_icon=str(ICON), layout="wide", initial_sidebar_state="expanded")

render_nav()

PAGES_DIR = os.path.abspath(os.path.dirname(__file__))
ROOT_DIR = os.path.abspath(os.path.join(PAGES_DIR, ".."))
sys.path.append(ROOT_DIR)

from api import league_history, teams  # noqa: E402

require_login("home.py")

access = st.session_state.get("sb_access_token")
refresh = st.session_state.get("sb_refresh_token")
league_id = st.session_state.get("active_league_id") or st.session_state.get("import_league_id")
if not access:
    st.error("No access token. Please sign in again.")
    st.stop()
if not league_id:
    st.error("No league selected. Go back to League Setup.")
    st.stop()

sb = _sb(access)
try:
    sb.auth.set_session(access, refresh)
except Exception:
    pass

st.markdown("""<style>html,body,[data-testid='stAppViewContainer']{background:#061311;color:#FFF5E7}
.ld-banner{border:1.5px solid #C89B4A;border-radius:18px;padding:16px;margin-bottom:12px;background:#1C2414;text-align:center}
.ld-banner.open{border:1px dashed #3A3524;background:#0E201A}
.ld-year{color:#C89B4A;font-size:12px;font-weight:800;letter-spacing:1.5px}
.ld-champ{font-size:24px;font-weight:800;margin-top:4px}
.ld-sub{color:#C8BEAD;font-size:13px}
.ld-rec{display:flex;justify-content:space-between;align-items:center;border:1px solid #3A3524;border-radius:16px;padding:12px 16px;margin-bottom:10px;background:#0E201A}
.ld-rec b{color:#C89B4A;font-size:22px}
.ld-lab{color:#C89B4A;font-size:11px;font-weight:800;letter-spacing:1px}
</style>""", unsafe_allow_html=True)


@st.cache_data(ttl=600, show_spinner="Loading league history…")
def _history(league_id: str, _client) -> dict:
    name = ((_client.table("leagues").select("name").eq("id", league_id).limit(1).execute().data or [{}])[0].get("name")) or "League"
    rows = [{"owner_name": t["owner_name"], "team_name": t.get("team_name"), "sleeper_roster_id": t.get("roster_id")}
            for t in teams.league_teams(_client, league_id)]
    return league_history.load(_client, league_id, name, rows, None)


h = _history(league_id, sb)
try:
    me = (resolve_my_team(get_user_id(), league_id) or {}).get("owner_name")
except Exception:
    me = None
e = html.escape

st.title("History")
if not h["seasons"]:
    st.info("History fills in once the first week is final.")
    st.stop()

awards = h.get("awards") or []
tabs = st.tabs((["Awards"] if awards else []) + ["Champions", "All-time", "Seasons", "Rivals", "Records", "Moves"])
if awards:
    tabs, award_tab = tabs[1:], tabs[0]
    with award_tab:  # same awards as the app's History > Awards (api/season_awards.py)
        pick = st.radio("Season", [a["season"] for a in awards], horizontal=True, key="award_year", label_visibility="collapsed")
        a = next(x for x in awards if x["season"] == pick)
        m = a.get("moy")
        if m:
            parts = "".join(f"<span style='display:inline-block;width:31%;margin:3px 1%;padding:6px 0;border-radius:10px;background:#0E201A'>"
                            f"<span class='ld-lab' style='color:#C8BEAD'>{e(k)}</span><br><b style='font-size:16px'>{e(g)}</b></span>" for k, g in m["parts"])
            st.markdown(f"<div class='ld-banner'><div class='ld-year'>{pick} MANAGER OF THE YEAR</div><div style='font-size:36px'>👔</div>"
                        f"<div class='ld-champ'>{e(m['name'])}</div><div class='ld-sub'>{e(m['team'])}</div>"
                        f"<div style='display:inline-block;margin-top:8px;padding:3px 14px;border-radius:10px;background:#C89B4A;color:#061311;font-size:22px;font-weight:900'>{e(m['grade'])}</div>"
                        f"<div style='margin-top:10px'>{parts}</div><div style='color:#C89B4A;font-weight:800;margin-top:8px'>{e(m['score'])}</div></div>",
                        unsafe_allow_html=True)
            with st.expander("Every manager's grades"):
                st.dataframe([{"#": i + 1, "Manager": r["name"], "Pts": r["pts"], **dict(zip(a["columns"], r["parts"])), "Overall": r["grade"]}
                              for i, r in enumerate(a["managers"])], hide_index=True, use_container_width=True)
                st.caption("Auction, lineups, finish, trades, waivers and rookies. Fixed scale, not a curve.")
        for g in a["groups"]:
            st.markdown(f"#### {e(g['title'].title())}")
            for x in g["awards"]:
                w = x["win"]
                sub = " · ".join(v for v in (w.get("team"), w.get("detail")) if v)
                tag = f" <span class='ld-lab' style='border:1px solid #C89B4A;border-radius:6px;padding:0 5px'>{e(w['tag'])}</span>" if w.get("tag") else ""
                extra = ""
                if x.get("runner"):
                    r = x["runner"]
                    extra = f"<div class='ld-sub' style='margin-top:6px'>Runner-up: {e(r['name'])} ({e(r.get('detail') or '')}) {e(r['value'])}</div>"
                if x.get("pieces"):
                    extra = "<div class='ld-sub' style='margin-top:6px'>" + " | ".join(f"<b>{e(p['owner'])}</b> gets {e(', '.join(p['gets']))}" for p in x["pieces"]) + "</div>"
                st.markdown(f"<div class='ld-rec'><div><div class='ld-lab'>{x['icon']} {e(x['label'])}</div><div style='font-weight:800;font-size:16px'>{e(w['name'])}{tag}</div>"
                            f"<div class='ld-sub'>{e(sub)}</div>{extra}</div><b>{e(w['value'])}</b></div>", unsafe_allow_html=True)
                if x.get("sheet") == "contracts" and x["key"] == "worst":
                    best, worst = st.columns(2)
                    for col, key, title in ((best, "best", "Best 5"), (worst, "worst", "Worst 5")):
                        col.markdown(f"**{title}**")
                        col.dataframe([{"Player": c["name"], "Who": c["who"], "Salary": c["salary"], "Pts": c["pts"], "": c["value"]}
                                       for c in a["contracts"][key]], hide_index=True, use_container_width=True)

with tabs[0]:
    for c in h["champions"]:
        if c.get("in_progress"):
            st.markdown(f"<div class='ld-banner open'><div class='ld-year'>{c['season']}</div><div class='ld-champ'>Title up for grabs</div>"
                        f"<div class='ld-sub'>{e(c.get('note') or '')}</div></div>", unsafe_allow_html=True)
            continue
        final = f"{c['score']:.1f}-{c['opp_score']:.1f}" if c.get("score") is not None else "-"
        st.markdown(f"<div class='ld-banner'><div class='ld-year'>{c['season']} CHAMPION</div><div style='font-size:36px'>🏆</div>"
                    f"<div class='ld-champ'>{e(c['champion'])}</div><div class='ld-sub'>{e((h['owners'].get(c['champion']) or {}).get('team_name') or '')}</div>"
                    f"<div class='ld-sub' style='margin-top:8px'>{c.get('seed')} seed · {c.get('record')} · beat {e(c.get('runner_up') or '')} {final} in the final</div></div>",
                    unsafe_allow_html=True)
        if c.get("roster"):
            with st.expander(f"{c['season']} title roster"):
                st.write(" · ".join(f"{p['position']} {p['name']}" for p in c["roster"]))
    if h.get("rings"):
        st.subheader("Rings")
        st.dataframe([{"Player": r["name"], "Pos": r["position"], "Rings": r["count"],
                       "Won with": " · ".join(f"{w['season']} {w['owner']}" for w in r["wins"])} for r in h["rings"]],
                     hide_index=True, use_container_width=True)

with tabs[1]:
    st.dataframe([{"Owner": o["name"], "Titles": o["titles"], "SP": o["sp"], "W-L": f"{o['w']}-{o['l']}", "Top-5": o["t5"],
                   "PF": round(o["pf"]), "PA": round(o["pa"]), "Avg finish": o["avg_finish"], "Playoffs": f"{o['playoff_w']}-{o['playoff_l']}",
                   "Best week": o["best_week"]["points"]} for o in h["alltime"]], hide_index=True, use_container_width=True)
    st.caption("SP = standing points (2 per win, 1 per top-5 week). Avg finish = regular-season finish in finished seasons.")

with tabs[2]:
    year = st.radio("Season", h["seasons"], horizontal=True, label_visibility="collapsed")
    place = {1: "🏆 Champion", 2: "Runner-up", 3: "3rd", 4: "4th"}
    st.dataframe([{"#": r["rank"], "Owner": r["name"], "SP": r["sp"], "W-L": f"{r['w']}-{r['l']}", "Top-5": r["t5"], "PF": r["pf"], "PA": r["pa"],
                   "Playoffs": place.get(r["playoff"] or 0, "")} for r in h["tables"][str(year)]], hide_index=True, use_container_width=True)

with tabs[3]:
    names = sorted(o["name"] for o in h["alltime"])
    grid = []
    for a in names:
        row = {"Owner": a}
        for b in names:
            p = h["h2h"].get(a, {}).get(b)
            row[b.split(" ")[0]] = "" if a == b else (f"{p['w']}-{p['l']}" if p else "-")
        grid.append(row)
    st.dataframe(grid, hide_index=True, use_container_width=True)
    st.caption("Read across: each row's record against the owner on top. Regular season and playoffs.")
    a = st.selectbox("Owner", names, index=names.index(me) if me in names else 0)
    b = st.selectbox("Against", [n for n in names if n != a])
    pair = h["h2h"].get(a, {}).get(b)
    if pair:
        st.markdown(f"**{e(a)} {pair['w']}-{pair['l']} vs {e(b)}**")
        st.dataframe([{"Season": g["season"], "Week": g["week"], "Result": "W" if g["won"] else "L", "Score": f"{g['pts']:.1f}-{g['opp']:.1f}",
                       "Playoffs": "yes" if g["playoff"] else ""} for g in reversed(pair["games"])], hide_index=True, use_container_width=True)

with tabs[4]:
    last_group = None
    for r in h["records"]:
        if r.get("group") != last_group:
            last_group = r.get("group")
            st.markdown(f"#### {e(last_group or '')}")
        st.markdown(f"<div class='ld-rec'><div><div class='ld-lab'>{e(r['label'].upper())}</div><div style='font-weight:800;font-size:16px'>{e(r['name'])}</div>"
                    f"<div class='ld-sub'>{e(r['detail'])}</div></div><b>{e(r['value'])}</b></div>", unsafe_allow_html=True)

with tabs[5]:
    kind = st.radio("Show", ["Trades", "Drafts"], horizontal=True, label_visibility="collapsed")
    years = h["seasons"] if kind == "Trades" else [y for y in h["seasons"] if h["drafts"].get(str(y))]
    if years:
        y = st.radio("Year", years, horizontal=True, key="moves_year", label_visibility="collapsed")
        if kind == "Trades":
            trades = [t for t in h["trades"] if t["season"] == y]
            if not trades:
                st.caption(f"No trades in {y}.")
            for t in trades:
                cols = st.columns(len(t["sides"]))
                st.caption(f"{'Week ' + str(t['week']) if t['week'] else 'Offseason'} · {t['date']}")
                for col, side in zip(cols, t["sides"]):
                    g = side.get("grade")
                    head = f"**{e(side['owner'])} gets**" + (f" · **{g['grade']}** ({g['wins']:+.1f} wins{', still settling' if g.get('settling') else ''})" if g else "")
                    col.markdown(head + "  \n" + "  \n".join(e(x) for x in side["gets"]))
                if t.get("summary"):
                    with st.expander("Why this grade"):
                        st.write(t["summary"])
                st.divider()
        else:
            st.dataframe([{"Pick": p["pick"], "Player": p["player"], "Pos": p["pos"], "Owner": p["owner"]} for p in h["drafts"][str(y)]],
                         hide_index=True, use_container_width=True)
