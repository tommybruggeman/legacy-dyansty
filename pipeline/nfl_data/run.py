"""CLI entry point for the nightly NFL data sync.

    python -m pipeline.nfl_data.run                 # everything, current + 3 prior seasons of stats
    python -m pipeline.nfl_data.run --only players  # one loader
    python -m pipeline.nfl_data.run --seasons 2026  # stats for given seasons only
    python -m pipeline.nfl_data.run --only stats,games  # several loaders
    python -m pipeline.nfl_data.run --game-night    # stats + scores, current season only (game-night refresh)
    python -m pipeline.nfl_data.run --practice      # this week's practice reports (injuries + practice days, current season)
    NFL_PRACTICE_STATE=/var/lib/x python -m pipeline.nfl_data.run --practice  # same, but skips when neither report changed (VM, every 10 min)
    python -m pipeline.nfl_data.run --only rosters  # hourly: NFL team moves (trades, signings) from ESPN's rosters
"""
from __future__ import annotations

import argparse
import sys
import traceback
from datetime import date
from typing import Any

from pipeline.nfl_data.common import fetch_json, fetch_text, fetch_text_meta, log_run, now_iso, service_client, upsert_rows
from pipeline.nfl_data.crosswalk import CROSSWALK_URL, Crosswalk
from pipeline.nfl_data import espn_rosters
from pipeline.nfl_data.games import GAMES_URL, read_csv as read_games_csv, transform_games
from pipeline.nfl_data.injury_history import build_episodes, build_play_rates
from pipeline.nfl_data.injuries import ESPN_INJURIES_URLS, NFLVERSE_INJURIES_URL, read_csv as read_injuries_csv, transform_espn, transform_nflverse
from pipeline.nfl_data import practice_days
from pipeline.nfl_data.market_values import PICKS_URL, VALUES_URL, read_csv as read_values_csv, transform_picks, transform_values
from pipeline.nfl_data.nflverse_stats import SNAPS_URL, STATS_URL, read_csv as read_stats_csv, transform_stats
from pipeline.nfl_data.sleeper_players import INJURY_DETAIL_COLUMNS, SLEEPER_PLAYERS_URL, transform_players
from pipeline.nfl_data.prospects import build_prospects, fetch_recruits
from pipeline.nfl_data.prospects_free import fetch_free_inputs
from pipeline.nfl_data.situational import FTN_URL, PARTICIPATION_URL, PBP_URL, read_ftn, read_participation, read_pbp, transform_splits


# Rows the stats and injury loaders already downloaded, reused by the injury history loader in the same run.
_RUN_ROWS: dict[str, list[dict[str, Any]]] = {}


def current_nfl_season(today: date | None = None) -> int:
    today = today or date.today()
    return today.year if today.month >= 8 else today.year - 1


def default_seasons(today: date | None = None) -> list[int]:
    cur = current_nfl_season(today)
    return [cur - 3, cur - 2, cur - 1, cur]


def _run(client: Any, name: str, fn) -> bool:
    started = now_iso()
    print(f"[nfl_data] {name}: start", flush=True)
    try:
        written = fn()
        log_run(client, name, started_at=started, rows_written=written, ok=True)
        print(f"[nfl_data] {name}: wrote {written} rows", flush=True)
        return True
    except Exception as exc:
        detail = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()[-1500:]}"
        log_run(client, name, started_at=started, rows_written=0, ok=False, detail=detail)
        print(f"[nfl_data] {name}: FAILED {type(exc).__name__}: {exc}", flush=True)
        return False


def load_crosswalk() -> Crosswalk:
    return Crosswalk.from_csv(fetch_text(CROSSWALK_URL))


