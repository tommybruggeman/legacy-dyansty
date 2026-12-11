"""Streamlit-side helpers that connect the GM Assistant page to League AI."""
from __future__ import annotations

from typing import Any

import streamlit as st

from auth import auth_client
from league_ai import runtime
from league_ai.config import load_config
from league_ai.nfl_data import bye_weeks
from league_ai.service import AnswerResult, load_league_rules
from league_ai.memory import Memory
from league_ai.learning import Ledger
from league_ai.usage import record as record_usage, row_from_trace
from league_ai.sleeper_roster import fill_from_sleeper
from services.team_roster_state import load_team_state
from league_ai.tools import ToolRegistry

MODE_KEY = "gm_assistant_mode"
MEMORY_EPOCH_KEY = "league_ai_memory_epoch"
CONVERSATION_KEY = "league_ai_conversation_id"
LEAGUE_AI = "League AI"
GM_BRAIN = "GM Brain (legacy)"


def league_ai_available() -> tuple[bool, str]:
    cfg = load_config()
    if not cfg.enabled:
        return False, "League AI is turned off (LEAGUE_AI_ENABLED)."
    if not cfg.api_key_present:
        return False, "League AI needs ANTHROPIC_API_KEY in .env (local) or Streamlit secrets (cloud)."
    return True, f"League AI ready · {cfg.model}"


_league_row = runtime.league_row
_standings_loader = runtime.standings_loader


@st.cache_data(ttl=300, show_spinner=False)
def _cached_state(league_id: str, season: int, user_id: str, epoch: int) -> dict:
    client = auth_client()
    # Sleeper-rostered players without a contract this season are added (at $0, flagged) so the GM sees whole rosters
    return fill_from_sleeper(client, load_team_state(client, league_id, season), runtime.league_row(client, league_id).get("sleeper_league_id"), league_id)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_rules(league_id: str, user_id: str, epoch: int) -> dict:
    return load_league_rules(auth_client(), league_id)


@st.cache_data(ttl=300, show_spinner=False)
def _cached_pack(league_id: str, season: int, league_team_id: str, user_id: str, epoch: int, sleeper_league_id: str | None, league_name: str, owner_name: str, team_name: str, role: str, memory_epoch: int = 0) -> str:
    owner = runtime.Owner(user_id=user_id, league_id=league_id, league_team_id=league_team_id, season=season, owner_name=owner_name, team_name=team_name, role=role)
    return runtime.build_owner_pack(auth_client(), owner, state=_cached_state(league_id, season, user_id, epoch), rules=_cached_rules(league_id, user_id, epoch),
                                    league={"name": league_name, "sleeper_league_id": sleeper_league_id})


TOOL_STATUS = runtime.TOOL_STATUS


class LiveAnswer:
    """Streams an answer into the chat bubble: a status line for each tool, text as it arrives."""

    def __init__(self) -> None:
        self.status = st.empty()
        self.body = st.empty()
        self.text = ""
        self.status.caption("Thinking…")

    def __call__(self, kind: str, payload: Any) -> None:
        if kind == "reset":
            self.text = ""  # text before a lookup is replaced by the next round's answer
        elif kind == "round" and self.text:
            self.text += "\n\n"
        elif kind == "tool":
            self.status.caption(TOOL_STATUS.get(str(payload), "Checking the data") + "…")
            self.body.empty()
        elif kind == "text":
            self.text += str(payload or "")
            self.status.empty()
            self.body.markdown(self.text.replace("$", "\\$") + " ▌")

    def finish(self) -> None:
        self.status.empty()
        self.body.empty()


def _owner(request_context: Any, team: dict) -> runtime.Owner:
    owner_name = request_context.owner_name or team.get("owner_name") or team.get("team_name") or "Owner"
    return runtime.Owner(user_id=request_context.user_id, league_id=request_context.league_id, league_team_id=request_context.league_team_id,
                         season=int(request_context.current_season), owner_name=owner_name,
                         team_name=request_context.team_name or team.get("team_name") or owner_name, role=request_context.role or team.get("role") or "owner")


def app_session(request_context: Any, team: dict) -> Any:
    """The app server's Front Office session for this owner, so the website runs the same Assistant GM and the same numbers."""
    from api import front_office as app_fo

    client = auth_client()
    owner = _owner(request_context, team)
    return app_fo.Session(client, owner, _league_row(client, owner.league_id).get("sleeper_league_id"))


