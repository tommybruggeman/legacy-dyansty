"""Push alerts to owners' phones: the wording of every alert, the owner's on/off switches, quiet hours, the weekly
limit, and delivery straight to Apple (api.apns). No paid or third-party push service.

How it flows:
  1. A producer (scripts/push_alerts.py, every 10 minutes) decides an owner should hear about something and calls
     enqueue(): one row in push_outbox per owner, keyed so the same alert is never queued twice.
  2. deliver() sends what is due: it skips switched-off kinds, holds alerts during the owner's quiet hours
     (11 PM to 8 AM in their time zone) until morning, drops alerts that went stale (a lineup alert after kickoff),
     and stops at WEEKLY_LIMIT alerts per owner per 7 days (over-the-cap and urgent alerts don't count).

The wording below is what Tommy approved on 2026-11-04 (mockups in the project files: mobile/ios-app/push-alerts/).
Everything here prints counts only (the repo and its Actions logs are public).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LEAGUE_TZ = ZoneInfo("America/Denver")
QUIET_START, QUIET_END = time(23, 0), time(8, 0)
WEEKLY_LIMIT = 12
MORNING = time(9, 0)

# Every kind an owner can switch off (app Settings > Alerts and the website's Settings > Alerts), in display order.
KINDS: dict[str, str] = {
    "lineup": "Lineup problems",
    "injury": "Injuries",
    "status": "Player status",
    "results": "Final scores",
    "stat_fix": "Stat corrections",
    "waivers": "Waivers processed",
    "deadlines": "Deadlines",
    "cap": "Over the cap",
    "trade_offers": "Trade offers",
    "trades": "Trades completed",
    "playoffs": "Playoffs",
    "rollover": "Rollover",
    "awards": "Season awards",
    "shotgun": "Shotgun watch",
    "app_moves": "Moves made in Sleeper",
}
KIND_NOTES: dict[str, str] = {
    "lineup": "A starter is out for the season, on bye, or a slot is empty, before kickoff.",
    "injury": "A starter is ruled out, or inactive 30 minutes before kickoff.",
    "status": "Any of your players' status changes: Questionable, Doubtful, Out, IR, PUP, away from the team, retired, or back to healthy.",
    "results": "Your matchup result once the week's last game ends.",
    "stat_fix": "A stat correction changed your score.",
    "waivers": "Wednesday and Sunday mornings, after waivers run.",
    "deadlines": "Taxi, team option and trade deadline reminders.",
    "cap": "When a move puts you over the cap, Friday and Sunday mornings while you're still over, and the forfeit at Sunday's kickoff.",
    "trade_offers": "Offers sent to you, and answers to yours.",
    "trades": "A trade was completed in the league.",
    "playoffs": "You clinched a spot, and when the bracket is set.",
    "rollover": "The day a new season starts.",
    "awards": "The Tuesday after the final: the season's awards are out.",
    "shotgun": "Monday at 5 PM ET, only if you can still finish last that week.",
    "app_moves": "A reminder when you change something in Sleeper after the league moved into the app.",
}
NOT_LIMITED = {"cap", "status", "app_moves", "awards"}  # never counted toward (or stopped by) the weekly limit (status has its own switch)


# ---- time helpers -----------------------------------------------------------------------------------

def zone(name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(name) if name else LEAGUE_TZ
    except (ZoneInfoNotFoundError, ValueError):
        return LEAGUE_TZ


def parse_ts(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        out = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=timezone.utc)


def quiet(now: datetime, tz: str | None) -> bool:
    """11 PM to 8 AM where the owner is."""
    local = now.astimezone(zone(tz)).time()
    return local >= QUIET_START or local < QUIET_END


def next_morning(after: datetime, tz: str | None = None, at: time = MORNING) -> datetime:
    """The next `at` (9 AM) where the owner is, on or after `after`."""
    tzinfo = zone(tz)
    local = after.astimezone(tzinfo)
    target = datetime.combine(local.date(), at, tzinfo)
    if target < local:
        target = datetime.combine(local.date() + timedelta(days=1), at, tzinfo)
    return target.astimezone(timezone.utc)


def day_name(when: datetime, tz: str | None = None) -> str:
    return when.astimezone(zone(tz)).strftime("%A")


def clock(when: datetime, tz: str | None = None) -> str:
    """'8:20 PM' in the owner's time zone."""
    local = when.astimezone(zone(tz))
    return local.strftime("%I:%M %p").lstrip("0")