def sync_players(client: Any, crosswalk: Crosswalk) -> int:
    players = fetch_json(SLEEPER_PLAYERS_URL, timeout=180)
    rows = transform_players(players, crosswalk)
    from api import player_status
    if player_status.in_use(client):  # our own status (ESPN report, every 5 min on the VM) owns these columns now
        rows = [{k: v for k, v in r.items() if k not in player_status.OWN_COLUMNS} for r in rows]
    moves: list[dict[str, Any]] = []
    try:
        recent = espn_rosters.recent_moves(client)
        if recent is not None:  # moves table exists: log Sleeper's moves, don't undo newer ESPN ones
            moves = espn_rosters.sleeper_changes(espn_rosters.current_players(client), rows, recent)
    except Exception as exc:  # move logging must never block the player load
        print(f"[nfl_data] players: move check skipped ({type(exc).__name__}: {exc})", flush=True)
    try:
        written = upsert_rows(client, "nfl_players", rows, on_conflict="sleeper_id")
        if moves:
            espn_rosters.save_moves(client, moves)
            print(f"[nfl_data] players: {len(moves)} team moves from Sleeper", flush=True)
        return written
    except Exception as exc:
        if not any(c in str(exc) for c in INJURY_DETAIL_COLUMNS):
            raise
        print("[nfl_data] players: injury detail columns missing (run migration 20261128); loading without them", flush=True)
        return upsert_rows(client, "nfl_players", [{k: v for k, v in r.items() if k not in INJURY_DETAIL_COLUMNS} for r in rows], on_conflict="sleeper_id")


def sync_rosters(client: Any, crosswalk: Crosswalk) -> int:
    """NFL team moves from ESPN's 32 rosters (hourly). Updates nfl_players.team and logs each move."""
    players, teams = espn_rosters.fetch_espn_players(fetch_json)
    if teams < 28:
        raise RuntimeError(f"only {teams} ESPN rosters loaded; not applying team changes")
    current = espn_rosters.current_players(client)
    espn_team = espn_rosters.espn_teams_by_sleeper(players, current, crosswalk)
    updates, moves = espn_rosters.espn_changes(current, espn_team)
    if len(updates) > 150:  # a mass change means a feed problem, not a trade wave
        raise RuntimeError(f"{len(updates)} team changes at once looks wrong; not applying")
    espn_rosters.apply_updates(client, updates)
    espn_rosters.save_moves(client, moves)
    print(f"[nfl_data] rosters: {teams} teams, {len(espn_team)} players matched, {len(updates)} team changes", flush=True)
    for m in moves[:40]:
        print(f"[nfl_data] rosters: {m['position']} {m['from_team']} -> {m['to_team']}", flush=True)  # no names: public logs
    return len(updates)


def sync_stats(client: Any, crosswalk: Crosswalk, seasons: list[int]) -> int:
    total = 0
    for season in seasons:
        try:
            stats = read_stats_csv(fetch_text(STATS_URL.format(season=season), timeout=300))
        except Exception as exc:
            print(f"[nfl_data] stats {season}: unavailable ({type(exc).__name__})", flush=True)
            continue
        try:
            snaps = read_stats_csv(fetch_text(SNAPS_URL.format(season=season), timeout=300))
        except Exception as exc:
            print(f"[nfl_data] snaps {season}: unavailable ({type(exc).__name__}); loading stats without snap share", flush=True)
            snaps = None
        rows = transform_stats(stats, snaps, crosswalk)
        _RUN_ROWS.setdefault("stats", []).extend(rows)
        total += upsert_rows(client, "nfl_player_stats", rows, on_conflict="gsis_id,season,week,season_type")
        print(f"[nfl_data] stats {season}: {len(rows)} rows", flush=True)
    return total


def sync_values(client: Any, crosswalk: Crosswalk) -> int:
    values = read_values_csv(fetch_text(VALUES_URL))
    written = upsert_rows(client, "nfl_market_values", transform_values(values, crosswalk), on_conflict="fantasypros_id,scrape_date")
    try:
        picks = read_values_csv(fetch_text(PICKS_URL))
        written += upsert_rows(client, "nfl_pick_values", transform_picks(picks), on_conflict="pick_label,scrape_date")
    except Exception as exc:
        print(f"[nfl_data] pick values unavailable ({type(exc).__name__})", flush=True)
    return written


