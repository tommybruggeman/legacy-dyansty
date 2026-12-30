"""NFL team news for the GM: in-game injuries, postgame stories, coach press conferences and beat-writer headlines.

One adapter over free public feeds, no keys, no AI. Each source is a plain function that returns NewsItem dicts in
the same shape, so any source can be swapped or dropped without touching the GM tool:

* ``espn_game``: ESPN's game summary for the team's latest game. The official play-by-play text says who
  "was injured during the play" and who "has returned to the game", plus the postgame recap story.
* ``espn_team``: ESPN's team news (stories, headline news, recaps), with the injury lines of the newest stories.
* ``team_site``: the club's own site (e.g. 49ers.com/rss/news): practice reports, inactives, the coach's press
  conference write-ups.
* ``google_news``: Google News headlines for "<team> injury": beat writers and local outlets (headlines only).

Read on demand when the GM asks, cached for a few minutes per URL and shared by every owner. Nothing from Sleeper.
"""
from __future__ import annotations

import html
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from typing import Any, Callable, Iterable

from league_ai.nfl_data import team_code

CACHE_SECONDS = 300
TIMEOUT = 8
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; LegacyDynasty/1.0)"}

ESPN_SITE = "https://site.api.espn.com/apis/site/v2/sports/football/nfl"
ESPN_STORY = "https://content.core.api.espn.com/v1/sports/news/{id}"
GOOGLE_NEWS = "https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"

# Team code -> (ESPN team id, nickname, club site). ESPN ids and club domains are stable year to year.
TEAMS: dict[str, tuple[str, str, str]] = {
    "ARI": ("22", "Cardinals", "azcardinals.com"), "ATL": ("1", "Falcons", "atlantafalcons.com"),
    "BAL": ("33", "Ravens", "baltimoreravens.com"), "BUF": ("2", "Bills", "buffalobills.com"),
    "CAR": ("29", "Panthers", "panthers.com"), "CHI": ("3", "Bears", "chicagobears.com"),
    "CIN": ("4", "Bengals", "bengals.com"), "CLE": ("5", "Browns", "clevelandbrowns.com"),
    "DAL": ("6", "Cowboys", "dallascowboys.com"), "DEN": ("7", "Broncos", "denverbroncos.com"),
    "DET": ("8", "Lions", "detroitlions.com"), "GB": ("9", "Packers", "packers.com"),
    "HOU": ("34", "Texans", "houstontexans.com"), "IND": ("11", "Colts", "colts.com"),
    "JAX": ("30", "Jaguars", "jaguars.com"), "KC": ("12", "Chiefs", "chiefs.com"),
    "LV": ("13", "Raiders", "raiders.com"), "LAC": ("24", "Chargers", "chargers.com"),
    "LAR": ("14", "Rams", "therams.com"), "MIA": ("15", "Dolphins", "miamidolphins.com"),
    "MIN": ("16", "Vikings", "vikings.com"), "NE": ("17", "Patriots", "patriots.com"),
    "NO": ("18", "Saints", "neworleanssaints.com"), "NYG": ("19", "Giants", "giants.com"),
    "NYJ": ("20", "Jets", "newyorkjets.com"), "PHI": ("21", "Eagles", "philadelphiaeagles.com"),
    "PIT": ("23", "Steelers", "steelers.com"), "SF": ("25", "49ers", "49ers.com"),
    "SEA": ("26", "Seahawks", "seahawks.com"), "TB": ("27", "Buccaneers", "buccaneers.com"),
    "TEN": ("10", "Titans", "tennesseetitans.com"), "WAS": ("28", "Commanders", "commanders.com"),
}
NAMES = {**{nick.lower(): code for code, (_, nick, _) in TEAMS.items()}, "niners": "SF", "bucs": "TB", "pats": "NE",
         "commies": "WAS", "jags": "JAX", "san francisco": "SF", "kansas city": "KC", "green bay": "GB", "new england": "NE",
         "new orleans": "NO", "tampa bay": "TB", "las vegas": "LV", "los angeles rams": "LAR", "los angeles chargers": "LAC"}

INJURY_WORDS = re.compile(
    r"\b(injur\w*|hurt|ankle|knee|hamstring|groin|concussion|shoulder|achilles|calf|foot|feet|toe|hip|back|ribs?|wrist|hand|"
    r"elbow|neck|quad|pec\w*|sprain\w*|strain\w*|tear|torn|fractur\w*|mri|x-rays?|carted|cart|locker room|ruled out|"
    r"questionable|doubtful|left the game|did(?: not|n't) return|returned|limp\w*|day-to-day|week-to-week|surgery|"
    r"evaluat\w*|tests?|imaging|setback|sore\w*|tendinitis|illness|inactive|retir\w*|stepp?(?:ing|s)? away|step away|"
    r"away from (?:the )?team|left the team|personal reasons)\b", re.I)