def short_date(when: datetime, tz: str | None = None) -> str:
    """'Tue, Nov 24'."""
    local = when.astimezone(zone(tz))
    return f"{local.strftime('%a, %b')} {local.day}"


# ---- the wording ----------------------------------------------------------------------------------

@dataclass(frozen=True)
class Alert:
    kind: str
    key: str
    title: str
    body: str
    url: str
    urgent: bool = False


SLOT_WORDS = {"FLEX": "FLEX", "SUPER_FLEX": "Superflex", "REC_FLEX": "WR/TE flex", "WRRB_FLEX": "RB/WR flex", "DEF": "DEF"}
LINEUP_URL = "/my-team"


def health_url(player_id: str | None) -> str:
    """An alert about a hurt starter opens his player page scrolled to the Health section."""
    return f"/player/{player_id}?section=health" if player_id else LINEUP_URL


def slot_word(slot: str) -> str:
    return SLOT_WORDS.get(slot, slot)


def _sub(sub: Mapping[str, Any] | None) -> str:
    if not sub:
        return ""
    proj = sub.get("proj")
    return f" Look at starting {sub['name']}" + (f" ({float(proj):.1f} proj)." if proj else ".")


def lineup_problem(*, week: int, day: str, slot: str, problem: str, name: str | None, player_id: str | None,
                   sub: Mapping[str, Any] | None) -> Alert:
    """problem: 'bye', 'empty', or a status word ('IR', 'suspended', ...)."""
    where = f"your {slot_word(slot)} spot"
    if problem == "empty":
        first = f"{where[0].upper()}{where[1:]} is empty."
    elif problem == "bye":
        first = f"{name} is on bye and still in {where}."
    else:
        first = f"{name} is {problem} and still in {where}."
    return Alert("lineup", f"lineup:{week}:{player_id or 'empty-' + slot}", f"Lineup problem for {day}", first + _sub(sub),
                 LINEUP_URL if problem in ("bye", "empty") else health_url(player_id))


def ruled_out(*, week: int, day: str, name: str, player_id: str, body_part: str | None, sub: Mapping[str, Any] | None) -> Alert:
    part = (body_part or "").strip()
    first = f"{part.capitalize()}, out for {day}." if part else f"Out for {day}."
    return Alert("injury", f"out:{week}:{player_id}", f"{name} ruled out", first + _sub(sub), health_url(player_id))


def inactive(*, week: int, name: str, player_id: str, sub: Mapping[str, Any] | None) -> Alert:
    return Alert("injury", f"out:{week}:{player_id}", f"{name} is inactive",
                 "Kickoff in 30 minutes and he's in your lineup." + _sub(sub), health_url(player_id), urgent=True)


# Status alerts (Tommy, 2026-11-18): title says it all ("\U0001f6d1 Mike Evans is Out"), body is one sentence from the injury report.
STATUS_EMOJI = {"Healthy": "\u2705", "Questionable": "\u26a0\ufe0f", "Doubtful": "\U0001f7e0", "Out": "\U0001f6d1", "DTD": "\u23f3",
                "IR": "\U0001f3e5", "PUP": "\U0001fa7c", "NFI": "\U0001fa7c", "Sus": "\u26d4", "Away": "\U0001f6aa",
                "Retired": "\U0001f44b"}
STATUS_NAME = {"Healthy": "Healthy", "Questionable": "Questionable", "Doubtful": "Doubtful", "Out": "Out", "DTD": "Day-to-day",
               "IR": "IR", "PUP": "PUP", "NFI": "NFI", "Sus": "Suspended", "Away": "away from the team", "Retired": "retired"}