def sync_injuries(client: Any, crosswalk: Crosswalk, seasons: list[int]) -> int:
    written = 0
    try:
        payload = (_RUN_ROWS.get("espn_prefetched") or [None])[0]
        last_exc: Exception | None = None
        for url in ([] if payload is not None else ESPN_INJURIES_URLS):
            try:
                payload = fetch_json(url, timeout=60)
                break
            except Exception as exc:  # try the next host
                last_exc = exc
        if payload is None:
            raise last_exc or RuntimeError("no ESPN host reachable")
        _RUN_ROWS["espn_payload"] = [payload]
        rows = transform_espn(payload, crosswalk)
        client.table("nfl_injuries").delete().neq("espn_id", "").execute()  # current report replaces the old one
        written += upsert_rows(client, "nfl_injuries", rows, on_conflict="espn_id")
        print(f"[nfl_data] espn injuries: {len(rows)} rows", flush=True)
    except Exception as exc:
        print(f"[nfl_data] espn injuries unavailable ({type(exc).__name__}: {exc})", flush=True)
    for season in seasons:
        try:
            pre = next((x for x in _RUN_ROWS.get("nflverse_prefetched", []) if x["season"] == season), None)
            text, headers = (pre["text"], pre["headers"]) if pre else fetch_text_meta(NFLVERSE_INJURIES_URL.format(season=season), timeout=120)
            frame = read_injuries_csv(text)
        except Exception as exc:
            print(f"[nfl_data] practice reports {season}: unavailable ({type(exc).__name__})", flush=True)
            continue
        _RUN_ROWS.setdefault("injuries", []).extend(frame.to_dict("records"))
        _RUN_ROWS.setdefault("nflverse_built", []).append({"season": season, "last_modified": headers.get("Last-Modified") or headers.get("last-modified")})
        rows = transform_nflverse(frame, crosswalk)
        written += upsert_rows(client, "nfl_practice_reports", rows, on_conflict="gsis_id,season,week")
        print(f"[nfl_data] practice reports {season}: {len(rows)} rows", flush=True)
    return written


def sync_practice_days(client: Any, crosswalk: Crosswalk, season: int) -> int:
    """This week's practice line for every report day (nfl_practice_days), from the official report via nflverse and ESPN's notes.

    Reuses what the injuries loader downloaded in this run; fetches it itself when run alone.
    """
    games = client.table("nfl_games").select("season, week, gameday, home_team, away_team").eq("season", season).limit(400).execute().data or []
    schedule = practice_days.upcoming_games(games, season)
    if not schedule:
        print(f"[nfl_data] practice days: no {season} schedule loaded", flush=True)
        return 0
    rows: list[dict[str, Any]] = []
    records = [r for r in _RUN_ROWS.get("injuries", []) if str(r.get("season")) == str(season)]
    built = next((b["last_modified"] for b in _RUN_ROWS.get("nflverse_built", []) if b["season"] == season), None)
    if not records:
        try:
            pre = next((x for x in _RUN_ROWS.get("nflverse_prefetched", []) if x["season"] == season), None)
            text, headers = (pre["text"], pre["headers"]) if pre else fetch_text_meta(NFLVERSE_INJURIES_URL.format(season=season), timeout=120)
            records = read_injuries_csv(text).to_dict("records")
            built = headers.get("Last-Modified") or headers.get("last-modified")
        except Exception as exc:
            print(f"[nfl_data] practice days: official report unavailable ({type(exc).__name__})", flush=True)
    built_at = practice_days.parse_http_date(built)
    if records and built_at:
        official = practice_days.from_nflverse(records, crosswalk, schedule, season, built_at)
        rows += official
        print(f"[nfl_data] practice days: official report for {practice_days.report_day(built_at)} (file rebuilt {built}): {len(official)} players", flush=True)
    payload = (_RUN_ROWS.get("espn_payload") or _RUN_ROWS.get("espn_prefetched") or [None])[0]
    if payload is None:
        for url in ESPN_INJURIES_URLS:
            try:
                payload = fetch_json(url, timeout=60)
                break
            except Exception:
                continue
    if payload:
        news = practice_days.from_espn(payload, crosswalk, schedule, season)
        rows += news
        print(f"[nfl_data] practice days: ESPN notes: {len(news)} practice lines", flush=True)
    try:
        return upsert_rows(client, "nfl_practice_days", rows, on_conflict="gsis_id,season,week,practice_date,source")
    except Exception as exc:
        if "nfl_practice_days" in str(exc) and ("PGRST205" in str(exc) or "does not exist" in str(exc) or "schema cache" in str(exc)):
            print("[nfl_data] practice days skipped: run migration 20261218_practice_days.sql first", flush=True)
            return 0
        raise


