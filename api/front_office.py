"""Front Office for the app: the Assistant GM chat, past chats, this week's brief and the report card.

It runs the same Assistant GM as the website (league_ai.runtime), with the
Anthropic key held only by this server. Slow, shared reads are cached per
server instance; anything about one owner is keyed by their user id.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import date, datetime
from typing import Any, Callable, Iterator
from zoneinfo import ZoneInfo

from api import gm_moves
from league_ai import runtime
from league_ai.config import load_config
from league_ai import live_week, matchup_odds, odds_trial, playoff_odds
from league_ai.front_office import lineup_moves, load_brief, merge_brief, rotating_prompts, week_context
from league_ai.learning import Ledger
from league_ai.sleeper_roster import fill_from_sleeper
from league_ai.service import load_league_rules
from services.team_roster_state import load_team_state

# Questions per owner per day. A normal answer costs about 10 cents, so this
# caps a runaway day near $3 per owner. Counted per server instance.
DAILY_QUESTIONS = 30
LEAGUE_TZ = ZoneInfo("America/Denver")

_cache: dict[Any, tuple[float, Any]] = {}
_asked: dict[tuple[str, str], int] = {}


def _cached(key: Any, seconds: int, load: Callable[[], Any]) -> Any:
    now = time.monotonic()
    hit = _cache.get(key)
    if hit and hit[0] > now:
        return hit[1]
    value = load()
    _cache[key] = (now + seconds, value)
    return value


def clear() -> None:
    _cache.clear()
    _asked.clear()


def ai_ready() -> bool:
    return load_config().ready


def owner_from(ctx: dict[str, Any], user: Any) -> runtime.Owner:
    owner_name = ctx.get("owner_name") or ctx.get("team_name") or "Owner"
    return runtime.Owner(user_id=str(user.id), league_id=str(ctx["league_id"]), league_team_id=str(ctx["team_id"]), season=int(ctx["season"]),
                         owner_name=owner_name, team_name=ctx.get("team_name") or owner_name, role=ctx.get("role") or "owner")


def asked_today(client: Any, user_id: str, today: date) -> int:
    """Answers this owner already got today, from the usage log, so the limit survives server restarts
    and holds across server copies. 0 if the log can't be read (the in-memory count still applies)."""
    start = datetime.combine(today, datetime.min.time(), LEAGUE_TZ).isoformat()
    try:
        result = (client.table("league_ai_usage").select("id", count="exact", head=True)
                  .eq("user_id", user_id).eq("feature", "chat").gte("created_at", start).execute())
        return int(result.count or 0)
    except Exception:
        return 0


def take_question(user_id: str, today: date | None = None, client: Any = None) -> bool:
    """Count one question against today's limit; False once it's used up."""
    day = today or datetime.now(LEAGUE_TZ).date()
    key = (user_id, day.isoformat())
    used = _asked.get(key, 0)
    if client is not None:
        used = max(used, asked_today(client, user_id, day))
    if used >= DAILY_QUESTIONS:
        return False
    _asked[key] = used + 1
    return True


def with_outlook(client: Any, league_id: str, season: int, state: dict[str, Any]) -> dict[str, Any]:
    """The team state plus each contract's future under this league's rules. Never fails the read."""
    try:
        from api.teams import rookie_deals
        from league_ai.contract_outlook import annotate

        rules = load_league_rules(client, league_id) or {}
        return annotate(state, rookie_deals(client, league_id), int(season), int(rules.get("rookie_option_years") or 1))
    except Exception as exc:
        print(f"APP_CONTRACT_OUTLOOK_ERROR {type(exc).__name__}", flush=True)
        return state