_SENTENCE = re.compile(r"(?<=[.!?\"”])\s+(?=[A-Z“\"])")
_TAG = re.compile(r"<[^>]+>")

_cache: dict[str, tuple[float, Any]] = {}
_lock = threading.Lock()


def _fetch(url: str, as_json: bool = True) -> Any:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(url)
        if hit and hit[0] > now:
            return hit[1]
    import requests

    resp = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
    resp.raise_for_status()
    data = resp.json() if as_json else resp.content.decode("utf-8", "replace")
    with _lock:
        _cache[url] = (now + CACHE_SECONDS, data)
        if len(_cache) > 400:
            for key in sorted(_cache, key=lambda k: _cache[k][0])[:100]:
                _cache.pop(key, None)
    return data


def team_for(value: Any) -> str | None:
    """'SF', 'Niners', '49ers', 'San Francisco' -> 'SF'."""
    text = str(value or "").strip()
    code = team_code(text)
    if code in TEAMS:
        return code
    low = text.lower()
    return next((c for name, c in sorted(NAMES.items(), key=lambda kv: -len(kv[0])) if name in low), None)


def _when(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            stamp = parsedate_to_datetime(text)
        except (TypeError, ValueError):
            return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def _clean(text: Any) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG.sub(" ", str(text or "")))).strip()


def injury_lines(text: Any, focus: Iterable[str] = (), limit: int = 6) -> list[str]:
    """The sentences of a story that talk about injuries (and, when given, name one of the focus words)."""
    focus = [f.lower() for f in focus if f]
    out: list[str] = []
    for s in _SENTENCE.split(_clean(text)):
        if not INJURY_WORDS.search(s) or (focus and not any(f in s.lower() for f in focus)):
            continue
        if re.search(r"[{};=]|\\n|googletag|function\(", s):  # page code or embedded JSON, not prose
            continue
        if len(s) > 320:
            s = s[:317].rstrip() + "..."
        if s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def item(source: str, kind: str, title: str, published: datetime | None, lines: list[str] | None = None, url: str | None = None) -> dict[str, Any]:
    return {k: v for k, v in {"source": source, "kind": kind, "title": title,
                              "published": published.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%MZ") if published else None,
                              "lines": lines or None, "url": url}.items() if v}


# ---- ESPN: the latest game ----------------------------------------------------
_HURT = re.compile(r"\b([A-Z]{2,3})-([A-Z][\w.'\-]*\.[\w'\-]+(?: [A-Z][\w'\-]+)?) (?:was|is) injured during the play\.?(?: (His|Her) return is ([A-Za-z ]+?)\.)?", re.I)
_BACK = re.compile(r"Injury Update: ([A-Z]{2,3})-([A-Z][\w.'\-]*\.[\w'\-]+(?: [A-Z][\w'\-]+)?) has returned to the game", re.I)
_OUT = re.compile(r"\b([A-Z]{2,3})-([A-Z][\w.'\-]*\.[\w'\-]+) (?:has been ruled out|will not return|is out for the (?:rest of the )?game)", re.I)


def latest_game(team: str, now: datetime | None = None) -> dict[str, Any] | None:
    """{id, date, state, opp} of the team's newest game that has kicked off, from ESPN's team schedule."""
    now = now or datetime.now(timezone.utc)
    sched = _fetch(f"{ESPN_SITE}/teams/{TEAMS[team][0]}/schedule")
    best = None
    for ev in (sched or {}).get("events") or []:
        when = _when(ev.get("date"))
        if not when or when > now:
            continue
        comp = (ev.get("competitions") or [{}])[0]
        state = str((((comp.get("status") or ev.get("status") or {}).get("type")) or {}).get("state") or "")
        opp = next((team_code((c.get("team") or {}).get("abbreviation")) for c in comp.get("competitors") or []
                    if team_code((c.get("team") or {}).get("abbreviation")) != team), None)
        if best is None or when > best["date"]:
            best = {"id": str(ev.get("id")), "date": when, "state": state or "post", "opp": opp}
    return best


def _short_names(summary: dict[str, Any]) -> dict[str, str]:
    """'SF-C.West' style keys -> full names, from the box score's players."""
    out: dict[str, str] = {}
    for side in ((summary.get("boxscore") or {}).get("players") or []):
        abbr = team_code((side.get("team") or {}).get("abbreviation"))
        for group in side.get("statistics") or []:
            for a in group.get("athletes") or []:
                ath = a.get("athlete") or {}
                full = str(ath.get("displayName") or "")
                parts = full.replace(" Jr.", "").replace(" Sr.", "").replace(" III", "").replace(" II", "").split()
                for short in {str(ath.get("shortName") or "").replace(" ", ""), f"{parts[0][0]}.{' '.join(parts[1:])}" if len(parts) > 1 else ""}:
                    if full and short:
                        out[f"{abbr}-{short}".lower()] = full
    return out


