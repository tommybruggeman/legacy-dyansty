"""Where a league's rosters and lineups come from, behind one switch.

The app reads every league through Sleeper-shaped paths ("league/<id>/rosters", "league/<id>/matchups/7", ...). For a
Sleeper league those go to Sleeper. For a league set up from another site, its seasons carry a source id instead of a
Sleeper id (ESPN: "espn-<league>-<season>" written in letters, see league_source.espn), and `answer` builds the same
shapes from that site. Callers don't change: api.sleeper (server, iOS app) and the website's Sleeper readers ask
`handles(path)` first.

Read only: nothing here writes to any outside site. When the league switch is on, the app's own tables take over
rosters and lineups (api/own_league.py), so the outside site stops mattering.
"""
from __future__ import annotations

import os
import threading
import time
from typing import Any, Callable, Mapping

import requests

from league_source import espn

SLEEPER_BASE = "https://api.sleeper.app/v1/"

# Views read in one call for league / users / rosters, and per week for matchups.
BASE_VIEWS = ("mTeam", "mRoster", "mSettings", "mStatus")
WEEK_VIEWS = ("mMatchupScore", "mBoxscore", "mSettings", "mTeam")
BASE_TTL = 60          # who holds whom and who starts: a minute behind ESPN at most
LIVE_WEEK_TTL = 60
DONE_WEEK_TTL = 3600

_cache: dict[tuple, tuple[float, Any]] = {}
_lock = threading.Lock()
_cookies: dict[str, tuple[float, dict[str, str]]] = {}
COOKIE_TTL = 600

# Who supplies ESPN for real calls; tests swap it. Bound before the website hook can wrap requests.get.
get: Callable[..., Any] = requests.get
_http_get: Callable[..., Any] = requests.get


def is_outside(source: Any) -> bool:
    """True for a league whose season isn't a Sleeper league (today: ESPN)."""
    return espn.is_espn(source)


def handles(path_or_url: str) -> bool:
    """Is this Sleeper path (or full Sleeper URL) about a league we answer ourselves?"""
    parts = _parts(path_or_url)
    return len(parts) > 1 and parts[0] == "league" and is_outside(parts[1])


def _parts(path_or_url: str) -> list[str]:
    path = str(path_or_url or "")
    if path.startswith(SLEEPER_BASE):
        path = path[len(SLEEPER_BASE):]
    return path.split("?")[0].strip("/").split("/")


# ---- Cookies for private leagues -------------------------------------------------------------------------------------

def remember_cookies(source: str, cookies: Mapping[str, str] | None) -> None:
    """Keep a private league's cookies in memory (the server learns them per request from a member-only read)."""
    clean = {k: str(v) for k, v in (cookies or {}).items() if v}
    _cookies[source] = (time.monotonic() + COOKIE_TTL, clean)


def known_cookies(source: str) -> dict[str, str] | None:
    hit = _cookies.get(source)
    return hit[1] if hit and hit[0] > time.monotonic() else None


def _service_cookies(source: str) -> dict[str, str]:
    """Background jobs and the website have the service key: read the league's saved cookies directly."""
    url, key = os.getenv("SUPABASE_URL", "").rstrip("/"), os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
    if not url or not key:
        return {}
    try:
        r = _http_get(f"{url}/rest/v1/league_source_credentials", timeout=15,
                         params={"source_id": f"eq.{source}", "select": "espn_s2,swid"},
                         headers={"apikey": key, "Authorization": f"Bearer {key}"})
        rows = r.json() if r.ok else []
    except Exception:
        rows = []
    row = rows[0] if rows else {}
    return {"espn_s2": row.get("espn_s2") or "", "SWID": row.get("swid") or ""}


def cookies_for(source: str) -> dict[str, str]:
    found = known_cookies(source)
    if found is None:
        found = _service_cookies(source)
        remember_cookies(source, found)
    return found


def load_cookies_as_member(client: Any, league_id: str, source: str) -> None:
    """Server side: the signed-in member's client reads their league's cookies (league_source_cookies_authenticated)
    so this instance can read a private ESPN league for them. Skipped when they're already known."""
    if not is_outside(source) or known_cookies(source) is not None:
        return
    try:
        rows = client.rpc("league_source_cookies_authenticated", {"p_league_id": league_id}).execute().data or []
    except Exception:
        rows = []
    row = (rows[0] if isinstance(rows, list) and rows else rows) or {}
    remember_cookies(source, {"espn_s2": row.get("espn_s2") or "", "SWID": row.get("swid") or ""})


# ---- Player ids -------------------------------------------------------------------------------------------------------

_crosswalk: tuple[float, Any] | None = None
CROSSWALK_TTL = 24 * 3600


