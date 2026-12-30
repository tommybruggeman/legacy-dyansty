"""Setting up a league from ESPN (League Setup > ESPN). The Sleeper path is untouched.

1. preview():  read the ESPN league once (public, or private with the two cookies) and show what will be imported.
2. create():   make the league the same way the Sleeper path does (league row + commissioner), then everything a league
               needs to run that the app reads elsewhere: the active season (its source id stands where a Sleeper id
               would), one team per ESPN team (owner names, roster ids), the commissioner's own team, our Settings
               (scoring rules, lineup slots, playoff format, cap) and the cookies for a private league.
3. The contract import is the same pages as Sleeper's. owner_matches() lines the spreadsheet's owner names up with the
   ESPN teams before the commit, and finish() moves the committed contracts into the live contract tables
   (public.bootstrap_legacy_contracts_private), as was done once for the Legacy league.

Every write here uses the service client, after checking the signed-in user is the league's commissioner.
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Mapping

import league_source
from league_source import espn
from league_ai.settings_store import load_settings, save_settings


def _norm(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def preview(espn_league_id: str, season: int, cookies: Mapping[str, str] | None = None) -> dict[str, Any]:
    """What ESPN has for this league, in words the setup page shows. Raises espn.EspnError when ESPN says no."""
    league_id = re.sub(r"\D", "", str(espn_league_id or ""))
    if not league_id:
        raise espn.EspnError(404, "Enter the number from your ESPN league's address (leagueId=...).")
    raw = espn.fetch(league_id, int(season), league_source.BASE_VIEWS, cookies=cookies, get=league_source.get)
    s = raw.get("settings") or {}
    rules, missing = espn.scoring_rules((s.get("scoringSettings") or {}).get("scoringItems") or [])
    positions = espn.roster_positions(((s.get("rosterSettings") or {}).get("lineupSlotCounts")) or {})
    teams = espn.teams(raw)
    pid = league_source.player_id()
    rostered = [e for t in raw.get("teams") or [] for e in ((t.get("roster") or {}).get("entries") or [])]
    unmatched = sum(1 for e in rostered if not pid(e))
    return {
        "espn_league_id": league_id, "season": int(season), "source_id": espn.source_id(league_id, season),
        "name": s.get("name") or "ESPN league", "teams": teams, "roster_positions": positions,
        "scoring": rules, "scoring_missing": missing, "scoring_type": (s.get("scoringSettings") or {}).get("scoringType"),
        "playoffs": espn.playoff_rules(raw), "players": len(rostered), "players_unmatched": unmatched,
        "current_week": int(((raw.get("status") or {}).get("latestScoringPeriod")) or 0),
    }


def create(sb: Any, svc: Any, uid: str, info: Mapping[str, Any], *, name: str, my_roster_id: int | None,
           salary_cap: float | None, cookies: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Make the league from a preview(). sb = the signed-in user's client, svc = service client."""
    source = str(info["source_id"])
    league = (sb.table("leagues").insert({"name": name.strip() or info["name"], "created_by": uid,
                                         "sleeper_league_id": source}).execute().data or [])[0]
    lid = str(league["id"])
    sb.table("league_memberships").insert({"league_id": lid, "user_id": uid, "role": "commissioner"}).execute()

    create_season(svc, lid, int(info["season"]), source)
    rows = [{"league_id": lid, "owner_name": t["owner_name"], "team_name": t["team_name"],
             "sleeper_roster_id": int(t["roster_id"])} for t in info["teams"]]
    teams = svc.table("league_teams").insert(rows).execute().data or []
    mine = next((t for t in teams if my_roster_id is not None and int(t.get("sleeper_roster_id") or -1) == int(my_roster_id)), None)
    if mine:
        svc.table("league_memberships").update({"league_team_id": mine["id"]}).eq("league_id", lid).eq("user_id", uid).execute()

    settings = load_settings(svc, lid)
    settings.scoring_settings = dict(info["scoring"])
    settings.roster_positions = list(info["roster_positions"])
    settings.playoff_week_start = int(info["playoffs"]["playoff_week_start"])
    settings.playoff_teams = int(info["playoffs"]["playoff_teams"])
    settings.playoff_round_weeks = int(info["playoffs"]["playoff_round_weeks"])
    settings.scoring_source = "espn"
    save_settings(svc, settings)
    if salary_cap:
        try:
            svc.table("league_rules").upsert({"league_id": lid, "salary_cap": float(salary_cap)}, on_conflict="league_id").execute()
        except Exception:
            pass  # the cap can still be set in Settings

    clean = {k: v for k, v in (cookies or {}).items() if v}
    if clean:
        svc.table("league_source_credentials").upsert({"source_id": source, "league_id": lid,
                                                       "espn_s2": clean.get("espn_s2"), "swid": clean.get("SWID")},
                                                      on_conflict="source_id").execute()
        league_source.remember_cookies(source, clean)
    return league


def create_season(svc: Any, league_id: str, season: int, source: str) -> None:
    """The new league's first, active season (Sleeper league id or ESPN source id). Refused for a league with seasons."""
    svc.rpc("create_new_league_season_private", {"p_league_id": league_id, "p_season": int(season), "p_source": str(source)}).execute()


def has_live_contracts(svc: Any, league_id: str) -> bool:
    return bool(svc.table("contract_agreements").select("id").eq("league_id", league_id).limit(1).execute().data)


def is_espn_league(svc: Any, league_id: str) -> bool:
    rows = (svc.table("league_seasons").select("sleeper_league_id").eq("league_id", league_id).eq("is_active", True)
            .limit(1).execute().data or [])
    return bool(rows) and espn.is_espn(rows[0].get("sleeper_league_id"))


def owner_matches(spreadsheet_owners: list[str], teams: list[Mapping[str, Any]]) -> dict[str, str | None]:
    """Spreadsheet owner name -> the best ESPN team's owner_name (None when nothing is close). Compares against the
    owner's full name, first name, ESPN display name and team name, so 'Tommy' finds 'Tommy Bruggeman'."""
    out: dict[str, str | None] = {}
    for owner in spreadsheet_owners:
        key = _norm(owner)
        best, score = None, 0.0
        for t in teams:
            names = [t.get("owner_name"), str(t.get("owner_name") or "").split(" ")[0], t.get("owner_display_name"), t.get("team_name")]
            for n in names:
                nn = _norm(n)
                if not nn or not key:
                    continue
                s = 1.0 if nn == key else 0.9 if (nn.startswith(key) or key.startswith(nn)) and min(len(nn), len(key)) >= 3 \
                    else difflib.SequenceMatcher(None, key, nn).ratio()
                if s > score:
                    best, score = t.get("owner_name"), s
        out[owner] = best if score >= 0.6 else None
    return out


def finish(svc: Any, league_id: str) -> dict[str, Any]:
    """Move the committed contracts into the live contract tables. Safe to run again (the function is idempotent)."""
    count = svc.table("contracts").select("id", count="exact").eq("league_id", league_id).execute().count or 0
    if not count:
        return {"source_count": 0}
    return svc.rpc("bootstrap_legacy_contracts_private", {"p_league_id": league_id, "p_expected_source_count": count}).execute().data or {}