def game_injuries(summary: dict[str, Any]) -> list[dict[str, Any]]:
    """Who got hurt in the game, when, and whether he came back, from the play-by-play text."""
    names = _short_names(summary)
    hurt: dict[str, dict[str, Any]] = {}
    for drive in ((summary.get("drives") or {}).get("previous") or []):
        for play in drive.get("plays") or []:
            text = str(play.get("text") or "")
            q = (play.get("period") or {}).get("number")
            clock = (play.get("clock") or {}).get("displayValue")
            for m in _HURT.finditer(text):
                key = f"{team_code(m.group(1))}-{m.group(2).replace(' ', '')}".lower()
                row = hurt.setdefault(key, {"team": team_code(m.group(1)), "player": names.get(key, m.group(2)), "times": 0})
                row["times"] += 1
                row["hurt"] = f"Q{q} {clock}".strip() if q else None
                row["returned"] = False
                if m.group(4):
                    row["return_status"] = m.group(4).strip()
            for m in _BACK.finditer(text):
                key = f"{team_code(m.group(1))}-{m.group(2).replace(' ', '')}".lower()
                if key in hurt:
                    hurt[key]["returned"] = True
                    hurt[key]["back"] = f"Q{q} {clock}".strip() if q else None
            for m in _OUT.finditer(text):
                key = f"{team_code(m.group(1))}-{m.group(2)}".lower()
                if key in hurt:
                    hurt[key]["return_status"] = "ruled out"
    return list(hurt.values())


def espn_game(team: str, focus: Iterable[str] = (), now: datetime | None = None) -> dict[str, Any]:
    game = latest_game(team, now)
    if not game:
        return {}
    summary = _fetch(f"{ESPN_SITE}/summary?event={game['id']}")
    injuries = [r for r in game_injuries(summary) if r["team"] == team]
    art = summary.get("article") or {}
    recap = None
    if art.get("story") or art.get("description"):
        recap = item("ESPN", "recap", _clean(art.get("headline")), _when(art.get("published")),
                     injury_lines(art.get("story") or art.get("description"), focus) or [_clean(art.get("description"))[:300]])
    return {"game": {"vs": game["opp"], "date": game["date"].strftime("%Y-%m-%d"), "state": game["state"]},
            "in_game_injuries": injuries, "recap": recap}


# ---- ESPN: team news ------------------------------------------------------------
def espn_team(team: str, since: datetime, focus: Iterable[str] = (), stories: int = 3) -> list[dict[str, Any]]:
    data = _fetch(f"{ESPN_SITE}/news?team={TEAMS[team][0]}&limit=30")
    out, to_read = [], []
    for a in (data or {}).get("articles") or []:
        when = _when(a.get("published"))
        if not when or when < since or a.get("type") not in ("Story", "HeadlineNews", "Recap", "Media"):
            continue
        title, desc = _clean(a.get("headline")), _clean(a.get("description"))
        text = f"{title} {desc}"
        # League-wide pieces (power rankings, uniforms) ride along in the team feed: keep the ones about this team or an injury.
        if not (INJURY_WORDS.search(text) or TEAMS[team][1].lower() in text.lower() or a.get("type") in ("Recap", "HeadlineNews")):
            continue
        row = item("ESPN", a.get("type", "").lower(), title, when, [desc] if desc and desc != title else None)
        out.append(row)
        if a.get("type") in ("Story", "HeadlineNews") and len(to_read) < stories and INJURY_WORDS.search(f"{title} {desc}"):
            to_read.append((row, str(a.get("id") or "")))

    def read(pair):
        row, story_id = pair
        try:
            story = ((_fetch(ESPN_STORY.format(id=story_id)) or {}).get("headlines") or [{}])[0]
            lines = injury_lines(story.get("story"), focus)
            if lines:
                row["lines"] = lines
        except Exception:
            pass

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(read, [p for p in to_read if p[1]]))
    return out