def sync_injury_history(client: Any, crosswalk: Crosswalk, seasons: list[int]) -> int:
    """Past absences and return performance (nfl_injury_episodes) and chance to play by report status (nfl_injury_play_rates).

    Reuses what the stats and injury loaders downloaded in this run; fetches them itself when run alone.
    """
    stats, injuries = _RUN_ROWS.get("stats"), _RUN_ROWS.get("injuries")
    if not stats:
        stats = []
        for season in seasons:
            try:
                frame = read_stats_csv(fetch_text(STATS_URL.format(season=season), timeout=300))
                try:
                    snaps = read_stats_csv(fetch_text(SNAPS_URL.format(season=season), timeout=300))
                except Exception:
                    snaps = None
                stats.extend(transform_stats(frame, snaps, crosswalk))
            except Exception as exc:
                print(f"[nfl_data] injury history: stats {season} unavailable ({type(exc).__name__})", flush=True)
    if not injuries:
        injuries = []
        for season in seasons:
            try:
                injuries.extend(read_injuries_csv(fetch_text(NFLVERSE_INJURIES_URL.format(season=season), timeout=120)).to_dict("records"))
            except Exception as exc:
                print(f"[nfl_data] injury history: reports {season} unavailable ({type(exc).__name__})", flush=True)
    if not stats or not injuries:
        return 0
    episodes = build_episodes(stats, injuries, current_season=max(seasons))
    rates = build_play_rates(stats, injuries)
    try:
        written = upsert_rows(client, "nfl_injury_episodes", episodes, on_conflict="gsis_id,last_game_season,last_game_week")
        written += upsert_rows(client, "nfl_injury_play_rates", rates, on_conflict="scope,game_status,practice")
    except Exception as exc:
        if "nfl_injury" in str(exc) and ("PGRST205" in str(exc) or "does not exist" in str(exc) or "schema cache" in str(exc)):
            print("[nfl_data] injury history skipped: run migration 20261128_injury_returns_and_roles.sql first", flush=True)
            return 0
        raise
    print(f"[nfl_data] injury history: {len(episodes)} absences, {len(rates)} play-rate rows", flush=True)
    return written


def sync_games(client: Any, seasons: list[int]) -> int:
    rows = transform_games(read_games_csv(fetch_text(GAMES_URL, timeout=120)), seasons)
    try:
        return upsert_rows(client, "nfl_games", rows, on_conflict="game_id")
    except Exception as exc:
        if "nfl_games" in str(exc) and ("PGRST205" in str(exc) or "does not exist" in str(exc) or "schema cache" in str(exc)):
            print("[nfl_data] games skipped: nfl_games table not created yet (run migration 20261124_league_ai_learning.sql)", flush=True)
            return 0
        raise