def run_league_ai(*, request_context: Any, team: dict, question: str, history: list[dict[str, str]], tools: ToolRegistry | None = None, on_event: Any = None,
                  week_context: str | None = None, fo: dict | None = None, images: list[Any] | None = None) -> AnswerResult:
    from api import front_office as app_fo

    client = auth_client()
    owner = _owner(request_context, team)
    league = _league_row(client, owner.league_id)
    epoch = int(st.session_state.get("team_state_cache_epoch", 0))
    memory_epoch = int(st.session_state.get(MEMORY_EPOCH_KEY, 0))
    pack = _cached_pack(
        owner.league_id, owner.season, owner.league_team_id, owner.user_id, epoch,
        league.get("sleeper_league_id"), league.get("name") or "the league", owner.owner_name, owner.team_name, owner.role, memory_epoch,
    )
    session = seen = None
    if tools is None:
        # Same tools as the app (playoff and matchup odds, Sleeper-rostered players); the state keeps the website's edit-aware cache.
        session = app_session(request_context, team)
        tools, seen = app_fo.gm_tools(session, fo, question=lambda: question, conversation_id=lambda: st.session_state.get(CONVERSATION_KEY),
                                      state=_cached_state(owner.league_id, owner.season, owner.user_id, epoch))
    # the live league scoreboard (every matchup, last week's results, standings, NFL scores), same as the app's
    week_context = app_fo.live_context(session or app_session(request_context, team), fo, week_context)
    turn = runtime.chat_turn(client, owner, question=question, history=history, conversation_id=st.session_state.get(CONVERSATION_KEY),
                             pack=pack, tools=tools, on_event=on_event, week_context=week_context, **({"images": images} if images else {}),
                             **({"assistant_extra": lambda: app_fo._saved_moves(session)} if session is not None else {}),
                             **({"shadow_tools": app_fo.shadow_tools(session, fo, question, lambda: st.session_state.get(CONVERSATION_KEY),
                                                                     state=_cached_state(owner.league_id, owner.season, owner.user_id, epoch))}
                                if session is not None else {}))
    turn.result.moves = app_fo.move_cards(session) if session is not None and turn.result.ok else []
    if session is not None and turn.result.ok:
        try:
            app_fo.after_answer(session, seen, conversation_id=turn.conversation_id, question=question, answer=turn.result.text)
        except Exception as exc:
            print(f"FRONT_OFFICE_TRIAL_ERROR {type(exc).__name__}", flush=True)
    if turn.notes_changed:
        st.session_state[MEMORY_EPOCH_KEY] = memory_epoch + 1  # rebuild the pack next turn so new notes show
    if turn.conversation_id:
        st.session_state[CONVERSATION_KEY] = turn.conversation_id
    return turn.result


def settle_move(request_context: Any, team: dict, move_id: str, action: str, option_id: str | None = None) -> dict[str, Any]:
    """The owner tapped Confirm or Dismiss on a move card the GM proposed (same call the app makes)."""
    from api import front_office as app_fo
    from api import gm_moves

    conversation_id = st.session_state.get(CONVERSATION_KEY)
    if not conversation_id:
        return {"id": move_id, "status": gm_moves.FAILED, "result": "Start a conversation first."}
    try:
        return app_fo.settle_move(app_session(request_context, team), str(conversation_id), move_id, action, option_id)
    except gm_moves.MoveError as exc:
        return {"id": move_id, "status": gm_moves.FAILED, "result": str(exc)}


def resume_conversation(request_context: Any) -> list[dict[str, str]] | None:
    """The owner's most recent saved League AI conversation, if any (used when the page has no history yet)."""
    try:
        memory = Memory(auth_client(), league_id=request_context.league_id, user_id=request_context.user_id, league_team_id=request_context.league_team_id, owner_name=request_context.owner_name or "")
        latest = memory.latest_conversation()
    except Exception:
        return None
    if not latest or not latest.get("messages"):
        return None
    st.session_state[CONVERSATION_KEY] = latest["id"]
    from api.front_office import history_message

    return [history_message(m) for m in latest["messages"]]


def start_new_conversation() -> None:
    st.session_state.pop(CONVERSATION_KEY, None)


def list_conversations(request_context: Any) -> list[dict[str, Any]]:
    memory = Memory(auth_client(), league_id=request_context.league_id, user_id=request_context.user_id, league_team_id=request_context.league_team_id, owner_name=request_context.owner_name or "")
    return memory.list_conversations()


def load_conversation(request_context: Any, conversation_id: str) -> list[dict[str, str]] | None:
    memory = Memory(auth_client(), league_id=request_context.league_id, user_id=request_context.user_id, league_team_id=request_context.league_team_id, owner_name=request_context.owner_name or "")
    row = memory.get_conversation(conversation_id)
    if not row or not row.get("messages"):
        return None
    st.session_state[CONVERSATION_KEY] = row["id"]
    from api.front_office import history_message

    msgs = [history_message(m) for m in row["messages"]]
    return [m for m in msgs if not str(m.get("content", "")).startswith("Hi, I'm **Coach Condor**")]


# ---- presentation -----------------------------------------------------------

QUICK_PROMPTS = [
    "Am I a contender this year? Be honest.",
    "Which contract is hurting me most?",
    "Injury check on my starters this week.",
    "Find me a realistic trade for a WR upgrade.",
    "Who should I target on waivers, and at what price?",
]


def league_ai_opening(owner_name: str | None, league_name: str | None = None, ready: bool = True) -> str:
    first = (owner_name or "").split(" ")[0] or "there"
    if not ready:
        return f"Hey {first}. League AI isn't configured on this deployment yet, so I'm running in the legacy GM Brain mode for now."
    return (
        f"Hey {first}, I'm League AI, your co-GM. I've got every contract, cap number, pick and rule in "
        f"{league_name or 'the league'}, every trade, pickup and matchup going back seasons, plus live NFL stats, "
        "injuries and market values. Ask me anything about your team, another team, a player, a trade, or the draft."
    )