# ---- the club's own site ------------------------------------------------------------
def _rss_items(text: str) -> list[dict[str, str]]:
    out = []
    for block in re.findall(r"<item>(.*?)</item>", text or "", re.S):
        get = lambda tag: _clean(re.sub(r"<!\[CDATA\[(.*?)\]\]>", r"\1", (re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", block, re.S) or [None, ""])[1], flags=re.S))  # noqa: E731
        out.append({"title": get("title"), "link": get("link"), "date": get("pubDate"), "description": get("description"), "source": get("source")})
    return out


def team_site(team: str, since: datetime, focus: Iterable[str] = (), pages: int = 2) -> list[dict[str, Any]]:
    domain = TEAMS[team][2]
    rows, to_read = [], []
    for r in _rss_items(_fetch(f"https://www.{domain}/rss/news", as_json=False)):
        when = _when(r["date"])
        if not when or when < since:
            continue
        text = f"{r['title']} {r['description']}"
        if not (INJURY_WORDS.search(text) or re.search(r"press conference|postgame|practice report|inactives|takeaways|observations", text, re.I)):
            continue
        row = item(domain, "club site", r["title"], when, [r["description"][:300]] if r["description"] else None, r["link"] or None)
        rows.append(row)
        if r["link"] and len(to_read) < pages:
            to_read.append(row)

    def read(row):
        try:
            page = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", _fetch(row["url"], as_json=False) or "", flags=re.S | re.I)
            paragraphs = " ".join(_clean(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", page, re.S))
            lines = injury_lines(paragraphs, focus, limit=8)
            if lines:
                row["lines"] = lines
        except Exception:
            pass

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(read, to_read))
    for row in rows:
        row.pop("url", None)
    return rows


# ---- beat writers via Google News headlines -------------------------------------------
def google_news(team: str, since: datetime, focus: Iterable[str] = (), limit: int = 10) -> list[dict[str, Any]]:
    from urllib.parse import quote_plus

    days = max(1, min(7, (datetime.now(timezone.utc) - since).days + 1))
    who = " ".join(f for f in focus if f) or TEAMS[team][1]
    q = quote_plus(f"{TEAMS[team][1]} {who if who != TEAMS[team][1] else ''} injury when:{days}d".replace("  ", " "))
    out = []
    for r in _rss_items(_fetch(GOOGLE_NEWS.format(q=q), as_json=False)):
        when = _when(r["date"])
        if not when or when < since:
            continue
        source = r["source"] or ""
        if not source or ("." in source and not any(source.lower().endswith(d) for _, _, d in TEAMS.values())):
            continue  # a bare domain name as the outlet is usually a content farm re-posting someone else's story
        title = re.sub(r"\s+-\s+[^-]+$", "", r["title"])
        if any(title.lower() == o["title"].lower() for o in out):
            continue
        out.append(item(source, "headline", title, when))
    return sorted(out, key=lambda o: o.get("published") or "", reverse=True)[:limit]


SOURCES: dict[str, Callable[..., Any]] = {"espn_team": espn_team, "team_site": team_site, "google_news": google_news}


def team_news(team: str, days: int = 3, player: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Everything the GM needs for 'any injuries from the game?': in-game injuries, the recap's injury lines,
    then stories and headlines from the last few days, newest first. Each source is optional."""
    now = now or datetime.now(timezone.utc)
    since = now - timedelta(days=max(1, min(int(days or 3), 7)))
    focus = [w for w in re.split(r"\s+", str(player or "").strip()) if len(w) > 2][-1:]  # last name
    out: dict[str, Any] = {"team": team}
    missing: list[str] = []
    jobs = {"espn_game": lambda: espn_game(team, focus, now), **{name: (lambda fn=fn: fn(team, since, focus)) for name, fn in SOURCES.items()}}
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = {name: pool.submit(fn) for name, fn in jobs.items()}
        results = {}
        for name, fut in futures.items():
            try:
                results[name] = fut.result(timeout=TIMEOUT * 2)
            except Exception:
                results[name] = None
                missing.append(name)
    game = results.get("espn_game") or {}
    if game:
        out["last_game"] = game.get("game")
        hurt = game.get("in_game_injuries") or []
        if focus:
            hurt = [h for h in hurt if focus[0].lower() in str(h.get("player")).lower()] or hurt
        out["in_game_injuries"] = hurt or "none flagged in the play-by-play"
    stories = ([game["recap"]] if game.get("recap") else []) + (results.get("espn_team") or []) + (results.get("team_site") or [])
    seen: set[str] = set()
    stories = [s for s in stories if not (s.get("title", "").lower() in seen or seen.add(s.get("title", "").lower()))]
    if focus:
        named = [s for s in stories if focus[0].lower() in " ".join([s.get("title", ""), *(s.get("lines") or [])]).lower()]
        stories = named + [s for s in stories if s not in named]
    out["stories"] = sorted(stories, key=lambda s: s.get("published") or "", reverse=True)[:12]
    out["headlines"] = results.get("google_news") or []
    if missing:
        out["unavailable"] = missing
    return out
