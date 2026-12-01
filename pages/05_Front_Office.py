from __future__ import annotations

from hashlib import sha256
from typing import Any

import streamlit as st

from components.sidebar_nav import render_nav
from services.account_web import render_report
from auth import current_user, require_login
from gm_assistant.data import load_gm_context
from gm_assistant.request_context import AssistantRequestContext
from league_ai import screenshots as _screenshots
from league_ai.front_office import week_context as _week_context
from league_ai.page_glue import (
    CONVERSATION_KEY,
    front_office_data,
    front_office_opening,
    GM_AVATAR,
    league_ai_available,
    LiveAnswer,
    owner_avatar,
    list_conversations,
    load_conversation,
    render_brief,
    render_fo_prompts,
    render_front_office_header,
    render_mobile_status,
    render_report_card,
    render_tiles,
    render_moves,
    run_league_ai,
    settle_move,
    app_numbers,
    number_tiles,
    start_new_conversation,
    weekly_brief,
)


st.set_page_config(page_title="Front Office", layout="wide")

render_nav()
require_login()

loading_placeholder = st.empty()
loading_placeholder.markdown(
    """
    <style>
    .legacy-loader-wrap { height: 70vh; display: flex; flex-direction: column; justify-content: center; align-items: center; }
    .legacy-loader { width: 70px; height: 70px; border: 6px solid rgba(226,188,91,.25); border-top: 6px solid #E2BC5B; border-radius: 50%; animation: legacy-spin 1s linear infinite; box-shadow: 0 0 24px rgba(226,188,91,.18); }
    .legacy-loader-text { margin-top: 22px; font-size: 1.35rem; font-weight: 800; color: #F5EBD7; letter-spacing: .04em; text-transform: uppercase; }
    @keyframes legacy-spin { 0% { transform: rotate(0deg); } 100% { transform: rotate(360deg); } }
    </style>
    <div class="legacy-loader-wrap">
        <div class="legacy-loader"></div>
        <div class="legacy-loader-text">Opening the Front Office...</div>
    </div>
    """,
    unsafe_allow_html=True,
)

# ----------------------------
# ACTIVE TEAM + REQUEST CONTEXT
# ----------------------------
ctx = load_gm_context()
team = (ctx or {}).get("team", {})
request_context: AssistantRequestContext | None = (ctx or {}).get("assistant_context")

if (ctx or {}).get("assistant_context_error"):
    loading_placeholder.empty()
    st.error((ctx or {}).get("assistant_context_error"))
    st.stop()

owner_team_name = (request_context.owner_name if request_context else None) or team.get("owner_name") or team.get("team_name")
user = current_user() or {}
user_id = request_context.user_id if request_context else user.get("id")
league_id = request_context.league_id if request_context else team.get("league_id")
league_team_id = request_context.league_team_id if request_context else team.get("league_team_id")

if not owner_team_name or not league_id or not user_id or not request_context:
    loading_placeholder.empty()
    st.error("Unable to determine your active team. Please open My Team first or verify your league membership.")
    st.stop()

_ai_ok, _ai_status = league_ai_available()

# ----------------------------
# HEADER, TILES, BRIEF PLACEHOLDER
# ----------------------------
fo = None
try:
    fo = front_office_data(request_context=request_context, team=team)
except Exception as exc:  # the chat still works if the header data fails
    print(f"FRONT_OFFICE_HEADER_ERROR {type(exc).__name__}: {exc}", flush=True)

numbers: dict = {}
if fo:
    try:
        numbers = app_numbers(request_context, team, fo)
    except Exception as exc:  # the app numbers are extras; the page works without them
        print(f"FRONT_OFFICE_NUMBERS_ERROR {type(exc).__name__}", flush=True)
    fo = {**fo, "tiles": [*fo["tiles"], *number_tiles(numbers)]}

loading_placeholder.empty()
_h_left, _h_right = st.columns([6, 1])
with _h_left:
    render_front_office_header(owner_team_name, fo["week"] if fo else 0, _ai_status)

# ----------------------------
# CHAT STATE (opens clean; past threads via the footer / phone menu)
# ----------------------------
history_key = f"gm_messages:{user_id}:{league_id}:{league_team_id}:front_office"
pending_hash_key = f"gm_pending_prompt_hash:{user_id}:{league_id}:{league_team_id}:front_office"

if history_key not in st.session_state:
    st.session_state[history_key] = [{"role": "assistant", "content": front_office_opening(owner_team_name, _ai_ok)}]

gm_messages = st.session_state[history_key]


