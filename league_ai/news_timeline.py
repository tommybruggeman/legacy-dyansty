"""When an injured player is due back, read from the latest news (coach and beat-reporter timelines). Free, no AI.

ESPN's return date moves slowly and is often a guess, while the news blurb under it says what the team said this week:
"the Rams are looking to bring Adams back for the Christmas Day game in Week 16 rather than Sunday's matchup",
"expected to miss two to four weeks", "won't return until Week 17", "out for the season". This reads those phrases
from the text we already store (nfl_injuries short_comment / long_comment, refreshed from ESPN) and turns them into
the week of his team's game, so the player page, chance to play and the GM can use the newest timeline.

Rules, per clause (the text between two week mentions in one sentence):
  - "out for the season" / "season-ending"                              -> season over
  - "until (at least) Week N" / "after Week N"                          -> not before Week N (N+1 for "after")
  - "Week N" after a no word (rather than, won't, unlikely, ruled out)  -> not Week N
  - "Week N" after a return word (return, back, activate, play, aim)   -> back Week N
  - "Sunday's game" / "this week" etc. work the same, as his next game after the report
  - "miss two to four weeks" / "sidelined 4-6 weeks"                    -> a week range counted from the report date
Weeks already played, and news older than STALE_DAYS, are ignored.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Mapping

STALE_DAYS = 14

NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "eleven": 11, "twelve": 12, "a": 1, "a couple": 2, "several": 3, "a few": 2}
_NUM = r"(\d{1,2}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|a couple|a few|several|a)"

SEASON = re.compile(r"\b(out for the (?:rest of the |remainder of the )?season|season[- ]ending|(?:miss|sit out) the (?:rest|remainder) of the (?:regular )?season|"
                    r"(?:ruled|shut) (?:out|down) for the (?:rest of the |remainder of the )?season|won't play again this season|done for the season)\b", re.I)
WEEK = re.compile(r"\bWeek (\d{1,2})\b", re.I)
NEXT_GAME = re.compile(r"\b(this week(?:end)?|(?:Sunday|Monday|Thursday|Saturday|Friday)(?:'s| night's) (?:game|matchup|contest|tilt|meeting|road game|home game|showdown)|"
                       r"this (?:Sunday|Monday|Thursday|Saturday))\b", re.I)
UNTIL = re.compile(r"\buntil (?:at least |after )?(?:the )?$", re.I)
AFTER = re.compile(r"\b(?:after|following|beyond) (?:the )?$", re.I)
# A "no" from the team (always wins in its clause) and a plain "out" word (loses to a return word that comes after it:
# "sidelined for two games, but his pending return is a positive sign ahead of Sunday's game").
NO = re.compile(r"\b(rather than|instead of|won't|will not|wouldn't|isn't|is not|aren't|not expected|not going to|unlikely|doubtful|ruled out|rule him out|"
                r"non-?committal|not that I'm aware|no chance|not committed|not in line|not be (?:available|ready)|not play|remain out|stay out)\b", re.I)
OUT = re.compile(r"\b(sit(?:ting)? out|(?:will|would|to|could|set to|going to|likely) miss|sidelined for|out for|out against|inactive)\b", re.I)
# A return word aimed at a game: "could return in Week 16", "expected to play Sunday's game", "bring him back for Week 16".
# Plain "back" or "targets" alone are too common in game previews ("heads back home for Week 15", "81 targets into a Week 15 clash").
BACK = re.compile(r"\b(return(?:s|ed|ing)?|(?:be|get|come|coming|bring\w*(?: \w+)?) back|activat\w*|designated to return|debut|"
                  r"(?:expected|on track|set|likely|able|cleared|plans?|planning|hop\w*|aim\w*|target\w*|eye\w*|looking|chance|optimistic|in line|"
                  r"should be (?:able|fine)|will|should|figures) to (?:\w+ )?(?:play|return|suit up|be (?:back|available|active|ready)|go))\b", re.I)
PAST = re.compile(r"\b(?:was|were|had been|didn't|did not|this past|last|missed|sat)\b[^.;]{0,40}$", re.I)  # "inactive for this past Sunday's game"
HEDGE = re.compile(r"\b(danger|risk|could|might|may|if|possibly)\b", re.I)  # "in danger of sitting out Week 15" is not a ruling
IN_GAME = re.compile(r"\b(?:(?:questionable|doubtful|probable|won't|will not|not|unable) to return\b|(?:remainder|rest) of (?:the )?$)", re.I)  # an in-game update, not a timeline
BACK_GAP = 50  # the return phrase must sit this close before the week ("return for the Christmas Day game in Week 16")
MAYBE = re.compile(r"\b(could|might|may|possib\w*|chance|hope\w*|optimis\w*|outside shot)\b", re.I)
AIM = re.compile(r"\b(aim\w*|target\w*|eye\w*|looking to|plan\w*|hop\w*)\b", re.I)
DURATION = re.compile(r"\b(?:miss|sidelined|out|shelved|sideline him|keep him out)\b[^.;]{0,40}?\b" + _NUM + r"(?:\s*(?:to|-|or)\s*" + _NUM + r")?[- ]weeks?\b(?! ago)(?!\s*\d)", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\"'])")


def _near_back(before: str) -> bool:
    hits = list(BACK.finditer(before))
    return bool(hits) and len(before) - hits[-1].end() <= BACK_GAP


def _day(v: Any) -> date | None:
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    s = str(v or "")[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def _num(v: str | None) -> int | None:
    if not v:
        return None
    v = v.lower()
    return int(v) if v.isdigit() else NUMBERS.get(v)


def team_games(games: Iterable[Mapping[str, Any]], team: str | None, code: Any = None) -> list[dict[str, Any]]:
    """His team's games, oldest first: {week, day, opp, home}. code maps a team name to its short code (default: upper)."""
    norm = code or (lambda t: str(t or "").upper())
    t = norm(team)
    out = []
    for g in games or []:
        home, away = norm(g.get("home_team")), norm(g.get("away_team"))
        if not t or t not in (home, away) or g.get("week") is None:
            continue
        out.append({"week": int(g["week"]), "day": _day(g.get("gameday")), "opp": away if t == home else home, "home": t == home})
    return sorted(out, key=lambda g: g["week"])