LEAGUE_AI_CSS = """
<style>
.lai-header { padding: 1.1rem 0 0.4rem 0; display: flex; align-items: baseline; gap: .8rem; flex-wrap: wrap; }
.lai-header h1 { margin: 0; letter-spacing: .01em; }
.lai-badge { display: inline-block; padding: .2rem .6rem; border-radius: 999px; border: 1px solid rgba(226,188,91,.55);
             background: rgba(226,188,91,.10); color: #E2BC5B; font-size: .78rem; font-weight: 800; letter-spacing: .08em; text-transform: uppercase; }
.lai-subtitle { opacity: .74; margin: .1rem 0 .9rem 0; }
.lai-status { opacity: .6; font-size: .82rem; margin-bottom: .6rem; }
[data-testid="stChatMessageContent"] { font-size: 1.04rem; line-height: 1.6; }
[data-testid="stChatMessageContent"] table { font-size: .95rem; }
[data-testid="stChatMessageContent"] th { color: #E2BC5B; }
.st-key-lai_prompts button { border-radius: 999px !important; border: 1px solid rgba(226,188,91,.4) !important;
             background: rgba(255,255,255,.03) !important; font-size: .86rem !important; padding: .35rem .8rem !important; white-space: nowrap; }
.st-key-lai_prompts button:hover { border-color: #E2BC5B !important; background: rgba(226,188,91,.12) !important; }
</style>
"""


def render_league_ai_header(status_text: str, league_name: str | None = None) -> None:
    st.markdown(LEAGUE_AI_CSS, unsafe_allow_html=True)
    st.markdown(
        f"""
        <div class="lai-header"><h1>League AI</h1><span class="lai-badge">co-GM</span></div>
        <p class="lai-subtitle">Contracts, cap, trades, injuries, history and the draft for {league_name or 'your league'}. Ask anything.</p>
        <div class="lai-status">{status_text}</div>
        """,
        unsafe_allow_html=True,
    )


def render_quick_prompts() -> str | None:
    """Prompt chips in a row; returns the clicked prompt, if any."""
    with st.container(key="lai_prompts"):
        cols = st.columns(len(QUICK_PROMPTS))
        for col, text in zip(cols, QUICK_PROMPTS):
            with col:
                if st.button(text, key=f"lai_prompt_{abs(hash(text))}", use_container_width=True):
                    return text
    return None


# ---- Front Office ---------------------------------------------------------------

from league_ai.front_office import (  # noqa: E402
    mobile_status,
    brief_fingerprint,
    brief_facts, merge_brief, rotating_prompts, current_opponent, generate_brief, load_brief, nfl_week, save_brief,
)


@st.cache_data(ttl=60, show_spinner=False)
def _cached_nfl_week(season: int | None = None) -> int:
    """This NFL week from our own schedule (Sleeper only when it isn't loaded), same as the app's API."""
    if season is None:
        return nfl_week()
    return runtime.current_week(auth_client(), int(season))


@st.cache_data(ttl=60, show_spinner=False)
def _cached_standings(league_id: str, season: int, user_id: str, sleeper_league_id: str | None) -> list[dict]:
    return runtime.standings(auth_client(), league_id, season, sleeper_league_id)


@st.cache_data(ttl=1800, show_spinner=False)
def _cached_roster_positions(league_id: str, sleeper_league_id: str | None, user_id: str) -> list[str]:
    return runtime.roster_positions(auth_client(), league_id, sleeper_league_id)


@st.cache_data(ttl=3600, show_spinner=False)
def _cached_playoff_start(sleeper_league_id: str | None, league_id: str | None = None, user_id: str = "") -> int | None:
    return runtime.playoff_start(sleeper_league_id, auth_client() if league_id else None, league_id)


@st.cache_data(ttl=12 * 3600, show_spinner=False)
def _cached_byes(season: int) -> dict[str, int]:
    """NFL team -> bye week for the season (the schedule is fixed, so one query per half day)."""
    return bye_weeks(auth_client(), season)


@st.cache_data(ttl=6 * 3600, show_spinner=False)
def _cached_power(league_id: str, season: int, user_id: str, epoch: int, positions: tuple[str, ...], actual_ppg: tuple[tuple[str, float], ...] = (), week: int = 0) -> list[dict]:
    return runtime.power_rows(auth_client(), league_id, season, state=_cached_state(league_id, season, user_id, epoch), positions=list(positions),
                              actual_ppg=dict(actual_ppg), week=week, byes=_cached_byes(season))


@st.cache_data(ttl=1800, show_spinner=False)
def _cached_opponent(sleeper_league_id: str | None, week: int, roster_to_owner: tuple[tuple[int, str], ...], my_roster_id: int | None) -> dict | None:
    from league_ai import live_week  # our own week's pairings (our playoff bracket included)
    return current_opponent(sleeper_league_id, week, dict(roster_to_owner), my_roster_id, live_week.matchup_json(auth_client(), sleeper_league_id))


def front_office_data(*, request_context: Any, team: dict) -> dict[str, Any]:
    """Everything the Front Office header needs: tiles, rankings, opponent, week."""
    client = auth_client()
    owner = _owner(request_context, team)
    league_id, season, user_id = owner.league_id, owner.season, owner.user_id
    epoch = int(st.session_state.get("team_state_cache_epoch", 0))
    league = _league_row(client, league_id)
    sleeper_id = league.get("sleeper_league_id")
    positions = tuple(_cached_roster_positions(league_id, sleeper_id, user_id))
    load = runtime.Loaders(
        state=lambda: _cached_state(league_id, season, user_id, epoch),
        rules=lambda: _cached_rules(league_id, user_id, epoch),
        positions=lambda: list(positions),
        standings=lambda: _cached_standings(league_id, season, user_id, sleeper_id),
        week=lambda: _cached_nfl_week(season),
        byes=lambda: _cached_byes(season),
        power=lambda actual_ppg, week: _cached_power(league_id, season, user_id, epoch, positions, actual_ppg, week),
        opponent=lambda week, roster_to_owner, my_roster_id: _cached_opponent(sleeper_id, week, roster_to_owner, my_roster_id),
        playoff_start=lambda: _cached_playoff_start(sleeper_id, league_id, user_id),
    )
    return runtime.front_office_data(client, owner, league, load)


