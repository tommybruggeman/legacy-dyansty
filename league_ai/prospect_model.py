"""Legacy prospect score: our own model of which college prospects become fantasy starters, fit on past rookie classes.

    python -m league_ai.prospect_model --study        # backtest on draft classes 2016-2024, print results + weights
    python -m league_ai.prospect_model --study --data /tmp/cfb --nfl /tmp/nfl   # same, from local copies of the files

What it learns from (all free public files, no keys):
- college: cfbfastR-data play-level stats and rosters for each prospect's final college season (the same feed as
  nfl_prospects), turned into rate and share stats: yards per attempt, TD and INT rate, share of his team's receiving
  or rushing yards (the "dominator"), per-game production, level of play, class year, height and weight;
- draft capital: nflverse draft_picks (the NFL pick he went at; before the draft the mock-draft slot stands in for it);
- outcome: nflverse weekly stats scored in our league's default scoring, as points above a superflex replacement
  level over his first three NFL seasons (league_ai.draft_study.outcome).

For each position it fits a small ridge regression on log(1 + points above replacement) and grades it class by class
(leave one class out), against draft slot alone. The fitted weights are written to league_ai/prospect_weights.json and
used by league_ai.prospect_rankings each week (no AI, no cost): a college grade for every candidate, and the order of
players within each position on the board.

Backtest, draft classes 2016-2024 (655 drafted players; Spearman of predicted vs real points, mean across 9 classes,
each class predicted by a model fit on the other 8):
QB  draft slot .475 -> college + slot .595  (QB rushing per game and YPA, adjusted for level of play, add real signal)
RB  draft slot .561 -> college + youth + slot ~.59  (scrimmage yards, catches, TDs per game; younger is better)
WR  draft slot .495 -> college + youth + slot ~.50  (one season's target share adds nothing; youth a little)
TE  draft slot .501 -> college + slot .505  (no real gain)
Tested and left out: recruiting stars/rating ("prestige") add nothing once draft slot is known; size, class year, level
dummies and career breakout age overfit. Ranking every position together by predicted points did no better than plain
draft slot, so the weekly board orders by our consensus mock slot and uses this model only within a position.
"""
from __future__ import annotations

import argparse
import io
import json
import math
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from league_ai import draft_study as ds
from pipeline.nfl_data.prospects_free import (
    DRAFT_URL,
    PLAY_COLS,
    ROSTER_URL,
    STATS_URL,
    _id,
    one_row_per_player,
    season_totals,
)

POSITIONS = ("QB", "RB", "WR", "TE")
POWER = {"SEC", "Big Ten", "Big 12", "ACC", "Pac-12", "FBS Independents"}
GROUP_OF_FIVE = {"American Athletic", "Sun Belt", "Mid-American", "Mountain West", "Conference USA"}
FIRST_CLASS, LAST_CLASS = 2016, 2024
TEAMS = 10
WEIGHTS_PATH = Path(__file__).with_name("prospect_weights.json")
RIDGE = 10.0

# College features per position (all known in December of the prospect's final season). "_adj" = multiplied by the
# level-of-play weight (power 1.0, group of five 0.8, FCS and below 0.55). Kept small on purpose: with ~100-270 drafted
# players per position, a long list overfits (level dummies, height and class flipped sign between classes).
LEVEL_WEIGHT = {"power": 1.0, "g5": 0.8, "other": 0.55}
FEATURES = {
    "QB": ["rush_ypg_adj", "ypa_adj"],                    # rushing QBs win in fantasy; YPA vs the level he played
    "RB": ["scrim_ypg_adj", "rec_pg", "td_pg_adj", "yrs_hs"],   # yrs_hs: years from high school to the draft (younger wins)
    "WR": ["rec_share", "rec_ypg_adj", "yrs_hs"],
    "TE": ["rec_share", "rec_ypg_adj"],
}
DRAFT = "draft_capital"     # -log(pick): the NFL pick, or the mock-draft slot before the draft
SETS = {"draft slot only": lambda pos: [DRAFT], "college only": lambda pos: FEATURES[pos],
        "college + draft slot": lambda pos: FEATURES[pos] + [DRAFT]}