_ON = {"IR", "PUP", "NFI"}  # "is on IR", not "is IR"


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _is(status: str) -> str:
    return ("on " if status in _ON else "") + STATUS_NAME.get(status, status)


def _part(c: Mapping[str, Any]) -> str:
    return str(c.get("body_part") or "").strip().lower()


def _status_sentence(c: Mapping[str, Any]) -> str:
    to, part = c["to_status"], _part(c)
    if to == "Healthy":
        return "He's off the injury report."
    if to == "Sus":
        return "He's suspended by the NFL."
    if to == "Retired":
        return "He's on the NFL's retired list."
    if to == "Away":
        if c.get("source") == "news":
            return "Reports say he's stepping away from football. Not official yet."
        return "He's away from the team."
    return f"He's listed with a {part} injury." if part else "No injury listed yet."


def status_change(*, changes: list[Mapping[str, Any]], names: Mapping[str, str]) -> Alert:
    """One owner's status changes from one check (usually one). changes: [{id, sleeper_id, from_status, to_status, body_part}].
    One change: "\U0001f6d1 Mike Evans is Out" / "He's listed with a hamstring injury."
    Several: "\U0001f4cb 3 of your players changed status" / one line per player."""
    ids = "-".join(str(c.get("id") or c["sleeper_id"]) for c in changes)
    if len(changes) == 1:
        c = changes[0]
        name = names.get(c["sleeper_id"], "Your player")
        emoji = STATUS_EMOJI.get(c["to_status"], "\U0001fa79")
        what = "may be stepping away" if c["to_status"] == "Away" and c.get("source") == "news" else f"is {_is(c['to_status'])}"
        return Alert("status", f"status:{ids}", f"{emoji} {name} {what}",
                     _status_sentence(c), health_url(c["sleeper_id"]))
    lines = []
    for c in changes[:4]:
        part = _part(c) if c["to_status"] not in ("Healthy", "Sus", "Away", "Retired") else ""
        lines.append(f"{STATUS_EMOJI.get(c['to_status'], chr(0x1fa79))} {names.get(c['sleeper_id'], 'Player')}: "
                     f"{_cap(STATUS_NAME.get(c['to_status'], c['to_status']))}" + (f" ({part})" if part else ""))
    if len(changes) > 4:
        lines.append(f"and {len(changes) - 4} more")
    return Alert("status", f"status:{ids}", f"\U0001f4cb {len(changes)} of your players changed status", "\n".join(lines), LINEUP_URL)


TRASH_TALK = (
    "{opp} won with {opp_score}. Let that sink in.",
    "{opp} takes this one. Bounce back next week.",
    "Tough one. {opp} gets the bragging rights this week.",
    "{opp} got you this time. Run it back.",
)
def _pts(x: float) -> str:
    return f"{x:.1f}"


def final_result(*, season: int, week: int, opp: str, me: float, them: float, top5: bool, rank: int | None,
                 cut: float | None, game_url: str) -> Alert:
    """Monday night's result. Title is the score; one short line under it."""
    key = f"final:{season}:{week}"
    if me > them:
        title = f"You beat {opp} {_pts(me)} – {_pts(them)}"
        body = "You got a win and a top 5 performance." if top5 else "You got a win."
    elif me < them:
        title = f"{opp} beat you {_pts(them)} – {_pts(me)}"
        if top5:
            body = "You got a top 5 performance."
        else:
            pick = int(hashlib.sha256(f"{season}:{week}:{opp}".encode()).hexdigest(), 16) % len(TRASH_TALK)
            body = TRASH_TALK[pick].format(opp=opp, opp_score=f"{them:.0f}")
    else:
        title = f"You tied {opp} {_pts(me)} – {_pts(them)}"
        body = "You got a top 5 performance." if top5 else ""
    if not top5 and rank == 6 and cut is not None and cut > me:
        miss = f"You missed the top 5 by {cut - me:.1f} pts."
        body = miss if me < them else f"{body} {miss}".strip()  # on a loss it replaces the trash talk
    return Alert("results", key, title, body, game_url)