def _conversation_controls(suffix: str) -> None:
    """New conversation + past conversations (row above the chat on desktop, ☰ menu on phone)."""
    show_key = f"fo_show_past_{suffix}"
    if suffix == "menu":
        c_new = c_past = st.container()
    else:
        _label, c_new, c_past = st.columns([3, 1.6, 1.8], vertical_alignment="center")
        with _label:
            st.markdown('<span class="fo-label">Ask your Assistant GM</span>', unsafe_allow_html=True)
    with c_new:
        if suffix == "footer":
            st.markdown('<span class="fo-footer-marker"></span>', unsafe_allow_html=True)
        if st.button("New conversation", key=f"fo_new_conversation_{suffix}", use_container_width=suffix == "footer"):
            start_new_conversation()
            st.session_state[history_key] = [{"role": "assistant", "content": front_office_opening(owner_team_name, _ai_ok)}]
            st.session_state.pop(show_key, None)
            st.rerun()
    with c_past:
        if suffix == "menu":
            st.session_state[show_key] = True
        elif st.button("Past conversations", key=f"fo_past_conversations_{suffix}", use_container_width=True):
            st.session_state[show_key] = not st.session_state.get(show_key, False)
    if st.session_state.get(show_key):
        past = list_conversations(request_context)  # titles only; one small query
        if not past:
            st.caption("No saved conversations yet.")
            return
        labels = [f"{str(c.get('updated_at') or '')[:10]} · {c.get('title') or 'Conversation'}" for c in past]
        choice = st.selectbox("Open a past conversation", ["—", *labels], key=f"fo_past_choice_{suffix}", label_visibility="collapsed")
        if choice != "—":
            chosen = past[labels.index(choice)]
            loaded = load_conversation(request_context, str(chosen["id"]))
            if loaded:
                st.session_state[history_key] = loaded
                st.session_state.pop(show_key, None)
                st.session_state.pop(f"fo_past_choice_{suffix}", None)
                st.rerun()


# Phone: ☰ menu in the header corner (desktop hides it and uses the footer)
with _h_right:
    with st.popover("☰"):
        _conversation_controls("menu")

# Phone: one grey status line under the header
if fo:
    render_mobile_status(fo["week"], fo["tiles"])

# chat_input pins to the bottom wherever it's called; reading it up here lets the
# brief and starter topics step aside the moment a question is on its way.
# Screenshots (a trade offer, a roster, another league) can ride along with a question: up to 10.
# Paste one (Cmd+V) into the box, drag it in, or attach it.
typed = st.chat_input("Ask your assistant GM, or paste or attach screenshots...", accept_file="multiple", file_type=["png", "jpg", "jpeg", "webp"])
typed_prompt = (getattr(typed, "text", None) or "").strip() if typed is not None and not isinstance(typed, str) else typed
typed_files = list(getattr(typed, "files", None) or []) if typed is not None and not isinstance(typed, str) else []
prompt = st.session_state.pop("gm_pending_prompt", None) or typed_prompt or (_screenshots.DEFAULT_QUESTION if typed_files else None)
fresh_conversation = len(gm_messages) <= 1 and not prompt

# Tiles (desktop only; the phone CSS hides them)
if fo:
    render_tiles(fo["tiles"])
else:
    st.warning("Couldn't load the Front Office header right now; the Assistant GM still works below.")
if not _ai_ok:
    st.warning(_ai_status)

# Weekly brief + report card: only on a fresh conversation, and CSS hides them
# while the chat box is focused, so the conversation gets the room.
brief_slot = None
if fresh_conversation:
    with st.container(key="fo_week"):
        if fo:
            brief_slot = st.empty()
            with brief_slot.container():
                render_brief(fo["data_brief"])  # instant, from data; verdict lines fill in below
            render_moves(numbers.get("moves"))
        try:
            render_report_card(request_context)
        except Exception as exc:  # the report card is optional; never block the chat
            print(f"FRONT_OFFICE_REPORT_CARD_ERROR {type(exc).__name__}: {exc}", flush=True)

# Desktop: chat section label + new / past conversations (phone uses ☰)
_conversation_controls("footer")

# ----------------------------
# STARTER TOPICS
# ----------------------------
# Only on a fresh conversation (CSS also hides them while the chat box is focused)
if fresh_conversation:
    _clicked = render_fo_prompts(fo["week"] if fo else None)
    if _clicked:
        st.session_state.gm_pending_prompt = _clicked
        st.rerun()  # fast rerun (no model call) so the topics are gone before the answer streams


_me_avatar = owner_avatar(owner_team_name)


def _render_chat_markdown(text: str) -> None:
    """Render chat text; escape $ so Streamlit doesn't treat $..$ as LaTeX."""
    st.markdown(str(text).replace("$", "\\$"))