NO_MOCK_PICK = 150          # a prospect no mock draft has yet is treated as a day-3 pick


def norm_name(name: Any) -> str:
    import re

    s = str(name or "").lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def draft_capital(pick: float | None) -> float:
    """-log(pick); undrafted (or unknown) counts as pick 300."""
    return -math.log(pick if pick and pick > 0 else 300.0)


# ---- college features --------------------------------------------------------------------------------

def college_features(plays: pd.DataFrame, roster: pd.DataFrame) -> pd.DataFrame:
    """One row per QB/RB/WR/TE for one college season: rate and share stats plus size, class and level of play."""
    tot = season_totals(plays)
    roster = roster.assign(athlete_id=_id(roster.athlete_id))
    one = one_row_per_player(tot, dict(zip(roster.athlete_id, roster.team)))
    # games per player: any play he touched (target, carry, throw)
    touch = pd.concat([
        pd.DataFrame({"pid": _id(plays[c]), "game_id": plays.game_id})
        for c in ("target_player_id", "rush_player_id", "completion_player_id", "incompletion_player_id")
    ]).dropna().drop_duplicates()
    gp = touch.groupby("pid").game_id.nunique()
    team = tot.groupby("team").agg(t_rec_yds=("rec_yds", "sum"), t_rush_yds=("rush_yds", "sum"), t_rec_td=("rec_td", "sum"),
                                   t_pass_att=("pass_att", "sum"))
    r = one.merge(team, left_on="team", right_index=True, how="left")
    info = roster[["athlete_id", "first_name", "last_name", "position", "year", "height", "weight"]].drop_duplicates("athlete_id")
    r = r.merge(info, left_on="pid", right_on="athlete_id", how="inner")
    r = r[r.position.isin(POSITIONS)].copy()
    r["name"] = (r.first_name.fillna("") + " " + r.last_name.fillna("")).str.strip()
    r["games"] = r.pid.map(gp).fillna(1).clip(lower=1)
    conf = r.conference.fillna("")
    r["power"] = conf.isin(POWER).astype(float)
    r["g5"] = conf.isin(GROUP_OF_FIVE).astype(float)
    r["class_year"] = pd.to_numeric(r.year, errors="coerce").fillna(3).clip(1, 5)
    r["height"] = pd.to_numeric(r.height, errors="coerce")
    r["weight"] = pd.to_numeric(r.weight, errors="coerce")
    att = r.pass_att.clip(lower=1)
    r["ypa"] = r.pass_yds / att
    r["td_rate"] = r.pass_td / att
    r["int_rate"] = r.pass_int / att
    r["pass_ypg"] = r.pass_yds / r.games
    r["rush_ypg"] = r.rush_yds / r.games
    r["comp_share"] = r.pass_att / r.t_pass_att.clip(lower=1)
    r["ypc"] = r.rush_yds / r.rush_att.clip(lower=1)
    r["scrim_ypg"] = (r.rush_yds + r.rec_yds) / r.games
    r["rush_share"] = r.rush_yds / r.t_rush_yds.clip(lower=1)
    r["rec_share"] = r.rec_yds / r.t_rec_yds.clip(lower=1)
    r["td_pg"] = (r.rush_td + r.rec_td) / r.games
    r["rec_pg"] = r.receptions / r.games
    r["rec_ypg"] = r.rec_yds / r.games
    r["ypr"] = r.rec_yds / r.receptions.clip(lower=1)
    r["td_share"] = r.rec_td / r.t_rec_td.clip(lower=1)
    lw = np.where(r.power == 1, LEVEL_WEIGHT["power"], np.where(r.g5 == 1, LEVEL_WEIGHT["g5"], LEVEL_WEIGHT["other"]))
    for c in ("ypa", "rush_ypg", "scrim_ypg", "td_pg", "rec_ypg"):
        r[c + "_adj"] = r[c] * lw
    keep = ["pid", "name", "position", "team", "conference", "games", "pass_att", "rush_att", "receptions", "power", "g5", "class_year",
            "height", "weight"] + sorted({f for fs in FEATURES.values() for f in fs} - {"yrs_hs"})   # yrs_hs comes from recruiting
    return r[keep].reset_index(drop=True)