def playoff_result(*, season: int, week: int, opp: str, me: float, them: float, won: bool, next_round: str | None,
                   champion: bool, game_url: str) -> Alert:
    """A playoff round is over. Winners hear where they go next; a loss is just the score (Tommy: no 'season over')."""
    key = f"final:{season}:{week}"
    if won:
        title = f"You beat {opp} {_pts(me)} – {_pts(them)}"
        body = "You won the Legacy championship!" if champion else (f"You're moving on to the {next_round.lower()}." if next_round else "")
    else:
        title, body = f"{opp} beat you {_pts(them)} – {_pts(me)}", ""
    return Alert("results", key, title, body, game_url)


def stat_correction(*, season: int, week: int, correction_id: str, result_changed: bool, winner: str, winner_pts: float,
                    loser: str, loser_pts: float, top5_change: str | None = None) -> Alert:
    """top5_change: 'gained', 'lost' or None. Opens the stat correction card in Activity."""
    body = (f"Result changed: {winner} {_pts(winner_pts)} – {loser} {_pts(loser_pts)}." if result_changed
            else "Score updated, result unchanged.")
    if top5_change == "gained":
        body += " You're now a top 5 week."
    elif top5_change == "lost":
        body += " You lost your top 5 week."
    return Alert("stat_fix", f"statfix:{correction_id}", f"Stat correction, Week {week}", body, f"/activity?correction={correction_id}")


def waivers_done(*, run_key: str, moves: int, league_name: str) -> Alert:
    word = "move" if moves == 1 else "moves"
    return Alert("waivers", f"waivers:{run_key}", "Waivers processed", f"{moves} {word} went through in {league_name}.", "/activity")


def taxi_after_draft(*, season: int) -> Alert:
    return Alert("deadlines", f"taxi-draft:{season}", "Rookie draft is done",
                 "Pick your Taxi rookie. His taxi year doesn't use up a contract year.", "/my-team")


def taxi_last_day(*, season: int, kickoff: datetime, tz: str | None) -> Alert:
    return Alert("deadlines", f"taxi-24h:{season}", "24 hours to set your Taxi player",
                 f"The season starts tomorrow at {clock(kickoff, tz)}. After kickoff, no rookie can go on taxi.", "/my-team")


def _names(names: list[str]) -> str:
    if len(names) <= 1:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def option_reminder(*, season: int, left: str, names: list[str]) -> Alert:
    """left: '7d' or '24h'. 'Malik Nabers and Brock Bowers to exercise their team option.'"""
    their = "his" if len(names) == 1 else "their"
    title = "7 days left" if left == "7d" else "24 hours left"
    return Alert("deadlines", f"option-{left}:{season}", title, f"{_names(names)} to exercise {their} team option.", "/my-team")


def trade_deadline(*, season: int, left: str, deadline: datetime, tz: str | None) -> Alert:
    if left == "7d":
        return Alert("deadlines", f"trade-7d:{season}", "7 days until the trade deadline",
                     f"Trades lock {short_date(deadline, tz)} at {clock(deadline, tz)}.", "/front-office")
    return Alert("deadlines", f"trade-12h:{season}", "12 hours until the trade deadline",
                 f"Trades lock at {clock(deadline, tz)}.", "/front-office")


def _money(n: float) -> str:
    return f"${n:,.0f}" if float(n).is_integer() else f"${n:,.2f}"


# Over-the-cap rule (Tommy, 2026-11-17): a team over the cap at Sunday's first kickoff forfeits that week.
# Alerts (Tommy, 2026-11-18): when the move that puts you over goes through, Friday morning, Sunday morning, and the
# forfeit once Sunday's games start. Nothing on the other days.
def _deadline(in_season: bool) -> str:
    return "Get under before Sunday's first kickoff or you forfeit that week." if in_season else "Get under before Week 1 kicks off."