def weekly_brief(*, request_context: Any, team: dict, fo: dict, force: bool = False) -> dict | None:
    client = auth_client()
    league_id = request_context.league_id
    season = int(request_context.current_season)
    week = int(fo.get("week") or 0)
    fingerprint = brief_fingerprint(fo.get("data_brief"))
    if not force:
        cached = load_brief(client, league_id, request_context.user_id, season, week)
        if cached and cached.get("_fingerprint") in (None, fingerprint) and not (cached.get("_fingerprint") is None and _brief_older_than(cached, hours=24)):
            return cached
    cfg = load_config()
    if not cfg.ready:
        return None
    epoch = int(st.session_state.get("team_state_cache_epoch", 0))
    league = _league_row(client, league_id)
    owner_name = request_context.owner_name or team.get("owner_name") or "Owner"
    team_name = request_context.team_name or team.get("team_name") or owner_name
    role = request_context.role or team.get("role") or "owner"
    pack = _cached_pack(league_id, season, request_context.league_team_id, request_context.user_id, epoch, league.get("sleeper_league_id"), league.get("name") or "the league",
                        owner_name, team_name, role, int(st.session_state.get(MEMORY_EPOCH_KEY, 0)))
    state = _cached_state(league_id, season, request_context.user_id, epoch)
    opponent = fo.get("opponent")
    mine = next((r for r in fo.get("rankings") or [] if r.get("team_id") == request_context.league_team_id), None)
    facts = brief_facts(client, state=state, team_id=request_context.league_team_id, owner=owner_name, opponent=opponent, h2h=fo.get("h2h"), standings=fo.get("standings") or [],
                        weakest_slot=fo.get("weakest_slot"), salary_cap=float(fo.get("salary_cap") or 225),
                        on_bye=(fo.get("data_brief") or {}).get("byes"), matchups=(mine or {}).get("week_starters"))
    sections = generate_brief(pack=pack, tools=None, owner=owner_name, week=week, opponent=opponent["owner_name"] if opponent else None, facts=facts,
                              on_trace=lambda trace: record_usage(client, row_from_trace(trace, league_id=league_id, user_id=request_context.user_id, feature="brief")))
    if sections:
        sections["_fingerprint"] = fingerprint  # regenerate when injuries or the opponent change
        save_brief(client, league_id, request_context.user_id, request_context.league_team_id, season, week, sections)
    return sections


def _brief_older_than(sections: dict, hours: int) -> bool:
    """Briefs saved before fingerprints existed: refresh once they're a day old."""
    from datetime import datetime, timedelta, timezone

    try:
        made = datetime.fromisoformat(str(sections.get("_generated_at")).replace("Z", "+00:00"))
        return datetime.now(timezone.utc) - made > timedelta(hours=hours)
    except Exception:
        return False


