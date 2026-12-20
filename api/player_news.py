"""Players reported stepping away from football, from free news headlines (no Sleeper, no keys, no AI).

Official feeds (ESPN rosters and injury report, api.player_status) only change once a team files a roster move, so a
player who announces on social media that he's done (Bucky Irving, 2026-12-16) looked Healthy everywhere for days.
This reads Google News headlines for retirement / stepping-away stories every 15 minutes on the watcher VM
(scripts/status_watch.py) and matches them to NFL players by full name.

A player is flagged Away once headlines from at least MIN_SOURCES different outlets within WINDOW say he's retiring
or stepping away. The flag clears when a newer headline says he's back (returns, rejoins, un-retires, not retiring),
when his official status turns Retired (that's the real thing), or STALE after the last such headline.

Tables (sql/player-news.sql):
  nfl_player_news   each matching headline (one row per url): sleeper_id, kind 'away'|'back', title, source, url, published_at
  nfl_player_flags  one row per flagged player: flag 'Away', since, last_seen, the lead headline, cleared_at

api.player_status reads active flags each check and shows the player as Away on every page, the website and the GM
(nfl_players.injury_status). Prints counts only (public repo).
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import quote_plus

GOOGLE_NEWS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
QUERIES = (
    'NFL retirement when:3d',
    'NFL "stepping away" when:3d',
    'NFL retires when:3d',
    'NFL "step away" football when:3d',
)
POSITIONS = {"QB", "RB", "WR", "TE", "K"}
MIN_SOURCES = 3  # Tommy 2026-12-20: stepping away mid-season is rare; a false Away is worse than a late one
WINDOW = timedelta(days=3)
STALE = timedelta(days=21)
FLAG = "Away"

# Only the plain words for it: retiring, or stepping away from football / the game / the NFL.
AWAY = re.compile(r"\b(retir(?:e|es|ed|ing|ement)|stepp?(?:ing|s)? away from (?:football|the game|the nfl|the sport)|"
                  r"step away from (?:football|the game|the nfl|the sport))\b", re.I)
# Talk about it rather than news of it: opinion, rumor, someone else's message, a plan for after the season.
SPECULATION = re.compile(
    r"\b(should|could|would|might|may|urge[sd]?|calls? for|rumou?rs?|specul\w*|buzz|hint\w*|suggest\w*|consider\w*|"
    r"thinking|ponder\w*|question\w*|what if|someday|eventually|future|after (?:the |this )?season|resurfac\w*|message|"
    r"reacts?|tribute|former|legend|mock\w*|joke\w*|trolls?)\b", re.I)
BACK = re.compile(
    r"\b(un-?retir\w*|out of retirement|(?:not|isn'?t|won'?t|no plans to|denies|deny|reverses?|rules? out)(?:\W+\w+){0,3}?\W+retir\w*|"
    r"returns? to (?:the )?(?:team|practice|facility|building|football)|rejoin\w*|back (?:at|to) (?:practice|the team|work)|"
    r"(?:is|he's) not (?:stepping away|done)|change[sd]? (?:his|of) mind)\b", re.I)
# Retirement stories that are about something else: a number or jersey being retired, a coach, someone's dad.
NOISE = re.compile(r"\b(retir\w*(?:\W+\S+){0,4}?\W+(?:number|jersey|no\.)|jersey retire\w*|number retire\w*|ring of honor|hall of fame)\b", re.I)


def _text(v: Any) -> str:
    return str(v or "").strip()


def _norm(text: str) -> str:
    text = re.sub(r"[’']s\b", "", text.lower())  # possessive: "Bucky Irving's" is still Bucky Irving
    text = re.sub(r"[’']", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = re.sub(r"\s+(jr|sr|ii|iii|iv|v)(?= |$)", "", text).strip()
    return f" {text} "


def kind_of(title: str) -> str | None:
    """'back' for a he's-not-leaving story, 'away' for a retiring / stepping-away story, None otherwise."""
    if NOISE.search(title):
        return None
    if BACK.search(title):
        return "back"
    return "away" if AWAY.search(title) and not SPECULATION.search(title) else None