def went_over(*, key: str, over: float, player: str | None, in_season: bool) -> Alert:
    """The move that put you over just went through (a waiver claim names the player)."""
    first = f"Your claim for {player} puts you over the cap." if player else f"Your latest move puts you {_money(over)} over the cap."
    return Alert("cap", key, f"You're {_money(over)} over the cap", f"{first} {_deadline(in_season)}", "/my-team")


def over_cap_friday(*, season: int, week: int, over: float, kickoff: datetime | None, tz: str | None) -> Alert:
    """Friday 9 AM, while still over."""
    when = f" ({short_date(kickoff, tz)}, {clock(kickoff, tz)})" if kickoff else ""
    return Alert("cap", f"cap-fri:{season}:{week}", "Get under the cap by Sunday",
                 f"You're {_money(over)} over. Get under before Sunday's first kickoff{when} or you forfeit Week {week}.", "/my-team")


def over_cap_sunday(*, season: int, week: int, over: float, kickoff: datetime, tz: str | None) -> Alert:
    """Sunday morning, while still over."""
    return Alert("cap", f"cap-sun:{season}:{week}", f"Last chance: {_money(over)} over the cap",
                 f"Get under before today's first kickoff at {clock(kickoff, tz)} or you forfeit Week {week}.", "/my-team")


def auto_loss(*, season: int, week: int, over: float) -> Alert:
    """Sunday, once the first game kicks off with the team still over."""
    return Alert("cap", f"auto-loss:{season}:{week}", f"You forfeited Week {week}",
                 f"You were {_money(over)} over the cap when Sunday's games started, so you forfeit this matchup and can't earn a top 5 point.",
                 "/my-team")


def trade_offer_received(*, offer_id: str, sender: str) -> Alert:
    return Alert("trade_offers", f"offer:{offer_id}", "New trade offer", f"{sender} sent you a trade offer.", "/transactions")


def trade_offer_answered(*, offer_id: str, partner: str, accepted: bool) -> Alert:
    if accepted:
        return Alert("trade_offers", f"offer-answer:{offer_id}", "Trade accepted", f"{partner} accepted your trade offer.", "/activity")
    return Alert("trade_offers", f"offer-answer:{offer_id}", "Trade declined", f"{partner} declined your trade offer.", "/transactions")


def trade_completed(*, trade_id: str, league_name: str | None) -> Alert:
    return Alert("trades", f"trade:{trade_id}", "", f"A trade was completed in {league_name or 'your league'}",
                 f"/activity?focus={trade_id}")


def sleeper_move(*, key: str) -> Alert:
    """An owner changed something in Sleeper after the league moved into the app (Tommy's wording, 2026-12-03)."""
    return Alert("app_moves", key, "All changes are handled in Legacy Dynasty now",
                 "Your change in Sleeper didn't count. Make it here instead.", "/my-team")


def trades_open(*, season: int) -> Alert:
    return Alert("trades", f"trades-open:{season}", "Trading is open again", "Trades are back on in Legacy Dynasty.", "/my-team")


def clinched(*, season: int) -> Alert:
    return Alert("playoffs", f"clinch:{season}", "You clinched a playoff spot", "You're in the playoffs.", "/league?at=standings")


def bracket_set(*, season: int, seed: int, opp: str | None, week: int) -> Alert:
    body = f"You're the {seed} seed." + (f" You play {opp} in Week {week}." if opp else "")
    return Alert("playoffs", f"bracket:{season}", "Playoffs are set", body, "/league")


def rollover_done(*, season: int) -> Alert:
    return Alert("rollover", f"rollover:{season}", f"{season - 1} → {season}",
                 "A new season has started in Legacy. Take a look at your team.", "/my-team")


def awards_out(*, season: int) -> Alert:
    return Alert("awards", f"season-awards:{season}", f"The {season} awards are in 🏆",
                 "Manager of the Year, MVP, Fleeced, Shotgun King and more. See who won.", "/history?tab=Awards")