def crosswalk() -> Any:
    """The DynastyProcess id crosswalk (ESPN id -> the app's player id), the same one the stat pipeline uses."""
    global _crosswalk
    if _crosswalk and _crosswalk[0] > time.monotonic():
        return _crosswalk[1]
    from pipeline.nfl_data.crosswalk import CROSSWALK_URL, Crosswalk
    r = _http_get(CROSSWALK_URL, timeout=60)
    r.raise_for_status()
    cw = Crosswalk.from_csv(r.text)
    _crosswalk = (time.monotonic() + CROSSWALK_TTL, cw)
    return cw


_mapper_override: Callable[[Mapping[str, Any]], str | None] | None = None


def player_id() -> Callable[[Mapping[str, Any]], str | None]:
    if _mapper_override is not None:
        return _mapper_override
    cw = crosswalk()
    return espn.player_mapper(cw.sleeper_for_espn, cw.sleeper_for_name)


# ---- Answers ----------------------------------------------------------------------------------------------------------

def _cached(key: tuple, ttl: float, load: Callable[[], Any]) -> Any:
    now = time.monotonic()
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
    data = load()
    with _lock:
        _cache[key] = (now + ttl, data)
    return data


def raw_league(source: str) -> dict[str, Any]:
    league_id, season = espn.parse_source_id(source)
    return _cached(("base", source), BASE_TTL, lambda: espn.fetch(
        league_id, season, BASE_VIEWS, cookies=cookies_for(source), get=get))


def raw_week(source: str, week: int) -> dict[str, Any]:
    league_id, season = espn.parse_source_id(source)
    latest = int(((raw_league(source).get("status") or {}).get("latestScoringPeriod")) or 0)
    ttl = DONE_WEEK_TTL if week < latest else LIVE_WEEK_TTL
    return _cached(("week", source, week), ttl, lambda: espn.fetch(
        league_id, season, WEEK_VIEWS, scoring_period=week, cookies=cookies_for(source), get=get))


def answer(path_or_url: str) -> Any:
    """The Sleeper-shaped answer for a league path under an outside source id."""
    parts = _parts(path_or_url)
    source, rest = parts[1], parts[2:]
    if not rest:
        return espn.league(raw_league(source), source)
    head = rest[0]
    if head == "users":
        return espn.users(raw_league(source))
    if head == "rosters":
        return espn.rosters(raw_league(source), player_id())
    if head == "matchups" and len(rest) > 1 and rest[1].isdigit():
        week = int(rest[1])
        base = raw_league(source)
        last = int((((base.get("settings") or {}).get("scheduleSettings") or {}).get("matchupPeriodCount")) or 0)
        final = int(((base.get("status") or {}).get("finalScoringPeriod")) or 17)
        if week < 1 or week > max(last, final):
            return []
        positions = espn.roster_positions(((base.get("settings") or {}).get("rosterSettings") or {}).get("lineupSlotCounts") or {})
        return espn.matchups(raw_week(source, week), week, player_id(), positions)
    # Transactions, traded picks, drafts and Sleeper's brackets: none from outside. Brackets are ours anyway
    # (api/playoffs.py); moves made on ESPN show up as roster changes.
    return {} if head in {"draft"} else []


def clear() -> None:
    _cache.clear()
    _cookies.clear()


def get_json(url: str, timeout: int = 25) -> Any:
    """Drop-in for the website's `requests.get(sleeper_url).json()`: outside leagues answered here, the rest from Sleeper."""
    if handles(url):
        return answer(url)
    r = _http_get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


# ---- The website's direct Sleeper reads -------------------------------------------------------------------------------

class _Answer:
    """Just enough of a requests.Response for code that does requests.get(sleeper_url).json()."""

    def __init__(self, url: str, data: Any = None, status: int = 200, reason: str = "OK"):
        self.url, self._data, self.status_code, self.reason = url, data, status, reason
        self.ok = 200 <= status < 300
        self.headers: dict[str, str] = {"Content-Type": "application/json"}

    def json(self, **_: Any) -> Any:
        return self._data

    @property
    def text(self) -> str:
        import json
        return json.dumps(self._data)

    def raise_for_status(self) -> None:
        if not self.ok:
            raise requests.HTTPError(f"{self.status_code} {self.reason}: {self.url}", response=self)  # type: ignore[arg-type]


def install_requests_hook() -> None:
    """Answer the website's direct `requests.get("https://api.sleeper.app/v1/league/<outside id>/...")` calls here, so
    every page that reads a league from Sleeper also reads an ESPN league without its own code path. Only URLs under an
    outside source id are touched; everything else goes to the network as before. Safe to call more than once."""
    if getattr(requests.get, "_league_source", False):
        return
    real = requests.get

    def hooked(url: Any, *args: Any, **kwargs: Any) -> Any:
        if isinstance(url, str) and handles(url):
            try:
                return _Answer(url, answer(url))
            except espn.EspnError as exc:
                return _Answer(url, {"error": str(exc)}, exc.status, str(exc))
        return real(url, *args, **kwargs)

    hooked._league_source = True  # type: ignore[attr-defined]
    requests.get = hooked  # type: ignore[assignment]