class Session:
    """One owner's view of the league for a request, with the slow reads cached."""

    def __init__(self, client: Any, owner: runtime.Owner, sleeper_league_id: str | None):
        self.client = client
        self.owner = owner
        self.league = {**runtime.league_row(client, owner.league_id), "sleeper_league_id": sleeper_league_id}
        self.sleeper_id = sleeper_league_id
        o = owner
        # League-wide reads are the same for every owner; RLS lets every member read them.
        # Sleeper-rostered players without a contract this season are added (at $0, flagged) so the GM sees whole rosters
        # signed_thru / rookie option / next_season on every contract (league_ai.contract_outlook), so the GM reads future
        # rosters from the league's own rules instead of guessing from "years left"
        self.state = lambda: _cached(("state", o.league_id, o.season), 300,
                                     lambda: with_outlook(client, o.league_id, o.season,
                                                          fill_from_sleeper(client, load_team_state(client, o.league_id, o.season), sleeper_league_id, o.league_id)))
        self.rules = lambda: _cached(("rules", o.league_id), 300, lambda: load_league_rules(client, o.league_id))
        self.positions = lambda: _cached(("positions", o.league_id), 1800, lambda: runtime.roster_positions(client, o.league_id, sleeper_league_id))
        # our game week flips within ~20 s of a week's last whistle (api.game_week), so this stays short
        self.week = lambda: _cached(("week", o.season), 30, lambda: runtime.current_week(client, o.season))
        self.playoff_start = lambda: _cached(("playoffs", o.league_id), 3600, lambda: runtime.playoff_start(sleeper_league_id, client, o.league_id))

    def pack(self) -> str:
        o = self.owner
        return _cached(("pack", o.user_id, o.season), 300,
                       lambda: runtime.build_owner_pack(self.client, o, state=self.state(), rules=self.rules(), league=self.league))

    def forget_pack(self) -> None:
        _cache.pop(("pack", self.owner.user_id, self.owner.season), None)

    def loaders(self) -> runtime.Loaders:
        o, client, sid = self.owner, self.client, self.sleeper_id
        byes = lambda: _cached(("byes", o.season), 12 * 3600, lambda: runtime.bye_weeks(client, o.season))  # noqa: E731
        return runtime.Loaders(
            state=self.state,
            rules=self.rules,
            positions=self.positions,
            standings=lambda: _cached(("standings", o.league_id, o.season), 60, lambda: runtime.standings(client, o.league_id, o.season, sid)),
            week=self.week,
            byes=byes,
            power=lambda actual_ppg, week: _cached(("power", o.league_id, o.season, week), 6 * 3600, lambda: runtime.power_rows(
                client, o.league_id, o.season, state=self.state(), positions=self.positions(), actual_ppg=dict(actual_ppg), week=week, byes=byes())),
            opponent=lambda week, roster_to_owner, my_roster_id: _cached(("opponent", sid, week, my_roster_id), 1800,
                                                                         lambda: runtime.current_opponent(sid, week, dict(roster_to_owner), my_roster_id,
                                                                                                          live_week.matchup_json(client, sid))),
            playoff_start=self.playoff_start,
        )

    def front_office(self) -> dict[str, Any]:
        o = self.owner
        return _cached(("fo", o.user_id, o.season, self.week()), 600, lambda: runtime.front_office_data(self.client, o, self.league, self.loaders()))

    def results(self) -> list[dict[str, Any]]:
        """Every finished week, scored by us (league_ai.live_week); the nightly league_matchups copy as a fallback."""
        o = self.owner
        ours = live_week.results(self.client, o.league_id, self.sleeper_id, o.season, self.playoff_start())
        return ours["rows"] if ours and ours["rows"] else playoff_odds.load_rows(self.client, o.league_id, o.season)

    def scoreboard(self, week: int | None = None) -> dict[str, Any] | None:
        """A week's league scoreboard (live while it's being played), shared league-wide for 30 s."""
        o = self.owner
        return live_week.scoreboard(self.client, o.league_id, self.sleeper_id, o.season, int(week or self.week()))

    def odds_model(self, fo: dict[str, Any] | None = None) -> playoff_odds.OddsModel | None:
        """Results so far, the rest of the schedule and each team's expected points, shared by the page and the GM."""
        o, sid = self.owner, self.sleeper_id
        fo = fo or self.front_office()
        week, start = int(fo.get("week") or 0), int(fo.get("playoff_start_week") or 15)
        if not sid or not week or not fo.get("rankings"):
            return None
        means = {str(r["owner"]): float(r.get("now_score") or 0) for r in fo["rankings"]}
        owners = dict(fo.get("roster_to_owner") or {})

        try:  # this week's live scores, once its games have started (empty before kickoff)
            live = live_week.odds_live(self.scoreboard(week)) if week < start else {}
        except Exception as exc:
            print(f"APP_LIVE_ODDS_ERROR {type(exc).__name__}", flush=True)
            live = {}

        def build() -> playoff_odds.OddsModel:
            schedule = lambda weeks: _cached(("schedule", sid, weeks.start, weeks.stop), 12 * 3600,  # noqa: E731
                                             lambda: playoff_odds.sleeper_schedule(sid, weeks, owners))
            return playoff_odds.OddsModel(self.results(), means, week, start, schedule, live=live)
        # while games are on, the odds follow the live scores (re-simulated at most once a minute)
        return _cached(("odds_model", o.league_id, o.season, week, bool(live)), 60 if live else 1800, build)

    def odds_summary(self, fo: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """Playoff odds for every team; also saves this week's odds (playoff and matchup) so they can be graded later."""
        o = self.owner
        fo = fo or self.front_office()
        try:
            model = self.odds_model(fo)
            if not model:
                return None

            def build() -> dict[str, Any]:
                out = model.summary()
                week = self.week_view(fo)
                # graded later: the pregame view (the first save of the week wins), never one leaning on live scores
                matchup_odds.save_history(self.client, matchup_odds.history_rows(o.league_id, o.season, int(fo.get("week") or 0),
                                                                                  week.get("wins") or {}, model.base_odds()))
                return out
            return _cached(("odds", o.league_id, o.season, fo.get("week"), bool(model.live)), 60 if model.live else 1800, build)
        except Exception as exc:
            print(f"APP_PLAYOFF_ODDS_ERROR {type(exc).__name__}: {exc}", flush=True)
            return None

    def week_view(self, fo: dict[str, Any]) -> dict[str, Any]:
        """This week's win odds for every game, with the spread tuned on the league's graded history."""
        o, sid, week = self.owner, self.sleeper_id, int(fo.get("week") or 0)
        model = self.odds_model(fo)
        if not model or not sid or week >= model.playoff_start:
            return {}

        def build() -> dict[str, Any]:
            games = playoff_odds.sleeper_schedule(sid, range(week, week + 1), dict(fo.get("roster_to_owner") or {}))[0]
            results = [{**r, "season": o.season} for r in model.rows]
            scale = matchup_odds.fit_scale(matchup_odds.graded_games(matchup_odds.load_history(self.client, o.league_id, o.season), results))
            return {"wins": matchup_odds.week_odds(fo.get("rankings") or [], [(model.name(a), model.name(b)) for a, b in games], scale), "scale": scale}
        return _cached(("week_view", o.league_id, o.season, week), 1800, build)

    def my_week(self, fo: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        """(my ranking row, my win odds row) for this week."""
        o = self.owner
        mine = next((r for r in fo.get("rankings") or [] if str(r.get("team_id")) == o.league_team_id), None)
        try:
            wins = self.week_view(fo).get("wins") or {}
        except Exception as exc:
            print(f"APP_WEEK_ODDS_ERROR {type(exc).__name__}: {exc}", flush=True)
            wins = {}
        return mine, next((v for k, v in wins.items() if k.casefold() == o.owner_name.casefold()), None)

    def moves(self, fo: dict[str, Any]) -> list[dict[str, str]]:
        """This week's lineup changes: the app's best lineup (with risk-aware swaps for this matchup) against the starters set in Sleeper now."""
        o, sid, week, rid = self.owner, self.sleeper_id, fo.get("week"), fo.get("my_roster_id")
        mine, win = self.my_week(fo)
        if not sid or not week or rid is None or not mine or "week_lineup" not in mine:
            return []
        best = [dict(p) for p in mine["week_lineup"]]
        if win:
            swaps, _, _ = matchup_odds.risk_swaps(best, mine.get("week_bench_detail") or [], win["opp_mu"], win["opp_var"],
                                                  scale=(self.week_view(fo) or {}).get("scale", 1.0))
            for sw in swaps:
                best = [{**sw["in"], "slot": sw["slot"], "note": sw["why"]} if p["id"] == sw["out"]["id"] else p for p in best]
        from api import sleeper
        try:
            rows = sleeper.get(f"league/{sid}/matchups/{week}", ttl=300) or []
        except Exception:
            return []
        current = next((r.get("starters") for r in rows if r.get("roster_id") == rid), None)
        from services.team_roster_state import state_roster
        names = {str(r.get("sleeper_player_id") or r.get("player_id") or ""): str(r.get("player_name") or "") for r in state_roster(self.state())}
        return lineup_moves(best, current, on_bye=mine.get("on_bye_ids") or [], names=names)


def report_card(client: Any, owner: runtime.Owner, week: int) -> dict[str, Any]:
    ledger = Ledger(client, league_id=owner.league_id, user_id=owner.user_id, league_team_id=owner.league_team_id, season=owner.season, week=week)
    rec = ledger.track_record(limit=6)
    try:
        lessons = (client.table("league_ai_lessons").select("lesson, evidence_count").eq("league_id", owner.league_id).eq("active", True)
                   .order("evidence_count", desc=True).limit(6).execute().data or [])
    except Exception:
        lessons = []
    return {
        "record": rec.get("record") or {},
        "open_calls": int(rec.get("open_calls") or 0),
        "recent": [{"when": r["when"], "call": r["call"], "right": r["result"] == "right", "points": r["points"], "why": r.get("why")} for r in rec.get("recent") or []],
        "lessons": [{"lesson": l["lesson"], "seen": int(l.get("evidence_count") or 1)} for l in lessons],
        "accuracy": _accuracy(client, owner),
        "projections": _projection_card(client, owner),
    }


def _projection_card(client: Any, owner: runtime.Owner) -> dict[str, Any] | None:
    """How close the weekly projections have come to real scores, and the position factors learned from it
    (league_ai.projection_calibration); None until the daily job saves the first card."""
    from league_ai import projection_calibration

    try:
        return projection_calibration.card(client, owner.league_id)
    except Exception:
        return None


def _accuracy(client: Any, owner: runtime.Owner) -> dict[str, Any] | None:
    """The weekly start/sit scorecard over every lineup in the league (league_ai.scorecard); None until the first one is saved."""
    from league_ai import scorecard

    try:
        return scorecard.load(client, owner.league_id, owner.user_id)
    except Exception:
        return None


def greeting(owner_name: str, now: datetime | None = None) -> str:
    hour = (now or datetime.now(LEAGUE_TZ)).hour
    part = "Morning" if 4 <= hour < 12 else "Afternoon" if hour < 17 else "Evening"
    return f"{part}, {(owner_name or '').split(' ')[0] or 'there'}."


def _gm_odds(session: Session, fo: dict[str, Any]) -> playoff_odds.OddsModel | None:
    model = session.odds_model(fo)
    if model is not None:
        try:
            model.week_wins = session.week_view(fo).get("wins") or {}
        except Exception:
            pass
    return model


def matchup_tool(session: Session, fo: dict[str, Any]) -> Any:
    from league_ai.tools import ToolSpec

    def run() -> dict[str, Any]:
        mine, win = session.my_week(fo)
        if not mine or not win:
            return {"error": "no matchup odds this week (bye, playoffs not set, or lineups not loaded)"}
        swaps, before, after = matchup_odds.risk_swaps(mine["week_lineup"], mine.get("week_bench_detail") or [], win["opp_mu"], win["opp_var"],
                                                       scale=session.week_view(fo).get("scale", 1.0))
        return {"opponent": win["opp"], "win_chance": f"{round(100 * before)}%", "your_expected_points": win["mu"], "their_expected_points": win["opp_mu"],
                "risk_swaps": [{"start": sw["in"]["name"], "over": sw["out"]["name"], "slot": sw["slot"], "why": sw["why"],
                                "win_chance_gain": f"+{round(100 * sw['gain'])}"} for sw in swaps],
                "win_chance_with_swaps": f"{round(100 * after)}%",
                "how_to_use": "Win chance compares both best lineups (expected points and how much each starter swings week to week). A risk swap is a close "
                              "call where the steadier player (as the favourite) or the boom-or-bust one (as the underdog) wins more often, even with a "
                              "slightly lower average. Mention it only for close calls; never bench a clearly better player for variance."}
    return ToolSpec("get_matchup_odds", "This owner's chance to win this week's matchup and any risk-aware start/sit swaps (steadier players as the favourite, "
                    "boom-or-bust as the underdog). Use for start/sit and 'will I win this week' questions.", {"type": "object", "properties": {}}, run)


def set_lineups(session: Session, fo: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    """Every team's lineup as set this week (raw parts, cached 2 minutes): what get_lineups formats."""
    from api import lineups as lineup_rules
    from api import sleeper
    from api.teams import player_info
    from league_ai.nfl_data import season_games
    from services.team_roster_state import state_roster

    o, client, sid = session.owner, session.client, session.sleeper_id
    week = int(fo.get("week") or 0)

    def build() -> dict[str, Any]:
        slots = lineup_rules.starter_slots(session.positions())
        teams = client.table("league_teams").select("id,owner_name,sleeper_roster_id").eq("league_id", o.league_id).execute().data or []
        roster: dict[str, list[str]] = {}
        names: dict[str, str] = {}
        designation: dict[str, str] = {}
        for r in state_roster(state):
            pid = str(r.get("sleeper_id") or r.get("sleeper_player_id") or "")
            if not pid:
                continue
            roster.setdefault(str(r.get("league_team_id")), []).append(pid)
            names[pid] = str(r.get("player") or r.get("player_name") or "")
            if r.get("roster_designation") in ("taxi", "ir"):
                designation[pid] = str(r["roster_designation"])
        # Starters: the app's saved lineups once the league runs its own weeks; Sleeper's matchup rows before that.
        switch = (client.table("league_app_transactions").select("enabled,own_from_week").eq("league_id", o.league_id)
                  .limit(1).execute().data or [{}])[0]
        own = bool(switch.get("enabled")) and week >= int(switch.get("own_from_week") or fo.get("playoff_start_week") or 15)
        try:
            rows = (sleeper.get(f"league/{sid}/matchups/{week}", ttl=120) or []) if sid and week else []
        except Exception:
            rows = []
        by_rid = {int(r["roster_id"]): r for r in rows if r.get("roster_id") is not None}
        saved = []
        if own:
            saved = (client.table("league_lineups").select("league_team_id,week,slots").eq("league_id", o.league_id)
                     .eq("season", o.season).lte("week", week).execute().data or [])
        out_teams = []
        for t in teams:
            tid, rid = str(t["id"]), t.get("sleeper_roster_id")
            row = by_rid.get(int(rid)) if rid is not None else None
            sleeper_starters = [str(p) for p in (row or {}).get("starters") or []]
            if own:
                mine = sorted((r for r in saved if str(r.get("league_team_id")) == tid), key=lambda r: -int(r.get("week") or 0))
                eligible = {p for p in roster.get(tid, []) if p not in designation}
                ids = lineup_rules.effective(slots, mine, sleeper_starters, eligible)
            else:
                ids = [p if p and p != "0" else None for p in sleeper_starters[:len(slots)]]
                ids += [None] * (len(slots) - len(ids))
            opp = next((x for x in rows if row and x.get("matchup_id") is not None and x.get("matchup_id") == row.get("matchup_id")
                        and x.get("roster_id") != row.get("roster_id")), None)
            opp_owner = next((str(u["owner_name"]) for u in teams if opp and u.get("sleeper_roster_id") is not None
                              and int(u["sleeper_roster_id"]) == int(opp["roster_id"])), None)
            out_teams.append({"team_id": tid, "owner": str(t.get("owner_name") or ""), "opponent": opp_owner, "starters": ids,
                              "roster": roster.get(tid, [])})
        ids_all = sorted({p for t in out_teams for p in t["roster"] + [x for x in t["starters"] if x]})
        info = player_info(client, ids_all)
        names.update({p: str(i.get("full_name") or "") for p, i in info.items() if p not in names or not names[p]})
        try:
            from api.projections import week_projections
            proj = week_projections(client, str(sid), int(o.season), week, ids_all, {p: str(i.get("position") or "") for p, i in info.items()},
                                    {p: str(i.get("team") or "") for p, i in info.items()}, active=True) if sid and week else {}
        except Exception as exc:
            print(f"GM_LINEUPS_PROJ_ERROR {type(exc).__name__}", flush=True)
            proj = {}
        games = [g for g in season_games(client, int(o.season)) if int(g.get("week") or 0) == week]
        starts, now = lineup_rules.kickoffs(games), datetime.now(ZoneInfo("UTC"))
        locked = {p for p in ids_all if lineup_rules.is_locked(p, (info.get(p) or {}).get("team"), starts, now)}
        return {"week": week, "slots": slots, "teams": out_teams, "names": names, "info": info, "proj": proj, "locked": sorted(locked),
                "designation": designation, "bye_teams": list(fo.get("bye_teams") or []), "source": "app" if own else "sleeper"}
    return _cached(("set_lineups", o.league_id, o.season, week), 120, build)


def lineups_tool(session: Session, fo: dict[str, Any], state: dict[str, Any]) -> Any:
    from league_ai import team_lineups
    from league_ai.tools import ToolSpec

    def run(owner: str | None = None) -> dict[str, Any]:
        data = set_lineups(session, fo, state)
        teams = data["teams"]
        if owner:
            want = owner.strip().casefold()
            teams = [t for t in teams if want in t["owner"].casefold()] or teams
        single = len(teams) == 1
        common = {"names": data["names"], "info": data["info"], "proj": data["proj"], "bye_teams": set(data["bye_teams"]),
                  "locked": set(data["locked"]), "designation": data["designation"]}
        return {
            "week": data["week"],
            "teams": [{"owner": t["owner"], "opponent": t["opponent"],
                       **team_lineups.team_lineup(slots=data["slots"], starters=t["starters"], roster=t["roster"], bench_size=8 if single else 4, **common)}
                      for t in teams],
            "how_to_use": "These are the lineups each owner has actually SET right now (proj = this week's projection in league scoring if he plays; injury tags are in flags). "
                          "Players on taxi or IR can't be started, so never suggest them. 'game started' players are locked for the week. "
                          "better_bench_options compares projections only; weigh matchup and injury news before calling a swap.",
        }
    return ToolSpec("get_lineups", "The lineup each team has actually SET this week: starters by slot with projections, injury/bye flags and "
                    "locks, top bench options, taxi/IR players who can't play, empty slots and clear bench upgrades. Pass owner for one team "
                    "(the asking owner included); leave it out for every team in the league.",
                    {"type": "object", "properties": {"owner": {"type": "string", "description": "Owner name (or part of it). Omit for all teams."}}}, run)


def _pct_word(note: str | None) -> str:
    """'-35% vs league median' -> '-35%'; anything without a percentage -> ''."""
    first = (note or "").split(" ")[0]
    return first if first.endswith("%") else ""


def _my_odds(odds: dict[str, Any] | None, owner: str) -> dict[str, Any] | None:
    name = next((t for t in (odds or {}).get("odds", {}) if t.casefold() == owner.casefold()), None)
    if not odds or name is None:
        return None
    return {"pct": odds["odds"][name], "change": odds["change"].get(name), "weeks_left": odds["weeks_left"], "spots": odds["spots"]}


def home(session: Session) -> dict[str, Any]:
    """The Front Office screen before you ask anything: tiles, this week's brief, starters and the report card."""
    o = session.owner
    fo = session.front_office()
    week = int(fo.get("week") or 0)
    saved = load_brief(session.client, o.league_id, o.user_id, o.season, week)
    mine, win = session.my_week(fo)
    odds = session.odds_summary(fo)
    try:
        moves = session.moves(fo)
    except Exception as exc:
        print(f"APP_MOVES_ERROR {type(exc).__name__}: {exc}", flush=True)
        moves = []
    return {
        "greeting": greeting(o.owner_name),
        "ai_ready": ai_ready(),
        "week": week,
        "season": o.season,
        "tiles": fo.get("tiles") or [],
        # The three tiles on the Front Office screen: weakest spot, playoff odds, power rank.
        "header": {
            "weakest": {"slot": mine.get("weakest_slot"), "note": _pct_word(mine.get("weakest_note"))} if mine and mine.get("weakest_slot") else None,
            "odds": _my_odds(odds, o.owner_name),
            "power": {"rank": mine.get("now_rank"), "move": fo.get("power_movement")} if mine else None,
        },
        "moves": moves,
        "win": {"pct": round(100 * win["win"]), "opponent": win["opp"]} if win else None,
        "brief": merge_brief(fo.get("data_brief") or {}, saved),
        "prompts": rotating_prompts(week=week),
        "report_card": report_card(session.client, o, week),
        # No "Open in Sleeper" button once the league makes its own moves.
        "sleeper_league_id": None if moves_on(session) else session.sleeper_id,
    }


def gm_tools(session: Session, fo: dict[str, Any] | None, *, question: Callable[[], str], conversation_id: Callable[[], str | None],
             state: dict[str, Any] | None = None) -> tuple[Any, Any]:
    """Every tool the Assistant GM gets, for the app and the website alike: (tools, what the odds trial watches)."""
    o, client = session.owner, session.client
    state = state if state is not None else session.state()
    if session.sleeper_id:
        # Players on a Sleeper roster without a contract row yet (fresh rookie picks) aren't free agents.
        try:
            from api import league as league_api
            names = league_api.roster_names(client, o.league_id, session.sleeper_id)
            state = {**state, "sleeper_rostered": {pid: names.get(rid, f"Roster {rid}") for pid, rid in league_api.sleeper_owners(session.sleeper_id).items()}}
        except Exception:
            pass
    # Moves the GM can propose for the owner to confirm (lineups, offers, bids, adds, drops): only once the league runs its own moves.
    session.moves = gm_moves.Tray()
    extra = [live_week.scoreboard_tool(client, o.league_id, session.sleeper_id, o.season, session.week)]
    if fo:
        extra += [matchup_tool(session, fo), lineups_tool(session, fo, state)]
    if fo and moves_on(session):
        extra += gm_moves.tools(session, fo, state, session.moves, lambda: set_lineups(session, fo, state))
    tools = runtime.chat_tools(client, o, state=state, rules=session.rules(), league=session.league, week=session.week(),
                               positions=session.positions, playoff_week=session.playoff_start,
                               question=question, conversation_id=conversation_id,
                               odds=(lambda: _gm_odds(session, fo)) if fo else None,
                               extra=extra)
    return tools, odds_trial.watch(tools)


def live_context(session: Session, fo: dict[str, Any] | None, base: str | None) -> str:
    """The week context plus the live league scoreboard (every matchup, last week's results, standings, NFL scores), so
    the GM always knows where the week stands, mid-game included. App and website both build it here."""
    o = session.owner
    try:
        table = runtime.standings(session.client, o.league_id, o.season, session.sleeper_id) if fo is None else fo.get("standings")
        block = live_week.context_block(session.client, o.league_id, session.sleeper_id, o.season, session.week(), standings=table, owner=o.owner_name)
    except Exception as exc:
        print(f"APP_LIVE_CONTEXT_ERROR {type(exc).__name__}", flush=True)
        block = ""
    return "\n\n".join(x for x in ((base or "").strip(), block) if x)


def moves_on(session: Session) -> bool:
    """The league's own lineups, trades and pickups are switched on (league_app_transactions.enabled)."""
    from api import trade_offers
    o = session.owner
    return bool(_cached(("moves_on", o.league_id), 60, lambda: trade_offers.enabled(session.client, o.league_id)))


def _saved_moves(session: Any) -> dict[str, Any]:
    tray = getattr(session, "moves", None)
    return {"moves": list(tray.moves)} if tray and tray.moves else {}


def move_cards(session: Session) -> list[dict[str, Any]]:
    tray = getattr(session, "moves", None)
    return [gm_moves.public(m) for m in (tray.moves if tray else [])]


def settle_move(session: Session, conversation_id: str, move_id: str, action: str, option_id: str | None = None) -> dict[str, Any]:
    """The owner tapped Confirm (or Dismiss) on a card the GM proposed. Confirm makes the move through the same
    database calls as the owner's own taps; the card's new status is saved with the conversation."""
    o, client = session.owner, session.client
    memory = o.memory(client)
    row = memory.get_conversation(conversation_id)
    if row is None:
        raise gm_moves.MoveError("Conversation not found")
    messages = [dict(m) for m in row.get("messages") or []]
    hit = gm_moves.find(messages, move_id)
    if hit is None:
        raise gm_moves.MoveError("That card wasn't found")
    i, move = hit
    if action == "confirm" and not moves_on(session):
        raise gm_moves.MoveError("Moves in the app turn on for the playoffs")

    def lineup_data() -> dict[str, Any]:
        fo = session.front_office()
        _cache.pop(("set_lineups", o.league_id, o.season, int(fo.get("week") or 0)), None)  # the lineup as it is right now
        return set_lineups(session, fo, session.state())

    done = gm_moves.settle(client, league_id=o.league_id, season=o.season, team_id=o.league_team_id, move=move, action=action,
                           lineup_data=lineup_data, option_id=option_id)
    messages[i]["moves"] = [done if str(m.get("id")) == move_id else m for m in messages[i].get("moves") or []]
    memory.save_conversation(conversation_id, messages)
    if done["status"] == gm_moves.DONE:
        for key in [k for k in _cache if isinstance(k, tuple) and k and k[0] in ("state", "set_lineups", "fo")]:
            _cache.pop(key, None)
    return gm_moves.public(done)


def shadow_tools(session: Session, fo: dict[str, Any] | None, question: str, conversation_id: Callable[[], str | None],
                 state: dict[str, Any] | None = None) -> Callable[[], Any]:
    """A builder for the side-by-side model test's own tool registry (league_ai.shadow_model). Building GM tools swaps
    the session's move tray, so the real answer's tray is put back."""
    def build() -> Any:
        tray = session.moves
        try:
            return gm_tools(session, fo, question=lambda: question, conversation_id=conversation_id, state=state)[0]
        finally:
            session.moves = tray
    return build


def after_answer(session: Session, seen: Any, *, conversation_id: str | None, question: str, answer: str) -> None:
    o = session.owner
    odds_trial.maybe_run(session.client, league_id=o.league_id, user_id=o.user_id, conversation_id=conversation_id, question=question,
                         answer=answer, seen=seen, sdk_factory=lambda: runtime.ClaudeClient()._client())


def ask(session: Session, question: str, conversation_id: str | None, on_event: Callable[[str, Any], None] | None = None,
        inbox: Callable[[bool], list[str]] | None = None, images: list[Any] | None = None) -> dict[str, Any]:
    """One chat turn. Returns the answer, or a friendly error the app can show."""
    o, client = session.owner, session.client
    memory = o.memory(client)
    history: list[dict[str, str]] = []
    if conversation_id:
        row = memory.get_conversation(conversation_id)
        if row is None:
            conversation_id = None
        else:
            history = [history_message(m) for m in row.get("messages") or []]
    try:
        fo = session.front_office()
    except Exception as exc:
        print(f"APP_FRONT_OFFICE_ERROR {type(exc).__name__}: {exc}", flush=True)
        fo = None
    tools, seen = gm_tools(session, fo, question=lambda: question, conversation_id=lambda: conversation_id)
    turn = runtime.chat_turn(client, o, shadow_tools=shadow_tools(session, fo, question, lambda: conversation_id), question=question, history=history, conversation_id=conversation_id, pack=session.pack(), tools=tools,
                             on_event=on_event, week_context=live_context(session, fo, week_context(fo, o.owner_name)), **({"inbox": inbox} if inbox else {}),
                             **({"images": images} if images else {}), assistant_extra=lambda: _saved_moves(session))
    if turn.result.ok:
        after_answer(session, seen, conversation_id=turn.conversation_id, question=question, answer=turn.result.text)
    if turn.notes_changed:
        session.forget_pack()  # new notes show up in the next answer
    result = turn.result
    print(result.trace_line(), flush=True)
    return {"ok": result.ok, "text": result.text if result.ok else result.human_error, "conversation_id": turn.conversation_id,
            **({"moves": move_cards(session)} if result.ok and move_cards(session) else {})}


def history_message(m: dict[str, Any]) -> dict[str, Any]:
    """A saved message as the next turn needs it: role and text, plus the text reading of any screenshot it carried."""
    out = {"role": m.get("role", "user"), "content": m.get("content", "")}
    if m.get("moves"):
        out["moves"] = m["moves"]  # kept, so the next save doesn't drop earlier cards
    if m.get("photos"):
        out.update(photos=m.get("photos"), screenshot=m.get("screenshot") or "")
    return out


def stream_event(kind: str, payload: Any) -> dict[str, Any] | None:
    """A model event as the app sees it: a status line for each lookup, text as it arrives."""
    if kind == "tool":
        return {"e": "status", "text": runtime.TOOL_STATUS.get(str(payload), "Checking the data")}
    if kind == "text":
        return {"e": "text", "d": str(payload or "")} if payload else None
    if kind == "reset":
        return {"e": "reset"}  # text before a lookup is replaced by the next round's answer
    if kind == "round":
        return {"e": "round"}
    return None


# Answers keep going on the server when the phone locks or the app closes. Each owner's
# latest answer lives here (this server copy only) until JOB_KEEP_SECONDS after it lands,
# so the app can pick it back up with resume_stream() when it comes back.
JOB_KEEP_SECONDS = 30 * 60


class ChatJob:
    def __init__(self, question: str, conversation_id: str | None) -> None:
        self.question = question
        self.conversation_id = conversation_id
        self.started = time.time()
        self.finished: float | None = None
        self.events: list[dict[str, Any]] = [{"e": "status", "text": "Reading your roster"}]
        self.lock = threading.Condition()
        self.inbox: list[str] = []
        self.closed = False  # the answer is finished: anything typed now is a new question

    def tell(self, text: str) -> bool:
        """The owner typed more while the GM is still working. False once the answer is done."""
        with self.lock:
            if self.closed:
                return False
            self.inbox.append(text)
            self.events.append({"e": "added", "text": text})
            self.lock.notify_all()
            return True

    def take(self, final: bool) -> list[str]:
        """Hand the GM what was typed; with final and nothing waiting, close the inbox."""
        with self.lock:
            got, self.inbox = self.inbox, []
            if final and not got:
                self.closed = True
            return got

    def add(self, event: dict[str, Any], *, last: bool = False) -> None:
        with self.lock:
            self.events.append(event)
            if last:
                self.finished = time.time()
                self.closed = True
            self.lock.notify_all()

    def follow(self) -> Iterator[str]:
        """Every event so far, then each new one as it comes, until the answer is done."""
        sent = 0
        while True:
            with self.lock:
                while sent >= len(self.events) and self.finished is None:
                    self.lock.wait(timeout=15)
                batch = self.events[sent:]
                sent += len(batch)
                over = self.finished is not None and sent >= len(self.events)
            for event in batch:
                yield json.dumps(event) + "\n"
            if over:
                return


_jobs: dict[str, ChatJob] = {}
_jobs_lock = threading.Lock()


def _job_key(session: Session | None) -> str:
    return str(getattr(getattr(session, "owner", None), "user_id", None) or "anon")


def _sweep(now: float) -> None:
    for key, job in list(_jobs.items()):
        if job.finished is not None and now - job.finished > JOB_KEEP_SECONDS:
            _jobs.pop(key, None)


def ask_stream(session: Session, question: str, conversation_id: str | None, images: list[Any] | None = None) -> Iterator[str]:
    """The same turn as ask(), as newline-delimited JSON events ending with a 'done' event.
    The answer runs on its own thread, so it finishes even if the phone drops the connection."""
    job = ChatJob(question, conversation_id)
    with _jobs_lock:
        _sweep(time.time())
        _jobs[_job_key(session)] = job

    def on_event(kind: str, payload: Any) -> None:
        event = stream_event(kind, payload)
        if event:
            job.add(event)

    def run() -> None:
        try:
            done = {"e": "done", **ask(session, question, conversation_id, on_event, inbox=job.take, **({"images": images} if images else {}))}
        except Exception as exc:
            print(f"APP_CHAT_ERROR {type(exc).__name__}", flush=True)
            done = {"e": "done", "ok": False, "text": "Something went wrong. Try again.", "conversation_id": conversation_id}
        job.add({**done, "question": question}, last=True)

    threading.Thread(target=run, daemon=True).start()
    return job.follow()


def tell(session: Session, text: str) -> bool:
    """Add to the answer the GM is working on right now. False when there isn't one (send it as a new question)."""
    with _jobs_lock:
        job = _jobs.get(_job_key(session))
    return bool(job and job.tell(text))


def resume_stream(session: Session) -> Iterator[str]:
    """Pick the owner's latest answer back up: replays it from the start and follows it to the end.
    A single {"e": "none"} when there's nothing (never asked, older than 30 minutes, or the server restarted)."""
    with _jobs_lock:
        _sweep(time.time())
        job = _jobs.get(_job_key(session))
    if job is None:
        return iter([json.dumps({"e": "none"}) + "\n"])

    def stream() -> Iterator[str]:
        yield json.dumps({"e": "job", "question": job.question, "conversation_id": job.conversation_id}) + "\n"
        yield from job.follow()

    return stream()


def conversations(client: Any, owner: runtime.Owner) -> list[dict[str, Any]]:
    return [{"id": str(r["id"]), "title": r.get("title") or "Conversation", "updated_at": r.get("updated_at")}
            for r in owner.memory(client).list_conversations()]


def conversation(client: Any, owner: runtime.Owner, conversation_id: str) -> dict[str, Any] | None:
    row = owner.memory(client).get_conversation(conversation_id)
    if not row:
        return None
    messages = [{"role": m.get("role", "user"), "content": m.get("content", ""), **({"photos": int(m["photos"])} if m.get("photos") else {}),
                 **({"moves": [gm_moves.public(x) for x in m["moves"]]} if m.get("moves") else {})}
                for m in row.get("messages") or []]
    # The website's old opening line isn't part of the conversation.
    messages = [m for m in messages if not str(m["content"]).startswith("Hi, I'm **Coach Condor**")]
    return {"id": str(row["id"]), "title": row.get("title") or "Conversation", "messages": messages}