def _move_cards(msg: dict, index: int) -> None:
    """Cards for moves the GM proposed: nothing happens until the owner confirms (same checks as the league's own screens)."""
    for card in msg.get("moves") or []:
        with st.container(border=True):
            st.markdown(f"**{card.get('title')}**")
            for line in card.get("lines") or []:
                _render_chat_markdown(line)
            status, options = card.get("status"), card.get("options") or []
            if status == "pending":
                cols = st.columns(max(1, len(options)))
                pressed = None
                for col, opt in zip(cols, options):
                    if col.button(str(opt.get("label")), key=f"mv_{index}_{card['id']}_{opt.get('id')}", help=opt.get("sub") or None,
                                  type="primary" if opt.get("pick") else "secondary", use_container_width=True):
                        pressed = ("confirm", opt.get("id"))
                    if opt.get("sub"):
                        col.caption(str(opt["sub"]))
                if not pressed and st.button("Not now", key=f"mv_no_{index}_{card['id']}"):
                    pressed = ("dismiss", None)
                if pressed:
                    done = settle_move(request_context, team, str(card["id"]), pressed[0], pressed[1])
                    card.update({k: done.get(k) for k in ("status", "result", "chosen")})
                    st.rerun()
            elif status == "done":
                st.success(card.get("result") or "Done.")
            elif status == "failed":
                st.error(card.get("result") or "That didn't go through.")
            else:
                st.caption("Dismissed")


def _photos_caption(count: Any) -> None:
    if count:
        st.caption(f"📎 {_screenshots.label(int(count))}")


for _i, msg in enumerate(gm_messages):
    with st.chat_message(msg["role"], avatar=(GM_AVATAR if msg["role"] == "assistant" else _me_avatar)):
        _photos_caption(msg.get("photos"))
        _render_chat_markdown(msg["content"])
        _move_cards(msg, _i)
        if msg["role"] == "assistant" and _i > 0:
            _prev = gm_messages[_i - 1]
            render_report(f"{history_key}_{_i}", _prev.get("content") if _prev.get("role") == "user" else None, msg["content"],
                          league_id=league_id)

if prompt:
    prompt_hash = sha256(f"{history_key}:{prompt}:{[f.name for f in typed_files]}".encode("utf-8")).hexdigest()
    if st.session_state.get(pending_hash_key) == prompt_hash:
        st.stop()
    st.session_state[pending_hash_key] = prompt_hash
    try:
        if len(typed_files) > _screenshots.MAX_IMAGES:
            raise _screenshots.ScreenshotError(f"Attach up to {_screenshots.MAX_IMAGES} screenshots per question.")
        shots = [_screenshots.shrink(f.getvalue(), f.type or "image/jpeg") for f in typed_files]
    except _screenshots.ScreenshotError as exc:
        st.session_state.pop(pending_hash_key, None)
        st.error(str(exc))
        st.stop()
    gm_messages.append({"role": "user", "content": prompt, **({"photos": len(shots)} if shots else {})})
    with st.chat_message("user", avatar=_me_avatar):
        if typed_files:
            st.image([f.getvalue() for f in typed_files], width=140)
        _render_chat_markdown(prompt)
    with st.chat_message("assistant", avatar=GM_AVATAR):
        live = LiveAnswer()
        result = run_league_ai(request_context=request_context, team=team, question=prompt, history=gm_messages[:-1], on_event=live, fo=fo,
                               week_context=_week_context(fo, owner_team_name), images=shots or None)
        live.finish()
        if shots:
            gm_messages[-1]["screenshot"] = getattr(result, "screenshot", "") or ""  # follow-ups get the reading
        print(result.trace_line(), flush=True)
        response = result.text if result.ok else result.human_error
        if result.ok:
            _render_chat_markdown(response)
        else:
            st.error(response)
        st.session_state.pop(pending_hash_key, None)
    gm_messages.append({"role": "assistant", "content": response, **({"moves": result.moves} if getattr(result, "moves", None) else {})})
    if getattr(result, "moves", None):
        st.rerun()  # draw the confirm cards

# ----------------------------
# WEEKLY BRIEF (filled last so the page is usable immediately; cached per week)
# ----------------------------
if fo and brief_slot is not None:
    _brief = None
    if _ai_ok:
        try:
            _brief = weekly_brief(request_context=request_context, team=team, fo=fo)
        except Exception as exc:
            print(f"FRONT_OFFICE_BRIEF_ERROR {type(exc).__name__}: {exc}", flush=True)
    from league_ai.front_office import merge_brief as _merge
    with brief_slot.container():
        render_brief(_merge(fo["data_brief"], _brief))