FRONT_OFFICE_CSS = """
<style>
.fo-hdr { display:flex; align-items:center; gap:14px; flex-wrap:wrap; padding: .6rem 0 .2rem; }
.fo-hdr h1 { margin:0; font-size:2.2rem; }
.fo-badge { display:inline-block; padding:.2rem .6rem; border-radius:999px; border:1px solid rgba(226,188,91,.55); background:rgba(226,188,91,.10);
            color:#E2BC5B; font-size:.72rem; font-weight:800; letter-spacing:.08em; text-transform:uppercase; }
.fo-who { margin-left:auto; text-align:right; }
.fo-who .n { font-weight:800; }
.fo-who .m { opacity:.55; font-size:.8rem; }
.fo-tiles { display:grid; grid-template-columns:repeat(auto-fit,minmax(130px,1fr)); gap:12px; margin:14px 0 18px; }
@media (max-width: 900px) { .fo-tiles { grid-template-columns:repeat(3,1fr);} .fo-brief { grid-template-columns:1fr !important; } }
.fo-tile { border:1px solid rgba(226,188,91,.22); border-radius:14px; background:linear-gradient(180deg,rgba(255,255,255,.035),rgba(255,255,255,.015));
           padding:14px 10px; text-align:center; min-width:0; }
.fo-tile .v { font-size:1.5rem; font-weight:800; color:#F5EBD7; line-height:1.15; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.fo-tile .l { font-size:.68rem; letter-spacing:.1em; text-transform:uppercase; opacity:.6; margin-top:6px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.fo-tile .d { font-size:.78rem; opacity:.5; margin-top:2px; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
/* only warnings get color, so they stand out */
.fo-tile.warn { border-color:rgba(201,69,59,.55);} .fo-tile.warn .v { color:#F3A79F; }
.fo-sec { display:flex; align-items:baseline; gap:10px; margin:4px 0 8px; }
.fo-label { font-size:.72rem; letter-spacing:.12em; text-transform:uppercase; color:#E2BC5B; font-weight:800; }
.fo-note { opacity:.5; font-size:.78rem; }
.fo-brief { display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:18px; }
.fo-card { border:1px solid rgba(226,188,91,.3); border-radius:14px; background:rgba(255,255,255,.025); padding:14px 16px; min-height: 150px; }
.fo-card .fo-label { display:block; margin-bottom:8px; }
.fo-row { display:flex; justify-content:space-between; align-items:center; gap:10px; margin:5px 0; font-size:.95rem; }
.fo-row .nm { font-weight:600; }
.fo-tag { display:inline-block; font-size:.72rem; padding:2px 7px; border-radius:6px; background:rgba(201,69,59,.2); color:#F3A79F; white-space:nowrap; }
.fo-tag.ok { background:rgba(94,170,110,.2); color:#9BE0AC; }
.fo-call { margin-top:9px; padding-top:8px; border-top:1px solid rgba(255,255,255,.07); font-size:.9rem; opacity:.92; }
.fo-call b { color:#E2BC5B; }
.fo-bye { font-size:.9rem; opacity:.8; margin:2px 0 8px; } .fo-bye b { color:#E2BC5B; font-weight:700; }
.fo-headline { font-size:1.2rem; font-weight:800; margin:2px 0 4px; }
[data-testid="stHorizontalBlock"]:has(.fo-footer-marker) { margin-top:10px; }
.fo-contracts { opacity:.75; font-size:.88rem; margin:8px 0 4px; }
[data-testid="stChatMessageContent"] { font-size:1.03rem; line-height:1.58; }
[data-testid="stChatMessageContent"] th { color:#E2BC5B; }
.st-key-lai_prompts button { border-radius:999px !important; border:1px solid rgba(226,188,91,.4) !important; background:rgba(255,255,255,.03) !important;
             font-size:.85rem !important; padding:.3rem .8rem !important; white-space:nowrap; }
.st-key-lai_prompts button:hover { border-color:#E2BC5B !important; background:rgba(226,188,91,.12) !important; }
/* Chip buttons look like pills everywhere */
[data-testid="stHorizontalBlock"]:has(.fo-chips-marker) button { border-radius:999px !important; border:1px solid rgba(226,188,91,.4) !important;
             background:rgba(255,255,255,.03) !important; font-size:.85rem !important; padding:.3rem .8rem !important; white-space:nowrap; }
[data-testid="stHorizontalBlock"]:has(.fo-chips-marker) button:hover { border-color:#E2BC5B !important; background:rgba(226,188,91,.12) !important; }
[data-testid="stElementContainer"]:has(.fo-chips-marker), [data-testid="stElementContainer"]:has(.fo-footer-marker) { display:none !important; }
/* Weekly brief, report card and starter topics step aside once you tap into the chat box (or have typed something) */
body:has([data-testid="stChatInput"]:focus-within) :is(.st-key-lai_prompts, .st-key-fo_week),
body:has([data-testid="stChatInput"] textarea:not(:placeholder-shown)) :is(.st-key-lai_prompts, .st-key-fo_week) { display:none !important; }
/* ☰ popover: plain glyph, no box, no caret */
[data-testid="stHorizontalBlock"]:has(.fo-hdr) [data-testid="stPopover"] button { border:none !important; background:transparent !important; font-size:1.5rem !important; padding:0 .2rem !important; color:#F5EBD7 !important; min-height:0 !important; }
[data-testid="stHorizontalBlock"]:has(.fo-hdr) [data-testid="stPopover"] button svg { display:none !important; }
[data-testid="stHorizontalBlock"]:has(.fo-hdr) [data-testid="stPopover"] { display:flex; justify-content:flex-end; }
.fo-mobile { display:none; }
/* Desktop: no ☰, header spans the row */
@media (min-width: 641px) {
  [data-testid="stHorizontalBlock"]:has(.fo-hdr) > [data-testid="stColumn"]:last-child { display:none !important; }
  [data-testid="stHorizontalBlock"]:has(.fo-hdr) > [data-testid="stColumn"]:first-child { flex:1 1 100% !important; width:100% !important; }
}
/* ---- Phone layout: Option A, nothing but the conversation ---- */
@media (max-width: 640px) {
  .block-container { padding-top:1.2rem !important; padding-bottom:9.5rem !important; }
  body:has([data-testid="stChatInput"]:focus-within) .block-container,
  .block-container:not(:has(.fo-chips-marker)) { padding-bottom:6rem !important; }
  .fo-tiles, .fo-sec, .fo-brief, .fo-card, .fo-who { display:none !important; }
  .fo-hdr { padding:0; gap:10px; align-items:center; }
  .fo-hdr h1 { font-size:1.75rem; }
  .fo-badge { font-size:.62rem; padding:.18rem .55rem; margin:0; }
  [data-testid="stHorizontalBlock"]:has(.fo-hdr) { flex-direction:row !important; flex-wrap:nowrap !important; align-items:center !important; border-bottom:1px solid rgba(226,188,91,.16); padding-bottom:.5rem; }
  [data-testid="stHorizontalBlock"]:has(.fo-hdr) > [data-testid="stColumn"]:first-child { flex:1 1 auto !important; width:auto !important; min-width:0 !important; }
  [data-testid="stHorizontalBlock"]:has(.fo-hdr) > [data-testid="stColumn"]:last-child { flex:0 0 auto !important; width:auto !important; min-width:0 !important; }
  .fo-mobile { display:block; text-align:center; opacity:.55; font-size:.8rem; margin:.2rem 0 .2rem; }
  /* desktop footer hidden on phones (☰ has the same controls) */
  [data-testid="stHorizontalBlock"]:has(.fo-footer-marker) { display:none !important; }
  /* starter chips pinned just above the input, scrolling sideways */
  [data-testid="stHorizontalBlock"]:has(.fo-chips-marker) { position:fixed; left:0; right:0; bottom:6.4rem; z-index:100000; margin:0; padding:.4rem 1rem .5rem;
             flex-direction:row !important; flex-wrap:nowrap !important; overflow-x:auto; gap:.45rem !important; scrollbar-width:none;
             background:#0B1615; }
  [data-testid="stHorizontalBlock"]:has(.fo-chips-marker)::-webkit-scrollbar { display:none; }
  [data-testid="stHorizontalBlock"]:has(.fo-chips-marker) [data-testid="stColumn"] { flex:0 0 auto !important; width:auto !important; min-width:0 !important; }
  [data-testid="stHorizontalBlock"]:has(.fo-chips-marker) button { font-size:.82rem !important; padding:.3rem .8rem !important; }
  /* rounded pill input */
  [data-testid="stBottom"] > div { padding-top:.4rem !important; }
  [data-testid="stChatInput"], [data-testid="stChatInput"] > div, [data-testid="stChatInput"] [data-baseweb="textarea"], [data-testid="stChatInput"] [data-baseweb="base-input"] {
             border-radius:26px !important; }
  [data-testid="stChatInput"] { border:1px solid rgba(226,188,91,.55) !important; background:rgba(255,255,255,.03) !important; overflow:hidden; }
  [data-testid="stChatInput"] [data-baseweb="textarea"], [data-testid="stChatInput"] [data-baseweb="base-input"], [data-testid="stChatInput"] textarea { border:none !important; background:transparent !important; box-shadow:none !important; }
  [data-testid="stChatInput"] textarea { padding-left:.9rem !important; }
  [data-testid="stChatInputSubmitButton"] { border-radius:50% !important; }
  [data-testid="stChatMessage"] { padding:.4rem 0; }
  [data-testid="stChatMessageContent"] { font-size:.95rem; line-height:1.5; }
}
</style>
"""