# ---- fitting -----------------------------------------------------------------------------------------

def _standardize(x: np.ndarray, mean: np.ndarray | None = None, sd: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    if mean is None:
        mean = np.nanmean(x, axis=0)
        sd = np.nanstd(x, axis=0)
        sd[sd == 0] = 1.0
    z = (x - mean) / sd
    return np.nan_to_num(z), mean, sd


def fit_ridge(x: np.ndarray, y: np.ndarray, lam: float = RIDGE) -> dict[str, Any]:
    z, mean, sd = _standardize(x)
    a = np.c_[np.ones(len(z)), z]
    pen = lam * np.eye(a.shape[1])
    pen[0, 0] = 0.0
    beta = np.linalg.solve(a.T @ a + pen, a.T @ y)
    return {"mean": mean.tolist(), "sd": sd.tolist(), "beta": beta.tolist()}


def predict(model: Mapping[str, Any], x: np.ndarray) -> np.ndarray:
    z, _, _ = _standardize(x, np.asarray(model["mean"]), np.asarray(model["sd"]))
    beta = np.asarray(model["beta"])
    return beta[0] + z @ beta[1:]


def spearman(a: pd.Series, b: pd.Series) -> float:
    if len(a) < 4:
        return float("nan")
    return float(a.rank().corr(b.rank()))


def backtest(table: pd.DataFrame) -> dict[str, Any]:
    """Leave-one-class-out: for each position and feature set, mean Spearman (predicted vs real points) across classes."""
    sets = SETS
    out: dict[str, Any] = {}
    for pos in POSITIONS:
        t = table[table.position == pos]
        res = {}
        for label, cols in sets.items():
            cs = cols(pos)
            corrs, hits = [], []
            for yr in sorted(t.draft_year.unique()):
                train, test = t[t.draft_year != yr], t[t.draft_year == yr]
                if len(test) < 5:
                    continue
                m = fit_ridge(train[cs].to_numpy(float), train.y.to_numpy(float))
                pred = pd.Series(predict(m, test[cs].to_numpy(float)), index=test.index)
                corrs.append(spearman(pred, test.par3))
                # of the top third by prediction, how many became startable (best season inside the starter cut)
                top = pred.nlargest(max(1, len(test) // 3)).index
                hits.append(float(test.loc[top, "hit"].mean()))
            res[label] = {"spearman": round(float(np.nanmean(corrs)), 3), "top_third_hit_rate": round(float(np.nanmean(hits)), 3),
                          "classes": len(corrs)}
        res["players"] = len(t)
        out[pos] = res
    return out


# ---- building the study table --------------------------------------------------------------------------

def _csv(path_or_url: str, **kw: Any) -> pd.DataFrame:
    if path_or_url.startswith("http"):
        return pd.read_csv(io.BytesIO(ds.get_bytes(path_or_url)), low_memory=False, **kw)
    return pd.read_csv(path_or_url, low_memory=False, **kw)


def load_recruits(recruit_dir: str | None, years: range) -> pd.DataFrame:
    """High-school recruiting classes (CollegeFootballData, free key): r_YYYY.json files in recruit_dir, else the API."""
    import glob

    recs: list[dict[str, Any]] = []
    if recruit_dir:
        for f in sorted(glob.glob(os.path.join(recruit_dir, "r_*.json"))):
            recs += json.loads(Path(f).read_text())
    elif os.environ.get("CFBD_API_KEY", "").strip():
        from pipeline.nfl_data.prospects import fetch_recruits

        recs = fetch_recruits(list(years))
    r = pd.DataFrame(recs)
    if r.empty:
        return pd.DataFrame(columns=["athlete_id", "key", "year"])
    r = r[r.get("recruitType", "HighSchool") == "HighSchool"] if "recruitType" in r else r
    r["athlete_id"] = r.athleteId.astype(str).str.removesuffix(".0")
    r["key"] = r.name.map(norm_name)
    return r[["athlete_id", "key", "year"]]


def add_youth(t: pd.DataFrame, recruits: pd.DataFrame) -> pd.DataFrame:
    """yrs_hs = draft year - high-school class, matched by athlete id, else by a unique name; unknown = 4."""
    by_id = dict(zip(recruits.athlete_id, recruits.year))
    uniq = recruits.drop_duplicates("key", keep=False)
    by_name = dict(zip(uniq.key, uniq.year))
    hs = [by_id.get(pid) or by_name.get(norm_name(n)) for pid, n in zip(t.pid, t.name)]
    t = t.copy()
    t["yrs_hs"] = [min(7.0, max(2.0, float(dy - y))) if y else 4.0 for dy, y in zip(t.draft_year, hs)]
    return t


def study_table(data_dir: str | None, nfl_dir: str | None, live_season: int, live_week: int,
                recruit_dir: str | None = None) -> pd.DataFrame:
    def src(kind: str, season: int) -> str:
        if data_dir:
            return os.path.join(data_dir, {"stats": f"player_stats_{season}.csv", "roster": f"cfb_rosters_{season}.csv"}[kind])
        return (STATS_URL if kind == "stats" else ROSTER_URL).format(season=season)

    draft = _csv(os.path.join(data_dir, "draft_picks.csv") if data_dir else DRAFT_URL)
    draft = draft[draft.position.isin(POSITIONS) & draft.season.between(FIRST_CLASS, LAST_CLASS)].copy()
    draft["key"] = draft.pfr_player_name.map(norm_name)

    frames = []
    for y in range(FIRST_CLASS - 1, live_season + 1):
        path = os.path.join(nfl_dir, f"w_{y}.csv") if nfl_dir else ds.STATS_URL.format(season=y)
        try:
            w = _csv(path)
        except Exception as exc:
            print(f"no NFL stats for {y}: {type(exc).__name__}")
            continue
        w = w[(w.season_type == "REG") & w.position.isin(POSITIONS)].copy()
        w["pts"] = ds.week_points(w, ds.DEFAULT_SCORING)
        frames.append(w[["player_id", "position", "season", "week", "pts"]])
    seasons = ds.season_table(pd.concat(frames), ds.replacement_levels(TEAMS, True), live_season, live_week)

    rows = []
    for cls in range(FIRST_CLASS, LAST_CLASS + 1):
        col = college_features(_csv(src("stats", cls - 1), usecols=PLAY_COLS), _csv(src("roster", cls - 1)))
        col["key"] = col.name.map(norm_name)
        picks = draft[draft.season == cls]
        for p in picks.itertuples():
            m = col[(col.key == p.key) & (col.position == p.position)]
            if m.empty:
                m = col[col.key == p.key]
            if m.empty:
                continue
            c = m.sort_values("games", ascending=False).iloc[0]
            o = ds.outcome(seasons, p.gsis_id if isinstance(p.gsis_id, str) else None, p.position, cls, live_season)
            rows.append({**c.to_dict(), "position": p.position, "draft_year": cls, "pick": int(p.pick), DRAFT: draft_capital(p.pick),
                         "par3": o["par3"], "best_rank": o["best_rank"], "tier": o["tier"],
                         "hit": 1.0 if o["tier"] in ("elite", "starter") else 0.0})
        print(f"class {cls}: {sum(1 for r in rows if r['draft_year'] == cls)} of {len(picks)} drafted QB/RB/WR/TE matched to college stats", flush=True)
    t = pd.DataFrame(rows)
    t["y"] = np.log1p(t.par3.clip(lower=0))
    return add_youth(t, load_recruits(recruit_dir, range(FIRST_CLASS - 7, LAST_CLASS - 1)))


def fit_all(table: pd.DataFrame, results: Mapping[str, Any]) -> dict[str, Any]:
    """Final weights per position: the feature set that backtested best with a mock slot (draft slot only, or college +
    draft slot), plus a college-only model for players no mock draft has yet."""
    out: dict[str, Any] = {}
    for pos in POSITIONS:
        t = table[table.position == pos]
        best = max(("draft slot only", "college + draft slot"), key=lambda k: results[pos][k]["spearman"])
        cols = SETS[best](pos)
        out[pos] = {"set": best, "features": cols, "model": fit_ridge(t[cols].to_numpy(float), t.y.to_numpy(float)),
                    "college_features": FEATURES[pos],
                    "college_model": fit_ridge(t[FEATURES[pos]].to_numpy(float), t.y.to_numpy(float)),
                    "players": len(t)}
        pred = predict(out[pos]["college_model"], t[FEATURES[pos]].to_numpy(float))
        out[pos]["college_pctl"] = [round(float(v), 4) for v in np.percentile(pred, range(1, 101))]
    return out


# ---- scoring live prospects --------------------------------------------------------------------------

def load_weights() -> dict[str, Any] | None:
    try:
        return json.loads(WEIGHTS_PATH.read_text())
    except (OSError, ValueError):
        return None


def model_value(features: Mapping[str, Any], weights: Mapping[str, Any], mock_pick: float | None = None) -> float | None:
    """Predicted log(1 + points above replacement over his first three seasons). Use it to order players at the SAME
    position (QB vs QB); it is not calibrated across positions. No mock slot yet: treated as a day-3 pick."""
    w = (weights.get("positions") or {}).get(str(features.get("position")))
    if not w:
        return None
    vals = {**features, DRAFT: draft_capital(mock_pick or NO_MOCK_PICK)}
    x = np.array([[float(vals[c]) if vals.get(c) is not None and not pd.isna(vals.get(c)) else np.nan for c in w["features"]]])
    return round(float(predict(w["model"], x)[0]), 4)


def college_grade(features: Mapping[str, Any], weights: Mapping[str, Any]) -> float | None:
    """College-only grade, 0-100 percentile among past drafted players at his position (no draft slot used)."""
    w = (weights.get("positions") or {}).get(str(features.get("position")))
    if not w or not w.get("college_pctl"):
        return None
    x = np.array([[float(features[c]) if features.get(c) is not None and not pd.isna(features.get(c)) else np.nan for c in w["college_features"]]])
    y = float(predict(w["college_model"], x)[0])
    cuts = w["college_pctl"]
    return float(sum(1 for c in cuts if y >= c))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--study", action="store_true")
    ap.add_argument("--data", help="folder with player_stats_YYYY.csv, cfb_rosters_YYYY.csv and draft_picks.csv")
    ap.add_argument("--nfl", help="folder with w_YYYY.csv (nflverse stats_player_week)")
    ap.add_argument("--recruits", help="folder with r_YYYY.json (CFBD /recruiting/players); default: the API with CFBD_API_KEY")
    ap.add_argument("--live-season", type=int, default=2026)
    ap.add_argument("--live-week", type=int, default=15)
    ap.add_argument("--write", action="store_true", help=f"save fitted weights to {WEIGHTS_PATH.name}")
    args = ap.parse_args(argv)
    if not args.study:
        ap.print_help()
        return 0
    table = study_table(args.data, args.nfl, args.live_season, args.live_week, args.recruits)
    result = {"backtest": backtest(table), "players": len(table)}
    print(json.dumps(result, indent=1))
    if args.write:
        WEIGHTS_PATH.write_text(json.dumps({"classes": [FIRST_CLASS, LAST_CLASS], "teams": TEAMS, "backtest": result["backtest"],
                                            "positions": fit_all(table, result["backtest"])}, indent=1))
        print(f"wrote {WEIGHTS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