def sync_situational(client: Any, seasons: list[int], crosswalk: Crosswalk | None = None) -> int:
    """Blitz / pressure / box-count splits for this season and last (FTN charting exists from 2022)."""
    import requests

    from pipeline.nfl_data.common import HEADERS

    positions: dict[str, str] = {}
    if crosswalk is not None and "gsis_id" in crosswalk.frame.columns:
        for g, pos in zip(crosswalk.frame["gsis_id"], crosswalk.frame["position"]):
            if isinstance(g, str) and isinstance(pos, str):
                positions[g] = pos.upper()
    written = 0
    for season in [s for s in seasons[-2:] if s >= 2022]:
        try:
            pbp_resp = requests.get(PBP_URL.format(season=season), timeout=180, headers=HEADERS)
            pbp_resp.raise_for_status()
            try:
                participation = read_participation(fetch_text(PARTICIPATION_URL.format(season=season), timeout=180))
            except Exception:
                participation = None  # coverage charting is published after the season; current season usually has none yet
            rows = transform_splits(read_pbp(pbp_resp.content), read_ftn(fetch_text(FTN_URL.format(season=season), timeout=120)), season,
                                    positions=positions, participation=participation)
        except Exception as exc:
            print(f"[nfl_data] situational {season}: unavailable ({type(exc).__name__}: {exc})", flush=True)
            continue
        try:
            written += upsert_rows(client, "nfl_situational_splits", rows, on_conflict="season,kind,key")
        except Exception as exc:
            if "nfl_situational_splits" in str(exc) and ("PGRST205" in str(exc) or "does not exist" in str(exc) or "schema cache" in str(exc)):
                print("[nfl_data] situational skipped: run migration 20261127_nfl_situational_splits.sql first", flush=True)
                return written
            raise
        print(f"[nfl_data] situational {season}: {len(rows)} rows", flush=True)
    return written


def sync_prospects(client: Any, crosswalk: Crosswalk, seasons: list[int]) -> int:
    import os

    keyed = bool(os.environ.get("CFBD_API_KEY", "").strip())
    if not keyed:
        print("[nfl_data] prospects: no CFBD_API_KEY, so no recruiting classes (eligibility falls back to roster class)", flush=True)
    written = 0
    for season in seasons[-3:]:  # current college season and two prior: enough for the next two rookie classes
        # Stats always come from the free cfbfastR-data files; the CFBD key only adds recruiting classes (high-school
        # year -> draft eligibility, plus stars and rating). If CFBD is down, the load still runs without them.
        inputs = fetch_free_inputs(season)
        if keyed:
            inputs["recruits"] = fetch_recruits(list(range(season - 5, season + 1)))
        rows = build_prospects(season, crosswalk=crosswalk, source="cfbfastr+cfbd" if keyed else "cfbfastr", **inputs)
        written += upsert_rows(client, "nfl_prospects", rows, on_conflict="cfbd_athlete_id,season")
        print(f"[nfl_data] prospects {season}: {len(rows)} rows", flush=True)
    return written


LOADERS = ("players", "rosters", "stats", "games", "values", "injuries", "practice", "injury_history", "prospects", "situational")


def practice_sources_unchanged(state_path: str, season: int) -> tuple[bool, str]:
    """Fetch ESPN's injury report and the official report file once, keep them for this run, and say whether either
    changed since the last run that wrote them (fingerprints in ``state_path``). Lets the VM check every few minutes
    and only write when there is something new. Returns (unchanged, fingerprint)."""
    import hashlib
    import json

    payload = None
    for url in ESPN_INJURIES_URLS:
        try:
            payload = fetch_json(url, timeout=60)
            break
        except Exception:
            continue
    if payload is not None:
        _RUN_ROWS["espn_prefetched"] = [payload]
    built = None
    try:
        text, headers = fetch_text_meta(NFLVERSE_INJURIES_URL.format(season=season), timeout=120)
        _RUN_ROWS["nflverse_prefetched"] = [{"season": season, "text": text, "headers": headers}]
        built = headers.get("Last-Modified") or headers.get("last-modified") or hashlib.sha256(text.encode()).hexdigest()
    except Exception:
        pass
    espn = hashlib.sha256(json.dumps((payload or {}).get("injuries") or [], sort_keys=True).encode()).hexdigest() if payload else None
    fingerprint = f"{espn}|{built}"
    try:
        with open(state_path) as fh:
            previous = fh.read().strip()
    except OSError:
        previous = ""
    if payload is None or built is None:  # a source didn't answer: run anyway with what we have
        return False, ""
    return previous == fingerprint, fingerprint