FO_PROMPTS = ["Am I a contender?", "Worst contract on my team", "Injury check on my starters", "Find me a WR trade", "Waiver targets and prices", "Plan my 2027 draft"]




def _esc(text: Any) -> str:
    import html

    return html.escape(str(text or ""))


def render_front_office_header(owner_name: str, week: int, freshness: str) -> None:
    """Title + badge, owner and week on the right. `freshness` (model status) stays off the page; problems show as a warning."""
    st.markdown(FRONT_OFFICE_CSS, unsafe_allow_html=True)
    st.markdown(
        f'<div class="fo-hdr"><h1>Front Office</h1><span class="fo-badge">Assistant GM</span>'
        f'<div class="fo-who"><div class="n">{_esc(owner_name)}</div><div class="m">Week {week}</div></div></div>',
        unsafe_allow_html=True,
    )


def _svg_avatar(text: str, bg: str, fg: str) -> str:
    from urllib.parse import quote

    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">'
           f'<rect width="64" height="64" rx="14" fill="{bg}"/>'
           f'<text x="32" y="41" text-anchor="middle" font-family="Helvetica,Arial,sans-serif" font-size="26" font-weight="800" fill="{fg}">{text}</text></svg>')
    return "data:image/svg+xml;utf8," + quote(svg)


GM_AVATAR = _svg_avatar("GM", "#E2BC5B", "#0B1615")


def owner_avatar(owner_name: str | None) -> str:
    initial = ((owner_name or "").strip()[:1] or "?").upper()
    return _svg_avatar(initial, "#C9453B", "#FFFFFF")


def render_mobile_status(week: int, tiles: list[dict[str, Any]] | None) -> None:
    line = mobile_status(week, tiles)
    if line:
        st.markdown(f'<div class="fo-mobile">{_esc(line)}</div>', unsafe_allow_html=True)


def render_tiles(tiles: list[dict[str, Any]]) -> None:
    def cell(t: dict[str, Any]) -> str:
        label, _, detail = str(t.get("label") or "").partition("·")
        return (f'<div class="fo-tile {t.get("tone") or ""}"><div class="v">{_esc(t["value"])}</div><div class="l">{_esc(label.strip())}</div>'
                f'<div class="d">{_esc(detail.strip()) or "&nbsp;"}</div></div>')

    cells = "".join(cell(t) for t in tiles)
    st.markdown(f'<div class="fo-tiles">{cells}</div>', unsafe_allow_html=True)


def short_status(status: Any) -> str:
    """'Injured Reserve · not specified toe · est. Nov 25' -> 'IR · toe · Nov 25'."""
    parts = []
    for bit in str(status or "").split("·"):
        bit = bit.strip().replace("not specified", "").replace("est. ", "").strip()
        if bit.lower() == "injured reserve":
            bit = "IR"
        if bit:
            parts.append(bit)
    return " · ".join(parts)


def _tag_class(status: str) -> str:
    s = (status or "").lower()
    return "ok" if any(w in s for w in ("playing", "trending in", "cleared", "full", "healthy", "active")) else ""