def _game_after(sched: list[dict[str, Any]], day: date | None) -> dict[str, Any] | None:
    if not day:
        return None
    return next((g for g in sched if g["day"] and g["day"] >= day), None)


def _week_after_days(sched: list[dict[str, Any]], day: date | None, weeks: int) -> int | None:
    """Week of his first game once `weeks` weeks have passed since the report."""
    if not day:
        return None
    g = _game_after(sched, day + timedelta(days=7 * weeks))
    return g["week"] if g else None


def read(short_comment: Any, long_comment: Any, reported_at: Any, games: Iterable[Mapping[str, Any]], team: str | None,
         today: Any = None, code: Any = None) -> dict[str, Any] | None:
    """The newest return timeline in the news, or None when the news gives none (or is stale).

    {kind: 'season' | 'back' | 'not_before' | 'range', week, weeks [lo, hi], not_weeks, label, sure: 'expected'|'aiming'|'possible',
     game {week, date, opp, home}, quote, as_of}
    """
    reported = _day(reported_at)
    today = _day(today) or date.today()
    if reported and (today - reported).days > STALE_DAYS:
        return None
    sched = team_games(games, team, code)
    done_before = _game_after(sched, today)
    current = done_before["week"] if done_before else None
    # "Sunday's game" in a note is his next game after the day it was written (a game that day is already being played).
    next_after_report = _game_after(sched, (reported or today) + timedelta(days=1))
    texts = [str(t).strip() for t in (short_comment, long_comment) if t and str(t).strip()]
    if not texts:
        return None
    # The short note is the newest; the long write-up adds context. Read both, short first.
    sentences = [s for t in texts for s in SENTENCE.split(t)]

    for s in sentences:
        m = SEASON.search(s)
        if m:
            return _out({"kind": "season", "label": "Out for the season", "quote": s.strip()}, reported)

    if not sched:
        return None  # without his team's schedule a week can't be checked against what's already been played
    yes: dict[int, dict[str, Any]] = {}
    no_quote: dict[int, str] = {}
    no: set[int] = set()
    floor: int | None = None
    for s in sentences:
        mentions = [(m.start(), m.end(), int(m.group(1))) for m in WEEK.finditer(s)]
        if next_after_report:
            mentions += [(m.start(), m.end(), next_after_report["week"]) for m in NEXT_GAME.finditer(s)]
        mentions.sort()
        prev_end = 0
        for start, end, wk in mentions:
            before = s[prev_end:start]
            prev_end = end
            if UNTIL.search(before):
                floor = max(floor or 0, wk)
                continue
            if AFTER.search(before):
                floor = max(floor or 0, wk + 1)
                continue
            if IN_GAME.search(before) or PAST.search(before):
                continue
            outs, backs = list(OUT.finditer(before)), list(BACK.finditer(before))
            hedged = bool(outs) and bool(HEDGE.search(before[max(0, outs[-1].start() - 30):outs[-1].start()]))
            if NO.search(before) or (outs and not hedged and not (backs and backs[-1].start() > outs[-1].start() and _near_back(before))):
                no.add(wk)
                no_quote.setdefault(wk, s.strip())
            elif _near_back(before):
                sure = "aiming" if AIM.search(before) else "possible" if MAYBE.search(before) else "expected"
                yes.setdefault(wk, {"sure": sure, "quote": s.strip()})

    live = (lambda w: current is None or w >= current)
    targets = sorted(w for w in yes if w not in no and live(w) and (floor is None or w >= floor))
    if targets:
        wk = targets[0]
        sure = yes[wk]["sure"]
        label = {"aiming": "Aiming for", "possible": "Could return", "expected": "Expected back"}[sure] + f" Week {wk}"
        return _out({"kind": "back", "week": wk, "sure": sure, "label": label, "not_weeks": sorted(w for w in no if live(w) and w < wk),
                     "game": _game(sched, wk), "quote": yes[wk]["quote"]}, reported)

    for s in sentences:
        m = DURATION.search(s)
        if m:
            lo, hi = _num(m.group(1)), _num(m.group(2))
            if not lo:
                continue
            a, b = _week_after_days(sched, reported, lo), _week_after_days(sched, reported, hi or lo)
            if a and (b is None or live(b)):
                weeks = [max(a, current or a), max(b or a, current or a)]
                label = f"Back around Week {weeks[0]}" if weeks[0] == weeks[1] else f"Back Week {weeks[0]}-{weeks[1]}"
                if b is None:
                    label = f"Back Week {weeks[0]} or later"
                return _out({"kind": "range", "weeks": weeks, "week": weeks[0], "label": label, "game": _game(sched, weeks[0]),
                             "quote": s.strip()}, reported)

    blocked = sorted(w for w in no if live(w))
    if floor and live(floor):
        blocked.append(floor - 1)
    if blocked:
        wk = max(blocked) + 1
        g = next((x for x in sched if x["week"] >= wk), None)
        if g is None:
            return _out({"kind": "season", "label": "Not back this season", "quote": None}, reported)
        return _out({"kind": "not_before", "week": g["week"], "label": f"Not before Week {g['week']}", "not_weeks": [w for w in sorted(no) if live(w)],
                     "game": _game(sched, g["week"]), "quote": no_quote.get(max(blocked)) if blocked else None}, reported)
    return None


def _game(sched: list[dict[str, Any]], week: int) -> dict[str, Any] | None:
    g = next((x for x in sched if x["week"] == week), None)
    if not g:
        return None
    return {"week": week, "date": g["day"].isoformat() if g["day"] else None, "opp": g["opp"], "home": g["home"]}


def _out(d: dict[str, Any], reported: date | None) -> dict[str, Any]:
    d["as_of"] = reported.isoformat() if reported else None
    d["source"] = "ESPN news"
    return {k: v for k, v in d.items() if v not in (None, [])}


HEALTHY = {"", "active", "healthy", "none", "na", "n/a"}


def is_hurt(*statuses: Any) -> bool:
    """Only read timelines for players listed with an injury: ESPN's table also carries game-preview notes for healthy players."""
    return any(str(x or "").strip().lower() not in HEALTHY for x in statuses)


def return_date(news: Mapping[str, Any] | None) -> str | None:
    """The date the news points to (his first game back), for chance-to-play; far ahead for season over."""
    if not news:
        return None
    if news.get("kind") == "season":
        return "2099-01-01"
    return ((news.get("game") or {}).get("date")) or None