def _loaders(value: str) -> set[str]:
    names = {v.strip() for v in value.split(",") if v.strip()}
    bad = names - set(LOADERS)
    if bad or not names:
        raise argparse.ArgumentTypeError(f"unknown loader(s): {', '.join(sorted(bad)) or value!r}; pick from {', '.join(LOADERS)}")
    return names


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", type=_loaders, default=None,
                        help="one loader or a comma list: " + ",".join(LOADERS))
    parser.add_argument("--seasons", nargs="*", type=int, default=None)
    parser.add_argument("--game-night", action="store_true",
                        help="quick refresh after games finish: stats and scores for the current season only")
    parser.add_argument("--practice", action="store_true",
                        help="quick refresh during practice days: injury reports and day-by-day practice for the current season only")
    args = parser.parse_args(argv)
    if args.practice:
        args.only = args.only or {"injuries", "practice"}
        args.seasons = args.seasons or [current_nfl_season()]
    if args.game_night:
        args.only = args.only or {"stats", "games"}
        args.seasons = args.seasons or [current_nfl_season()]

    import os

    state_path = os.environ.get("NFL_PRACTICE_STATE", "").strip() if args.practice else ""
    fingerprint = ""
    if state_path:  # the VM's frequent check: skip quietly when neither report changed
        unchanged, fingerprint = practice_sources_unchanged(state_path, current_nfl_season())
        if unchanged:
            print("[nfl_data] practice: no new report lines since the last check", flush=True)
            return 0

    client = service_client()
    crosswalk = load_crosswalk()
    print(f"[nfl_data] crosswalk: {len(crosswalk.frame)} players", flush=True)
    seasons = args.seasons or default_seasons()
    picked = lambda name: args.only is None or name in args.only  # noqa: E731

    ok = True
    if picked("players"):
        ok &= _run(client, "sleeper_players", lambda: sync_players(client, crosswalk))
    if picked("rosters"):  # after players, so ESPN's same-day moves win over Sleeper's daily file
        ok &= _run(client, "espn_rosters", lambda: sync_rosters(client, crosswalk))
    if picked("stats"):
        ok &= _run(client, "nflverse_stats", lambda: sync_stats(client, crosswalk, seasons))
    if picked("games"):
        ok &= _run(client, "nflverse_games", lambda: sync_games(client, seasons))
    if picked("values"):
        ok &= _run(client, "dynastyprocess_values", lambda: sync_values(client, crosswalk))
    if picked("injuries"):
        ok &= _run(client, "injuries", lambda: sync_injuries(client, crosswalk, seasons))
    if picked("practice"):
        ok &= _run(client, "practice_days", lambda: sync_practice_days(client, crosswalk, current_nfl_season()))
    if picked("injury_history"):
        ok &= _run(client, "injury_history", lambda: sync_injury_history(client, crosswalk, seasons))
    if picked("situational"):
        ok &= _run(client, "situational_splits", lambda: sync_situational(client, seasons, crosswalk))
    if picked("prospects"):
        ok &= _run(client, "cfbd_prospects", lambda: sync_prospects(client, crosswalk, seasons))
    if ok and state_path and fingerprint:
        try:
            with open(state_path, "w") as fh:
                fh.write(fingerprint)
        except OSError:
            pass
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