def render_brief(brief: dict[str, Any] | None, *, generating: bool = False) -> None:
    st.markdown('<div class="fo-sec"><span class="fo-label">Weekly brief</span><span class="fo-note">Your injuries and this week\'s matchup, refreshed each week</span></div>', unsafe_allow_html=True)
    if brief is None:
        msg = "Writing this week's brief…" if generating else "The weekly brief needs the Assistant GM to be configured."
        st.markdown(f'<div class="fo-card"><span class="fo-note">{_esc(msg)}</span></div>', unsafe_allow_html=True)
        return
    inj = brief.get("injuries") or {}
    mu = brief.get("matchup") or {}
    items = (inj.get("items") or [])[:5]
    on_bye = [i.get("player") for i in items if str(i.get("status") or "").lower().startswith("bye")]
    hurt = [i for i in items if not str(i.get("status") or "").lower().startswith("bye")]
    bye_row = f'<div class="fo-bye"><b>On bye:</b> {_esc(", ".join(on_bye))}</div>' if on_bye else ""
    inj_rows = bye_row + ("".join(f'<div class="fo-row"><span class="nm">{_esc(i.get("player"))}</span><span class="fo-tag {_tag_class(i.get("status"))}">{_esc(short_status(i.get("status")))}</span></div>' for i in hurt)
                          or ("" if on_bye else '<div class="fo-row"><span class="fo-note">No injuries on your roster.</span></div>'))
    mu_rows = "".join(f'<div class="fo-row"><span>{_esc(l)}</span></div>' for l in (mu.get("lines") or [])[:4])
    call = f'<div class="fo-call"><b>Call:</b> {_esc(inj.get("call"))}</div>' if inj.get("call") else ""
    stakes = f'<div class="fo-call"><b>Stakes:</b> {_esc(mu.get("stakes"))}</div>' if mu.get("stakes") else ""
    # the opponent's name is on the tile above, so the card skips the "vs ..." headline unless there's no game
    headline = "" if (mu.get("headline") or "").startswith("vs ") else f'<div class="fo-headline">{_esc(mu.get("headline"))}</div>'
    html_out = (
        '<div class="fo-brief">'
        f'<div class="fo-card"><span class="fo-label">✚ Injuries &amp; lineup</span>{inj_rows}{call}</div>'
        f'<div class="fo-card"><span class="fo-label">⚔ This week\'s matchup</span>{headline}{mu_rows}{stakes}</div>'
        '</div>'
    )
    st.markdown(html_out, unsafe_allow_html=True)


def app_numbers(request_context: Any, team: dict, fo: dict | None) -> dict[str, Any]:
    """The app's Front Office numbers for this owner (playoff odds, this week's win chance, lineup moves), from the same code.
    Each piece is optional: a failure leaves it out and the page carries on."""
    from api import front_office as app_fo

    if not fo:
        return {}
    session = app_session(request_context, team)
    out: dict[str, Any] = {}
    try:
        out["odds"] = app_fo._my_odds(session.odds_summary(fo), session.owner.owner_name)
    except Exception as exc:
        print(f"FRONT_OFFICE_ODDS_ERROR {type(exc).__name__}", flush=True)
    try:
        _, win = session.my_week(fo)
        out["win"] = {"pct": round(100 * win["win"]), "opponent": win["opp"]} if win else None
    except Exception as exc:
        print(f"FRONT_OFFICE_WIN_ERROR {type(exc).__name__}", flush=True)
    try:
        out["moves"] = session.moves(fo)
    except Exception as exc:
        print(f"FRONT_OFFICE_MOVES_ERROR {type(exc).__name__}", flush=True)
    return out


def number_tiles(numbers: dict[str, Any]) -> list[dict[str, Any]]:
    """Playoff odds and this week's win chance as Front Office tiles."""
    tiles = []
    odds = numbers.get("odds")
    if odds:
        change = odds.get("change")
        moved = f"{'+' if change > 0 else ''}{change} this week" if change else f"{odds.get('weeks_left')} weeks left"
        tiles.append({"label": f"Playoff odds · {moved}", "value": f"{odds['pct']}%", "tone": "warn" if odds["pct"] < 25 else ""})
    win = numbers.get("win")
    if win:
        tiles.append({"label": f"Win chance · vs {win['opponent']}", "value": f"{win['pct']}%", "tone": "warn" if win["pct"] < 35 else ""})
    return tiles


def render_moves(moves: list[dict[str, str]] | None) -> None:
    """This week's lineup changes in Sleeper (same list as the app's Front Office)."""
    if moves is None:
        return
    st.markdown('<div class="fo-sec"><span class="fo-label">Lineup moves</span><span class="fo-note">Best lineup for this matchup vs your starters in Sleeper now</span></div>',
                unsafe_allow_html=True)
    if not moves:
        st.caption("Your lineup looks set.")
        return
    for m in moves:
        verb = "Start" if m["action"] == "start" else "Sit"
        slot = f" at {_esc(m['slot'])}" if m.get("slot") else ""
        note = f" <span class='fo-note'>{_esc(m['note'])}</span>" if m.get("note") else ""
        st.markdown(f"**{verb} {_esc(m['player'])}**{slot}{note}", unsafe_allow_html=True)


def _render_accuracy(client: Any, request_context: Any) -> None:
    """The weekly start/sit scorecard over every lineup in the league, same as the app's report card."""
    from league_ai import scorecard

    try:
        card = scorecard.load(client, request_context.league_id, request_context.user_id)
    except Exception:
        card = None
    if not card:
        return
    overall = card["overall"]
    st.markdown(f"**Start/sit accuracy, {card['season']}** <span class='fo-note'>every lineup in the league, graded</span>", unsafe_allow_html=True)
    lines = [f"- Engine right on {overall['engine']}% of {overall['calls']:,} calls vs owners {overall['owners']}%"]
    you = card.get("you")
    if you:
        lines.append(f"- You: {you['you']}% (the engine would have been {you['engine']}% on your {you['calls']} calls)")
    if card.get("by_position"):
        lines.append("- By position: " + " · ".join(f"{p['pos']} {p['engine']}% vs {p['owners']}%" for p in card["by_position"]))
    recent = (card.get("by_week") or [])[-6:]
    if recent:
        lines.append("- Last weeks: " + " · ".join(f"W{w['week']} {w['engine']}%" for w in recent))
    st.markdown("\n".join(lines))