def _players(n: int) -> str:
    return f"{n} player{'' if n == 1 else 's'}"


def shotgun_watch(*, season: int, week: int, me_last: bool, gap: float, other: str, my_left: int, other_left: int) -> Alert:
    """Monday's heads-up to an owner who can still finish last. `other` is the next team up when I'm projected last,
    otherwise the team projected last; `gap` is the projected points between us."""
    key = f"shotgun:{season}:{week}"
    if me_last:
        body = (f"You're projected {_pts(gap)} pts behind {other} with {_players(my_left)} still to play." if my_left
                else f"You're done and {_pts(gap)} pts behind {other}'s projection. {other} has {_players(other_left)} left.")
        return Alert("shotgun", key, "Shotgun watch: you're projected last", body, "/")
    body = f"You're projected {_pts(gap)} pts ahead of {other}" + (f", who has {_players(other_left)} left." if other_left else ".")
    return Alert("shotgun", key, "Shotgun watch: you could still finish last", body, "/")


def shotgun_targets(live: Mapping[int, Mapping[str, Any]], alive: set[int]) -> list[tuple[int, bool, int, float]]:
    """Who gets Monday's Shotgun watch: every team that can still finish last (alive), as
    (roster_id, me_last, other roster_id, projected gap). Nobody hears it once last place is locked."""
    if len(alive) < 2:
        return []
    ranked = sorted(alive, key=lambda r: (live[r]["projected"], live[r]["score"]))
    last, nxt = ranked[0], ranked[1]
    out = [(last, True, nxt, round(live[nxt]["projected"] - live[last]["projected"], 1))]
    out += [(r, False, last, round(live[r]["projected"] - live[last]["projected"], 1)) for r in ranked[1:]]
    return out


def test_alert(now: datetime) -> Alert:
    return Alert("test", f"test:{now.strftime('%Y%m%d%H%M%S')}", "Alerts are on", "This is what a Legacy Dynasty alert looks like.", "/settings")


# ---- pure decisions --------------------------------------------------------------------------------

def clinched_teams(points: Mapping[int, float], weeks_left: int, spots: int, per_week: float = 3.0) -> set[int]:
    """Teams sure of a playoff spot: fewer than `spots` other teams can still reach their points.

    A team that could tie is counted as a threat (the tiebreaker is points for, which isn't settled)."""
    best = {rid: pts + weeks_left * per_week for rid, pts in points.items()}
    out = set()
    for rid, pts in points.items():
        threats = sum(1 for other, top in best.items() if other != rid and top >= pts)
        if threats < spots:
            out.add(rid)
    return out


# Pre-kickoff re-check (Tommy, 2026-11-29: "re-check calls ~90 minutes before games, when inactives come out"): once
# the inactives are in, a healthy bench player who now clearly out-projects a starter gets one alert. Only clear calls
# (25%+ and 3+ points apart): graded on every saved lineup, calls closer than that are near coin flips.
UPGRADE_SHARE = 0.25
UPGRADE_POINTS = 3.0


def clear_upgrade(starter_proj: float | None, sub: Mapping[str, Any] | None) -> bool:
    if not sub or starter_proj is None:
        return False
    better = float(sub.get("proj") or 0)
    return better >= float(starter_proj) * (1 + UPGRADE_SHARE) and better - float(starter_proj) >= UPGRADE_POINTS


def lineup_upgrade(*, week: int, slot: str, name: str, player_id: str, proj: float, sub: Mapping[str, Any]) -> Alert:
    return Alert("lineup", f"swap:{week}:{player_id}", f"Start {sub['name']} over {name}?",
                 f"With today's inactives in, {sub['name']} projects {float(sub['proj']):.1f} to {name}'s {float(proj):.1f} "
                 f"in your {slot_word(slot)} spot.", LINEUP_URL)