def name_index(players: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """' first last ' -> sleeper_id for active fantasy-position players whose full name is unique."""
    seen: dict[str, list[str]] = {}
    for p in players:
        name = _norm(_text(p.get("full_name")))
        if _text(p.get("position")) in POSITIONS and len(name.split()) >= 2 and p.get("sleeper_id"):
            seen.setdefault(name, []).append(str(p["sleeper_id"]))
    return {n: ids[0] for n, ids in seen.items() if len(ids) == 1}


GAP_WORDS = 8  # the story word has to follow his name within this many words


def subject(title: str, name: str) -> bool:
    """True when the player is who the story is about: his name comes first and the retiring / stepping-away / back
    words follow it closely. "Sean Payton announces retirement plans ... from Bo Nix" is about Payton, not Nix."""
    t = _norm(title)
    at = t.find(name)
    if at < 0:
        return False
    after = t[at + len(name):]
    hit = AWAY.search(after) or BACK.search(after)
    return bool(hit) and len(after[:hit.start()].split()) <= GAP_WORDS


def match(headlines: Iterable[Mapping[str, Any]], names: Mapping[str, str]) -> list[dict[str, Any]]:
    """Headlines -> one row per headline that says a player is leaving or back. The headline must name exactly one
    player (a story with two, like "Bucky Irving's message about Bo Nix resurfaces amid retirement buzz", is skipped:
    we can't tell who it's about), and he must be its subject (subject())."""
    out = []
    for h in headlines:
        title = _text(h.get("title"))
        kind = kind_of(title)
        if not kind:
            continue
        t = _norm(title)
        hits = [(name, sid) for name, sid in names.items() if name in t]
        if len(hits) != 1 or not subject(title, hits[0][0]):
            continue
        out.append({"sleeper_id": hits[0][1], "kind": kind, "title": title, "source": _text(h.get("source")),
                    "url": _text(h.get("url")), "published_at": h["published_at"]})
    return out


def _when(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    try:
        from email.utils import parsedate_to_datetime
        t = parsedate_to_datetime(_text(v))
    except (TypeError, ValueError, IndexError):
        try:
            t = datetime.fromisoformat(_text(v).replace("Z", "+00:00"))
        except ValueError:
            return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def flags(news: Iterable[Mapping[str, Any]], now: datetime) -> dict[str, dict[str, Any]]:
    """sleeper_id -> the flag he should carry now, from all his saved headlines ({} entry absent = no flag).
    Away: MIN_SOURCES outlets within WINDOW of each other, the newest within STALE of now, and no newer 'back' story."""
    by: dict[str, list[dict[str, Any]]] = {}
    for n in news:
        t = _when(n.get("published_at"))
        if t:
            by.setdefault(str(n["sleeper_id"]), []).append({**n, "at": t})
    out = {}
    for sid, rows in by.items():
        away = sorted((r for r in rows if r["kind"] == "away"), key=lambda r: r["at"])
        if not away:
            continue
        last = away[-1]
        back = [r for r in rows if r["kind"] == "back" and r["at"] >= last["at"]]
        if back or now - last["at"] > STALE:
            continue
        recent = [r for r in away if last["at"] - r["at"] <= WINDOW]
        if len({_text(r.get("source")).lower() for r in recent if _text(r.get("source"))}) < MIN_SOURCES:
            continue
        lead = recent[0]
        out[sid] = {"sleeper_id": sid, "flag": FLAG, "since": lead["at"].isoformat(), "last_seen": last["at"].isoformat(),
                    "title": last["title"], "source": last["source"], "url": last.get("url") or None}
    return out


# ---- reading headlines --------------------------------------------------------------------------------

def _rss(text: str) -> list[dict[str, Any]]:
    from league_ai.news_feeds import _rss_items
    out = []
    for r in _rss_items(text):
        when = _when(r.get("date"))
        source = _text(r.get("source"))
        title = re.sub(r"\s+-\s+[^-]+$", "", _text(r.get("title")))
        if when and title and source:
            out.append({"title": title, "source": source, "url": _text(r.get("link")), "published_at": when})
    return out


def headlines(get_text: Callable[[str], str]) -> list[dict[str, Any]]:
    out, seen = [], set()
    for q in QUERIES:
        try:
            items = _rss(get_text(GOOGLE_NEWS.format(q=quote_plus(q))) or "")
        except Exception:
            continue
        for h in items:
            key = (h["title"].lower(), h["source"].lower())
            if key not in seen:
                seen.add(key)
                out.append(h)
    return out


# ---- the database side ------------------------------------------------------------------------------

def active(client: Any) -> dict[str, dict[str, Any]]:
    """sleeper_id -> active flag row (empty when the table is missing)."""
    try:
        rows = client.table("nfl_player_flags").select("sleeper_id,flag,since,title,source,url").is_("cleared_at", "null").execute().data or []
    except Exception:
        return {}
    return {str(r["sleeper_id"]): r for r in rows}


def for_player(client: Any, sleeper_id: str) -> dict[str, Any] | None:
    """The player page's 'reported stepping away' card: his active flag with the newest headlines."""
    try:
        flag = (client.table("nfl_player_flags").select("flag,since,title,source,url").eq("sleeper_id", sleeper_id)
                .is_("cleared_at", "null").limit(1).execute().data or [None])[0]
        if not flag:
            return None
        news = (client.table("nfl_player_news").select("title,source,url,published_at").eq("sleeper_id", sleeper_id)
                .eq("kind", "away").order("published_at", desc=True).limit(3).execute().data or [])
    except Exception:
        return None
    return {"status": flag["flag"], "official": False, "since": flag.get("since"),
            "headlines": [{"title": n["title"], "source": n["source"], "url": n.get("url"), "at": n["published_at"]} for n in news]}


def _players(client: Any) -> list[dict[str, Any]]:
    out, start = [], 0
    while True:
        rows = (client.table("nfl_players").select("sleeper_id,full_name,position,team").not_.is_("team", "null")
                .in_("position", sorted(POSITIONS)).order("sleeper_id").range(start, start + 999).execute().data or [])
        out += rows
        if len(rows) < 1000:
            return out
        start += 1000


def refresh(client: Any, get_text: Callable[[str], str], now: datetime | None = None) -> list[dict[str, Any]]:
    """Read the headlines, save the matches, set / clear flags. Returns the status changes to alert on
    (from his official status to Away, source 'news'); clearing a flag isn't alerted (the official feed takes over)."""
    now = now or datetime.now(timezone.utc)
    try:
        held = {str(r["sleeper_id"]): r for r in client.table("nfl_player_flags").select("sleeper_id,flag,cleared_at").execute().data or []}
    except Exception:
        print("player news: table missing (sql/player-news.sql); skipping", flush=True)
        return []
    names = name_index(_players(client))
    found = match(headlines(get_text), names)
    rows = [{**r, "published_at": r["published_at"].isoformat()} for r in found if r["url"]]
    if rows:
        client.table("nfl_player_news").upsert(rows, on_conflict="sleeper_id,url").execute()
    touched = {r["sleeper_id"] for r in rows} | {sid for sid, r in held.items() if not r.get("cleared_at")}
    news = []
    if touched:
        ids = sorted(touched)
        for i in range(0, len(ids), 200):
            news += (client.table("nfl_player_news").select("sleeper_id,kind,title,source,url,published_at")
                     .in_("sleeper_id", ids[i:i + 200]).gte("published_at", (now - STALE - WINDOW).isoformat()).execute().data or [])
    # judge saved headlines by today's matching rules too, so a story an older rule took wrongly stops counting
    news = [n for n in news if any(r["sleeper_id"] == str(n["sleeper_id"]) for r in
                                   match([{**n, "published_at": n["published_at"]}], names))]
    want = flags(news, now)
    official = _official(client, sorted(touched))
    want = {sid: f for sid, f in want.items() if official.get(sid) != "Retired"}
    changes, stamp = [], now.isoformat()
    for sid, f in want.items():
        was = held.get(sid)
        new = not was or was.get("cleared_at")
        client.table("nfl_player_flags").upsert({**f, "cleared_at": None, **({} if not new else {"flagged_at": stamp})},
                                                on_conflict="sleeper_id").execute()
        if new:
            changes.append({"sleeper_id": sid, "from_status": official.get(sid) or "Healthy", "to_status": FLAG,
                            "body_part": None, "source": "news", "changed_at": stamp})
    gone = [sid for sid, r in held.items() if not r.get("cleared_at") and sid not in want]
    for sid in gone:
        client.table("nfl_player_flags").update({"cleared_at": stamp}).eq("sleeper_id", sid).execute()
    if changes:
        changes = client.table("nfl_status_changes").insert(changes).execute().data or changes
    print(f"player news: {len(rows)} matching headlines, {len(want)} flagged, {len(changes)} new, {len(gone)} cleared", flush=True)
    return changes


def _official(client: Any, ids: list[str]) -> dict[str, str]:
    out = {}
    for i in range(0, len(ids), 200):
        try:
            for r in client.table("nfl_player_status").select("sleeper_id,status").in_("sleeper_id", ids[i:i + 200]).execute().data or []:
                out[str(r["sleeper_id"])] = _text(r.get("status")) or "Healthy"
        except Exception:
            break
    return out