def _render_projection_accuracy(client: Any, request_context: Any) -> None:
    """Weekly projections vs real scores and the learned position factors, same as the app's report card."""
    from league_ai import projection_calibration

    try:
        card = projection_calibration.card(client, request_context.league_id)
    except Exception:
        card = None
    overall = (card or {}).get("overall") or {}
    player = overall.get("as_shown") or overall.get("calibrated")
    if not player:
        return
    st.markdown(f"**Weekly projections, {card['season']}** <span class='fo-note'>every projection vs the real score</span>", unsafe_allow_html=True)
    team, before = overall.get("team_calibrated"), overall.get("shown")
    lines = [f"- Average miss {player['mae']:.1f} pts per player" + (f", {team['mae']:.1f} per team" if team else "") + f" ({player['n']:,} graded)"]
    if before:
        lines.append(f"- Before learning from results: {before['mae']:.1f} per player, running {abs(before['bias']):.1f} pts {'high' if before['bias'] < 0 else 'low'}")
    factors = card.get("factors") or {}
    scaled = [f"{p} {round(100 * factors[p])}%" for p in ("QB", "RB", "WR", "TE", "K") if p in factors and abs(factors[p] - 1) >= 0.02]
    if scaled:
        lines.append("- Learned so far (share of the raw projection): " + " · ".join(scaled))
    recent = [(w["week"], w.get("as_shown") or w.get("calibrated")) for w in (card.get("by_week") or [])[-6:]]
    if recent:
        lines.append("- Last weeks: " + " · ".join(f"W{wk} {m['mae']:.1f}" for wk, m in recent if m))
    st.markdown("\n".join(lines))
    learning = card.get("learning") or {}
    if learning.get("signals"):
        on = [s["label"] for s in learning["signals"] if s.get("on")]
        st.markdown(f"**What projections are learning** <span class='fo-note'>{len(on)} of {len(learning['signals'])} signals on, retested every morning</span>",
                    unsafe_allow_html=True)
        out = ["- On now: " + (" · ".join(on) if on else "no extra signal beats the corrected projection yet")]
        for m in (learning.get("last_misses") or [])[:5]:
            out.append(f"- W{m['week']} {_esc(m.get('player') or m['pos'])}: {m['projected']:.1f} projected, {m['actual']:.1f} scored ({_esc(' · '.join(m.get('why') or []))})")
        if learning.get("gaps"):
            out.append("- Costing the most with no data that fixes it yet: " + " · ".join(f"{_esc(g['label'])} ({g['misses']} misses)" for g in learning["gaps"]))
        st.markdown("\n".join(out))


def render_report_card(request_context: Any) -> None:
    """'How my calls have graded': this owner's record, recent graded calls with the diagnosis, and the playbook."""
    client = auth_client()
    ledger = Ledger(client, league_id=request_context.league_id, user_id=request_context.user_id, league_team_id=request_context.league_team_id,
                    season=int(request_context.current_season), week=_cached_nfl_week(int(request_context.current_season)))
    rec = ledger.track_record(limit=6)
    try:
        lessons = (client.table("league_ai_lessons").select("lesson, evidence_count").eq("league_id", request_context.league_id).eq("active", True)
                   .order("evidence_count", desc=True).limit(6).execute().data or [])
    except Exception:
        lessons = []
    record = rec.get("record") or {}
    label = "Assistant GM report card" + (" · " + ", ".join(f"{k.replace('_', '/')} {v}" for k, v in record.items()) if record else "")
    with st.expander(label, expanded=False):
        if not record and not rec.get("open_calls"):
            st.caption("No graded calls yet. Ask who to start, who to add, or whether to take a trade; I log the call and grade it after the games.")
        elif not record:
            st.caption(f"{rec['open_calls']} call(s) waiting on games to finish. Grades land the morning after the last game of the week.")
        for r in rec.get("recent") or []:
            mark = "✅" if r["result"] == "right" else "❌"
            st.markdown(f"{mark} **{_esc(r['when'])}** · {_esc(r['call'])} ({_esc(r['points'])})" + (f"  \n<span class='fo-note'>{_esc(r['why'])}</span>" if r.get("why") else ""),
                        unsafe_allow_html=True)
        _render_accuracy(client, request_context)
        _render_projection_accuracy(client, request_context)
        if lessons:
            st.markdown("**What I've learned in this league**")
            for l in lessons:
                st.markdown(f"- {_esc(l['lesson'])}" + (f" <span class='fo-note'>(seen {int(l.get('evidence_count') or 1)}x)</span>" if (l.get("evidence_count") or 1) > 1 else ""),
                            unsafe_allow_html=True)


def render_fo_prompts(week: int | None = None) -> str | None:
    prompts = rotating_prompts(week=week)
    with st.container(key="lai_prompts"):
        cols = st.columns(len(prompts))
        clicked = None
        for i, (col, text) in enumerate(zip(cols, prompts)):
            with col:
                if i == 0:
                    st.markdown('<span class="fo-chips-marker"></span>', unsafe_allow_html=True)
                if st.button(text, key=f"fo_prompt_{abs(hash(text))}", use_container_width=True):
                    clicked = text
    return clicked


def front_office_opening(owner_name: str | None, ready: bool = True) -> str:
    first = (owner_name or "").split(" ")[0] or "there"
    if not ready:
        return f"Hey {first}. The Assistant GM isn't configured on this deployment yet."
    return f"{_greeting()}, {first}. What are we working on?"


def _greeting(now: Any = None) -> str:
    """Time-of-day greeting in league time (Mountain)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    hour = (now or datetime.now(ZoneInfo("America/Denver"))).hour
    return "Morning" if 4 <= hour < 12 else "Afternoon" if hour < 17 else "Evening"