def best_sub(slot: str, bench: Iterable[Mapping[str, Any]], fits) -> dict[str, Any] | None:
    """The bench player with the best projection who can play `slot` (already filtered to healthy and not yet played)."""
    options = [b for b in bench if fits(slot, str(b.get("pos") or "")) and float(b.get("proj") or 0) > 0]
    if not options:
        return None
    top = max(options, key=lambda b: float(b.get("proj") or 0))
    return {"name": top["name"], "proj": round(float(top.get("proj") or 0), 1), "player_id": top.get("player_id")}


def parse_deadline(value: str | None, week_kickoff) -> datetime | None:
    """The trade deadline from Settings: an exact time ('2026-11-24 23:59', Eastern unless a zone is given) or
    'week N' (trades lock when week N's first game kicks off; week_kickoff(N) gives that time)."""
    text = str(value or "").strip()
    if not text:
        return None
    if text.lower().startswith("week"):
        try:
            return week_kickoff(int(text.split()[-1]))
        except (ValueError, TypeError):
            return None
    try:
        out = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (out if out.tzinfo else out.replace(tzinfo=ZoneInfo("America/New_York"))).astimezone(timezone.utc)


def due_window(now: datetime, starts_at: datetime, lead: timedelta, ends_at: datetime) -> bool:
    return starts_at - lead <= now < ends_at


@dataclass
class Gate:
    """Why an alert waits or is dropped at delivery time."""
    send: bool
    status: str = ""  # '' (send now / keep waiting), 'off', 'expired', 'limited'


def gate(row: Mapping[str, Any], *, now: datetime, off: set[str], tz: str | None, sent_this_week: int) -> Gate:
    expires = parse_ts(row.get("expires_at"))
    if expires and now >= expires:
        return Gate(False, "expired")
    if row.get("kind") in off:
        return Gate(False, "off")
    if not row.get("urgent") and quiet(now, tz):
        return Gate(False)
    if row.get("kind") not in NOT_LIMITED and not row.get("urgent") and sent_this_week >= WEEKLY_LIMIT:
        return Gate(False, "limited")
    return Gate(True)


def payload(row: Mapping[str, Any]) -> dict[str, Any]:
    """The APNs JSON for one alert."""
    alert: dict[str, Any] = {"body": row.get("body") or ""}
    if row.get("title"):
        alert["title"] = row["title"]
    url = row.get("url") or "/"
    # The app reads the page to open from "body" (where expo-notifications looks for an alert's data) or "url".
    # kind lets Owner activity count which alerts get opened.
    return {"aps": {"alert": alert, "sound": "default"}, "url": url, "kind": row.get("kind"), "body": {"url": url, "kind": row.get("kind")}}


# ---- the outbox -------------------------------------------------------------------------------------

def enqueue(client: Any, alert: Alert, *, league_id: str, user_ids: Iterable[str], not_before: datetime | None = None,
            expires_at: datetime | None = None, seed: bool = False) -> int:
    """Queue one alert for each owner (once per owner and key). seed=True records it as already handled, so the very
    first run in a league doesn't send a burst of old news."""
    now = datetime.now(timezone.utc)
    rows = [{
        "league_id": league_id, "user_id": uid, "kind": alert.kind, "key": alert.key, "title": alert.title,
        "body": alert.body, "url": alert.url, "urgent": alert.urgent,
        "not_before": (not_before or now).isoformat(), "expires_at": expires_at.isoformat() if expires_at else None,
        "status": "seeded" if seed else "queued",
    } for uid in sorted({str(u) for u in user_ids if u})]
    if not rows:
        return 0
    client.table("push_outbox").upsert(rows, on_conflict="user_id,key", ignore_duplicates=True).execute()
    return len(rows)


def deliver(client: Any, push: Any, now: datetime | None = None) -> dict[str, int]:
    """Send every due alert that passes the owner's switches, quiet hours and weekly limit."""
    now = now or datetime.now(timezone.utc)
    counts = {"sent": 0, "held": 0, "off": 0, "expired": 0, "limited": 0, "no_phone": 0, "failed": 0}
    due = (client.table("push_outbox").select("*").eq("status", "queued").lte("not_before", now.isoformat())
           .order("not_before").limit(500).execute().data or [])
    if not due:
        return counts
    users = sorted({r["user_id"] for r in due})
    prefs = {(p["user_id"], p["league_id"]): p for p in
             client.table("push_prefs").select("user_id,league_id,off,tz").in_("user_id", users).execute().data or []}
    tokens: dict[str, list[dict[str, Any]]] = {}
    for t in client.table("push_tokens").select("token,user_id,kind,tz").in_("user_id", users).execute().data or []:
        if (t.get("kind") or "expo") == "apns":
            tokens.setdefault(t["user_id"], []).append(t)
    week_ago = (now - timedelta(days=7)).isoformat()
    sent_rows = (client.table("push_outbox").select("user_id,kind,urgent").eq("status", "sent").gte("sent_at", week_ago)
                 .in_("user_id", users).execute().data or [])
    sent_count: dict[str, int] = {}
    for r in sent_rows:
        if r.get("kind") not in NOT_LIMITED and not r.get("urgent"):
            sent_count[r["user_id"]] = sent_count.get(r["user_id"], 0) + 1

    for row in due:
        uid = row["user_id"]
        pref = prefs.get((uid, row["league_id"])) or {}
        phones = tokens.get(uid, [])
        tz = pref.get("tz") or next((t.get("tz") for t in phones if t.get("tz")), None)
        # Everyone gets every alert (Tommy, 2026-11-09): saved per-owner switches no longer turn any off.
        verdict = gate(row, now=now, off=set(), tz=tz, sent_this_week=sent_count.get(uid, 0))
        if not verdict.send:
            if verdict.status:
                _mark(client, row, verdict.status, now)
                counts[verdict.status] += 1
            else:
                counts["held"] += 1
            continue
        if not phones:
            _mark(client, row, "no_phone", now)
            counts["no_phone"] += 1
            continue
        if not _claim(client, row, now):  # another runner (the VM or the GitHub backup) is sending this one
            continue
        ok = False
        for phone in phones:
            result = push.send_alert(phone["token"], payload(row), urgent=bool(row.get("urgent")))
            if result.ok:
                ok = True
            elif result.gone:
                client.table("push_tokens").delete().eq("token", phone["token"]).execute()
            else:
                print(f"APNS {result.status} {result.reason}", flush=True)
        _mark(client, row, "sent" if ok else "failed", now)
        counts["sent" if ok else "failed"] += 1
        if ok and row.get("kind") not in NOT_LIMITED and not row.get("urgent"):
            sent_count[uid] = sent_count.get(uid, 0) + 1
    return counts


def _claim(client: Any, row: Mapping[str, Any], now: datetime) -> bool:
    """Take the row before sending (stamp sent_at while it is still empty), so two runners never send it twice."""
    got = (client.table("push_outbox").update({"sent_at": now.isoformat()}).eq("id", row["id"]).eq("status", "queued")
           .is_("sent_at", "null").execute().data or [])
    return bool(got)


def _mark(client: Any, row: Mapping[str, Any], status: str, now: datetime) -> None:
    client.table("push_outbox").update({"status": status, "sent_at": now.isoformat()}).eq("id", row["id"]).execute()


# ---- owner settings (server + website) ---------------------------------------------------------------

def settings_view(pref: Mapping[str, Any] | None) -> dict[str, Any]:
    off = set((pref or {}).get("off") or [])
    return {
        "kinds": [{"kind": k, "label": label, "note": KIND_NOTES.get(k, ""), "on": k not in off} for k, label in KINDS.items()],
        "tz": (pref or {}).get("tz") or None,
        "quiet_hours": "11 PM to 8 AM",
        "weekly_limit": WEEKLY_LIMIT,
    }


def clean_off(kinds: Iterable[str]) -> list[str]:
    return sorted({k for k in kinds if k in KINDS})
