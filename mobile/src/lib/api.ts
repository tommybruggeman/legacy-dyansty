import { fetch as streamingFetch } from 'expo/fetch';
import { useFocusEffect } from 'expo-router';
import { useCallback, useEffect, useRef, useState } from 'react';
import AsyncStorage from '@react-native-async-storage/async-storage';
import { AppState } from 'react-native';

import { supabase } from './supabase';

const API_URL = (process.env.EXPO_PUBLIC_API_URL ?? '').replace(/\/$/, '');

export const OFFLINE_MESSAGE = 'No connection. Check your signal and try again.';

// fetch, but a dropped connection reads as a plain sentence instead of "Network request failed".
async function reach<R>(doFetch: () => Promise<R>): Promise<R> {
  try {
    return await doFetch();
  } catch {
    throw new Error(OFFLINE_MESSAGE);
  }
}

function failure(status: number, body: any): Error {
  if (body?.detail) return new Error(body.detail);
  if (status === 502 || status === 503 || status === 504) return new Error('The league server is busy. Try again in a moment.');
  return new Error(`Request failed (${status}).`);
}

// Calls the Legacy API as the signed-in owner. The server checks the token
// and reads as that owner, so the database rules still apply.
// A read that hangs (the phone went to sleep mid-request, or the signal dropped) gives up after this long,
// so it can never hold a page on old numbers until iOS times it out a minute later.
const GET_TIMEOUT_MS = 15_000;

export async function apiGet<T>(path: string): Promise<T> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new Error('Sign in required.');

  const stop = new AbortController();
  const timer = setTimeout(() => stop.abort(), GET_TIMEOUT_MS);
  try {
    const response = await reach(() => fetch(`${API_URL}${path}`, { headers: { Authorization: `Bearer ${token}` }, signal: stop.signal }));
    const body = await response.json().catch(() => null);
    if (!response.ok) throw failure(response.status, body);
    return body as T;
  } finally {
    clearTimeout(timer);
  }
}

// Sends a change (POST or DELETE) as the signed-in owner.
export async function apiSend<T>(method: 'POST' | 'DELETE', path: string, body?: unknown): Promise<T> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new Error('Sign in required.');

  const response = await reach(() => fetch(`${API_URL}${path}`, {
    method,
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  }));
  const result = await response.json().catch(() => null);
  if (!response.ok) throw failure(response.status, result);
  // A move (trade, bid, drop, lineup, commissioner change) changes what other pages show: badges, banners,
  // My moves, rosters. Every page loaded before it reloads quietly the next time it's in view (Tommy, 2026-12-03).
  if (MOVE_PATHS.test(path)) staleBefore = Date.now();
  return result as T;
}

// A new team name or picture shows on every page, so saving a profile counts too.
const MOVE_PATHS = /^\/(trade-offers|waivers|my-team|commissioner|home\/decisions|front-office\/moves|me\/league|me\/profile)\b/;

// Posts as the signed-in owner and reads a newline-delimited JSON stream,
// calling onEvent for each line as it arrives.
export async function apiStream<E>(path: string, body: unknown, onEvent: (event: E) => void): Promise<void> {
  const { data } = await supabase.auth.getSession();
  const token = data.session?.access_token;
  if (!token) throw new Error('Sign in required.');

  const response = await reach(() => streamingFetch(`${API_URL}${path}`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json', Accept: 'application/x-ndjson' },
    body: JSON.stringify(body),
  }));
  if (!response.ok || !response.body) {
    const detail = await response.json().catch(() => null);
    throw failure(response.status, detail);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (value) buffer += decoder.decode(value, { stream: true });
    let newline;
    while ((newline = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, newline).trim();
      buffer = buffer.slice(newline + 1);
      if (line) onEvent(JSON.parse(line) as E);
    }
    if (done) break;
  }
}

// Pages open instantly with what was last loaded (kept in memory and on the
// phone), then refresh quietly in the background. Cleared on sign out.
// Bump CACHE_VERSION when a response changes shape, so an app update never
// draws an old saved copy with the new screen.
const CACHE_VERSION = 'v9'; // v9: each copy carries the time it was loaded
const CACHE_PREFIX = 'api:';
type Saved = { at: number; value: unknown };
const memory = new Map<string, Saved>();

function remember(path: string, value: unknown) {
  const saved: Saved = { at: Date.now(), value };
  memory.set(path, saved);
  AsyncStorage.setItem(CACHE_PREFIX + CACHE_VERSION + path, JSON.stringify(saved)).catch(() => undefined);
}

async function recall(path: string): Promise<Saved | null> {
  const kept = memory.get(path);
  if (kept) return kept;
  try {
    const raw = await AsyncStorage.getItem(CACHE_PREFIX + CACHE_VERSION + path);
    const saved = raw ? (JSON.parse(raw) as Saved) : null;
    if (saved && typeof saved.at === 'number') {
      memory.set(path, saved);
      return saved;
    }
  } catch {
    // A bad saved copy just means a normal load.
  }
  return null;
}

// Live scores: a saved copy of a page with games in progress that is older than this is not drawn first
// (opening the app, tapping the lock screen widget, or coming back to a page). The page waits for the
// fresh numbers instead, and only falls back to the saved copy if they take longer than HOLD_MS.
const LIVE_SAVED_MS = 30_000;
const HOLD_MS = 2_500;
// Coming back after a gap (Tommy, 2026-12-03: Home still showed Tuesday's recap on Thursday).
// Away STALE_MS or more: every page reloads the next time it's in view, not just the one on screen.
// Away RESET_MS or more, or it's a new day: the app goes back to Home and pages show the loader until
// their fresh copy lands, so an old phase (recap, last week's scores) is never drawn. Same for a saved
// copy from an earlier day when the app starts cold. Reads only, so no extra cost beyond the page loads.
export const STALE_MS = 5 * 60_000;
export const RESET_MS = 6 * 60 * 60_000;
const day = (t: number) => new Date(t).toDateString();
let staleBefore = 0; // anything loaded before this reloads the next time its page is in view
let blankBefore = 0; // ...and is hidden behind the loader while it does
function looksLive(value: any): boolean {
  if (!value || typeof value !== 'object') return false;
  if (value.phase === 'game_day' || value.phase === 'playoffs') return true; // Home
  if (value.is_final === false) return true; // Matchups, box scores
  return value.week?.is_final === false; // team pages
}
function tooOld(saved: Saved | undefined | null): boolean {
  if (!saved) return false;
  return saved.at < blankBefore || Date.now() - saved.at > RESET_MS || day(saved.at) !== day(Date.now());
}
function tooOldToShow(saved: Saved | undefined | null): boolean {
  if (!saved) return false;
  return tooOld(saved) || (Date.now() - saved.at > LIVE_SAVED_MS && looksLive(saved.value));
}

export async function clearApiCache() {
  memory.clear();
  const keys = await AsyncStorage.getAllKeys().catch(() => [] as readonly string[]);
  await AsyncStorage.multiRemove(keys.filter((k) => k.startsWith(CACHE_PREFIX))).catch(() => undefined);
}

// Whoever signs in next on this phone never sees the last owner's pages.
supabase.auth.onAuthStateChange((event) => {
  if (event === 'SIGNED_OUT') clearApiCache();
});

// Loads pages in the background so the first tap on them is instant.
export function prefetch(paths: string[]) {
  for (const path of paths) {
    apiGet(path).then((value) => remember(path, value)).catch(() => undefined);
  }
}

// Pull to refresh: every useApi on the page you're looking at (including the cards inside it) signs up
// while that page is in view, so one pull reloads everything on it, not just the page's main call.
const onPage = new Set<(back?: boolean) => Promise<void>>();
export async function refreshPage(back = false) {
  await Promise.all([...onPage].map((reload) => reload(back)));
}

// Coming back to the app (from the background, the lock screen widget or Face ID) reloads every call on the
// page in view straight away, live or not, so nothing waits for the next tick or a pull. After a gap the
// other pages catch up when they're next in view (see staleBefore), and after a long gap the app goes Home.
const longReturn = new Set<() => void>();
export function onLongReturn(fn: () => void): () => void {
  longReturn.add(fn);
  return () => { longReturn.delete(fn); };
}
let leftAt = 0;
AppState.addEventListener('change', (state) => {
  if (state === 'background' && !leftAt) leftAt = Date.now();
  if (state === 'active' && leftAt) {
    const now = Date.now();
    const away = now - leftAt;
    const newDay = day(leftAt) !== day(now);
    leftAt = 0;
    if (away >= RESET_MS || newDay) {
      staleBefore = blankBefore = now;
      longReturn.forEach((fn) => fn());
    } else if (away >= STALE_MS) {
      staleBefore = now;
    }
    refreshPage(true);
  }
});

// How often a page with live games re-fetches while it's open (one number for every live page).
// The server rebuilds live points every few seconds from our own watcher, so 5 s keeps the page right behind it.
export const LIVE_POLL_MS = 5_000;
// A page whose games haven't kicked off yet checks this often, so it turns live on its own at kickoff.
export const WAIT_POLL_MS = 60_000;

// refreshEvery (ms) quietly re-fetches while the screen is open and the app
// is in front, e.g. live scores. Pass 0 to stop.
// Owner activity times each page's first wait for data (set by lib/telemetry; nothing here depends on it).
let loadReporter: ((path: string, ms: number, failed?: string) => void) | null = null;
export function setLoadReporter(fn: (path: string, ms: number, failed?: string) => void) {
  loadReporter = fn;
}

export function useApi<T>(path: string, refreshEvery = 0) {
  const first = () => {
    const saved = memory.get(path);
    return saved && !tooOldToShow(saved) ? (saved.value as T) : null;
  };
  const [data, setData] = useState<T | null>(first);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(() => first() == null);
  const shown = useRef<T | null>(data); // what is on screen now, to skip redraws that change nothing
  shown.current = data;

  // Every load is numbered, and an answer older than one already drawn is dropped, so a slow request
  // from before the phone slept can never paint over newer scores.
  const sent = useRef(0);
  const drawn = useRef(0);
  const since = useRef(0); // when the newest unanswered load went out (0 = none)
  const loadedAt = useRef(0); // when the copy on screen was loaded, or the last load went out (for staleBefore)
  const retried = useRef(false);
  const again = useRef<(quiet?: boolean, now?: boolean) => Promise<void>>(async () => undefined);
  // quiet = no spinner. Timer ticks (now = false) skip while a load is out, so they never stack; opening a page,
  // coming back to the app and pulls (now = true) always send. fallback = saved copy to show if this load fails.
  const load = useCallback(async (quiet = false, now = false, fallback?: T) => {
    if (!now && since.current && Date.now() - since.current < GET_TIMEOUT_MS) return;
    const mine = ++sent.current;
    since.current = Date.now();
    loadedAt.current = Math.max(loadedAt.current, since.current);
    if (!quiet) setLoading(true);
    const started = Date.now();
    try {
      const value = await apiGet<T>(path);
      if (!quiet) {
        try {
          loadReporter?.(path, Date.now() - started);
        } catch {
          // timing is a nice-to-have
        }
      }
      if (mine < drawn.current) return;
      drawn.current = mine;
      // A refresh that brings back the same thing changes nothing on screen, so skip the redraw (live pages
      // poll every few seconds, and a whole bracket or roster redrawing mid-scroll or mid-tab-switch stutters).
      const same = shown.current != null && JSON.stringify(shown.current) === JSON.stringify(value);
      remember(path, value);
      if (!same) setData(value);
      setError(null);
      retried.current = false;
    } catch (e: any) {
      if (fallback != null && shown.current == null) setData(fallback);
      else if (!quiet) setError(e?.message ?? 'Something went wrong.');
      // A quiet refresh that fails would leave an old copy up with no sign (the server waking up can pass
      // the timeout), so an old copy gets one more try a few seconds later.
      const old = fallback != null || (memory.get(path)?.at ?? 0) < Date.now() - STALE_MS;
      if (old && !retried.current && mine === sent.current) {
        retried.current = true;
        setTimeout(() => { if (mine === sent.current) again.current(true, true); }, 4_000);
      }
      try {
        loadReporter?.(path, Date.now() - started, String(e?.message ?? 'error'));
      } catch {
        // timing is a nice-to-have
      }
    } finally {
      if (mine === sent.current) since.current = 0;
      if (!quiet) setLoading(false);
    }
  }, [path]);
  again.current = load;

  useEffect(() => {
    let live = true;
    let hold: ReturnType<typeof setTimeout> | null = null;
    recall(path).then((saved) => {
      if (!live) return;
      if (saved && !tooOldToShow(saved)) {
        loadedAt.current = Math.max(loadedAt.current, saved.at);
        setData(saved.value as T);
        setLoading(false);
        load(true, true);
        return;
      }
      // Nothing saved, or old live scores: wait for the fresh page (old scores only if it is slow or fails).
      setData(null);
      const old = (saved?.value as T | undefined) ?? undefined;
      // Old live scores from earlier today show if the fresh page is slow; a copy from before a long gap only if it fails.
      if (old != null && !tooOld(saved)) {
        hold = setTimeout(() => {
          if (live && shown.current == null) {
            setData(old);
            setLoading(false);
          }
        }, HOLD_MS);
      }
      load(false, true, old);
    });
    return () => {
      live = false;
      if (hold) clearTimeout(hold);
    };
  }, [path, load]);

  // Reload this page now: after a long gap the old copy goes behind the loader (shown again only if the load
  // fails), and live scores show as updating; otherwise it refreshes quietly.
  const catchUp = useCallback((back?: boolean) => {
    if (loadedAt.current && loadedAt.current < blankBefore && shown.current != null) {
      const old = shown.current;
      setData(null);
      return load(false, true, old);
    }
    return load(!(back && looksLive(shown.current)), true);
  }, [load]);

  const focused = useRef(false);
  useFocusEffect(
    useCallback(() => {
      onPage.add(catchUp);
      // Back on a page that was loaded before a gap away from the app: reload it (the first focus is the load above).
      if (focused.current && loadedAt.current < staleBefore) catchUp();
      focused.current = true;
      return () => { onPage.delete(catchUp); };
    }, [catchUp]),
  );

  // Live pages also catch up the moment you come back to them from another tab, instead of showing old scores
  // until the next tick (coming back to the app is handled above, for every page). The first focus on a path
  // skips it: the load above runs.
  const seen = useRef<string | null>(null);
  useFocusEffect(
    useCallback(() => {
      if (!refreshEvery) return undefined;
      // Wait until the tab has finished appearing before catching up, so the refresh can't land mid-switch.
      const catchUp = seen.current === path ? setTimeout(() => load(true, true), 400) : null;
      seen.current = path;
      const timer = setInterval(() => {
        if (AppState.currentState === 'active') load(true);
      }, refreshEvery);
      return () => {
        if (catchUp) clearTimeout(catchUp);
        clearInterval(timer);
      };
    }, [load, path, refreshEvery]),
  );

  // Stable across renders, so screens can list it in effect dependencies.
  // reload shows the spinner (pull to refresh); refresh is silent.
  const reload = useCallback(() => load(false, true), [load]);
  const refresh = useCallback(() => load(true, true), [load]);

  return { data, error, loading, reload, refresh };
}

export type StandingsRow = {
  rank: number;
  prev_rank: number | null;
  roster_id: number;
  name: string;
  is_me: boolean;
  standing_points: number;
  wins: number;
  losses: number;
  ties: number;
  top5: number;
  pf: number;
  pa: number;
  pf_per_game: number;
  pa_per_game: number;
  games: number;
  team_id: string | null;
};

export type Standings = { weeks_played: number; playoff_teams: number; rows: StandingsRow[] };

export type MatchupTeam = {
  roster_id: number; name: string; score: number; rank: number; top5: boolean; projected?: number | null;
  avatar?: string | null; record?: string; playing?: number; to_play?: number;
  ranked?: boolean; // the weekly rank shows from the first kickoff of the week (ranked by projected final)
  locked?: boolean; // the rank can no longer change: solid circle, no "proj" mark (Tommy, 2026-11-29)
};
export type Game = { matchup_id: number; teams: [MatchupTeam, MatchupTeam]; win_chance?: [number, number] | null; next_kickoff?: string | null };
export type Matchups = {
  week: number;
  current_week: number;
  is_final: boolean;
  my_roster_id: number | null;
  games: Game[];
  summary: { high: MatchupTeam; cut: MatchupTeam; closest: Game; closest_margin: number } | null;
  last_week?: number;
  playoffs?: PlayoffWeek;
};

// Playoff weeks on League > Matchups: our bracket (seeded by our standings), never Sleeper's made-up pairings.
export type PlayoffTeam = {
  roster_id: number; name: string; seed: number | null; record: string | null; avatar?: string | null;
  is_me: boolean; score: number; legs: (number | null)[];
  proj?: number | null; // projected game total (kickoff projection once final)
};
export type PlayoffSlot = PlayoffTeam | { placeholder: string | null };
export type PlayoffGame = {
  bracket: 'winners' | 'losers'; round: number; m: number; label: string; place: number | null; weeks: number[];
  state: 'pre' | 'live' | 'final'; teams: [PlayoffSlot, PlayoffSlot]; winner: number | null; matchup_id: number | null; mine: boolean;
  stakes?: { win: string; lose: string } | null; // consolation games: where the winner and loser go next
};
export type PlayoffWeek = {
  week: number; round: number; rounds: number; leg: number; legs: number; round_name: string; projected: boolean;
  start: number; last_week: number; tree: PlayoffGame[]; games: PlayoffGame[]; losers: PlayoffGame[];
  byes: PlayoffTeam[]; bye_matchup_id?: number | null; champion: PlayoffTeam | null;
};

export type CapYear = { season: number; used: number; space: number; dead_cap: number };
export type Lean = 'contending' | 'middle' | 'rebuilding' | null;

export type TeamSummary = {
  team_id: string;
  owner_name: string;
  team_name: string;
  team_abbr?: string;
  avatar?: string | null;
  roster_id: number | null;
  rank: number | null;
  wins: number;
  losses: number;
  ties: number;
  standing_points: number;
  is_me: boolean;
  lean: Lean;
  cap_space: number;
  cap_by_year: CapYear[];
};
export type TeamList = { season: number; salary_cap: number; my_team_id: string | null; teams: TeamSummary[] };

export type Player = {
  player_id: string;
  name: string;
  pos: string;
  nfl_team: string;
  injury: string | null;
  salary: number;
  contract_salary: number;
  years_left: number;
  total_years?: number; // every season on the deal (Contracts tab dots)
  no_contract?: boolean;
  gone?: boolean; // a past week's starter who has since left the team
  designation: 'taxi' | 'ir' | null;
  is_rookie: boolean;
  rookie_option?: boolean; // still on a rookie deal from one of our drafts, team option still open
  option_salary?: number; // that option's price: R1 $25, R2 $15, R3 $7
  ppg: number | null;
  slot?: string;
  through?: number;
  empty?: boolean;
};
// This week's lineup when it's set in the app: slots in league order, who is locked (game started), what fits where.
export type Lineup = {
  enabled: boolean;
  week: number;
  slots: { index: number; slot: string; label: string; player_id: string | null; locked: boolean }[];
  locked: string[];
  fits: Record<string, string[]>;
  commissioner_team_id?: string; // set when the commissioner is editing another team's lineup
};
// A contract on the value board: PPG per cap dollar, graded against the whole league.
export type ValuedContract = Player & { through: number; per_dollar: number | null; grade: 'bargain' | 'fair' | 'overpaid' | 'stash' | null };
export type Pick = { year: number; round: number; original_owner: string; current_owner: string; own: boolean; slot?: string };
// One week in the My Team week menu: the result once it's played, the opponent before, or a playoff week.
export type TeamWeekItem = { week: number; opponent?: string | null; result?: 'W' | 'L' | 'T'; score?: [number, number]; playoffs?: boolean };

// Season points on a team page (PF / PA chips and their pop-up). ranks: 1 = the most in the league.
export type TeamPoints = {
  pf: number; pa: number; pf_per_game: number; pa_per_game: number; top5: number; games: number;
  vs_avg_wins: number; vs_avg_losses: number;
  best_week?: { week: number; score: number } | null; worst_week?: { week: number; score: number } | null;
  ranks: { pf: number; pa: number; pf_per_game: number; pa_per_game: number; top5: number; vs_avg_wins: number };
};

export type TeamPage = {
  season: number;
  salary_cap: number;
  sleeper_league_id: string;
  team_id: string;
  owner_name: string;
  team_name: string;
  roster_id: number | null;
  is_me: boolean;
  lean: Lean;
  record: { wins: number; losses: number; ties: number; rank: number | null; standing_points: number; pf_per_game: number | null };
  cap: { space: number; by_year: CapYear[] };
  points?: TeamPoints | null;
  roster: { starters: Player[]; bench: Player[]; taxi: Player[]; ir: Player[]; count: number };
  contracts: { biggest: Player[]; expiring: Player[]; all?: ValuedContract[]; dead_cap: { player: string; amount: number; years_left?: number; through?: number; more?: boolean; player_id?: string | null; source?: 'drop' | 'trade' }[] };
  picks: { owned: Pick[]; traded_away: Pick[] };
  activity: { kind: 'SIGN' | 'CUT'; player: string; at: string | null }[];
  moves?: { moves: number; trades: number };
  faab?: { left: number; budget: number } | null;
  power?: { rank: number; of: number | null; move: number | null } | null;
  head_to_head: { wins: number; losses: number; ties: number; last: { week: number; me: number; them: number } } | null;
  lineup?: Lineup | null;
  week?: TeamWeek | null;
  weeks?: TeamWeekItem[] | null;
  current_week?: number;
};

// This week on a team page, refreshed every 5 seconds while games are on: each player's projection, live points,
// live projection (points so far + projection for the game time left), game and stat line.
export type WeekPlayer = { points: number; proj?: number | null; live_proj?: number | null; status?: BoxPlayer['status']; game?: NflGame | null; line?: BoxPlayer['line']; kickoff?: string | null };
export type TeamWeek = {
  week: number;
  is_final: boolean;
  score: number;
  projected: number | null;
  opponent: { name: string; score: number; projected: number | null } | null;
  win_chance: number | null;
  players: Record<string, WeekPlayer>;
};

export type BoxPlayer = {
  player_id: string;
  designation?: 'taxi' | 'ir';
  name: string;
  slot: string;
  injury?: string | null; // NFL injury tag (Questionable, Out, IR...), this week only
  points: number;
  pos?: string;
  team?: string | null;
  status?: 'bye' | 'waiting' | 'playing' | 'final';
  proj?: number | null;
  live_proj?: number | null;
  rank?: string | null;
  breakdown?: { label: string; value: number; points: number }[];
  game?: NflGame | null;
  line?: { text: string; tone: '' | 'good' | 'bad' }[];
  short_line?: { text: string; tone: '' | 'good' | 'bad' }[];
  kickoff?: string | null;
};
// A player's NFL game from his team's side (ESPN scoreboard): pre, in or post.
export type NflGame = {
  state: 'pre' | 'in' | 'post';
  quarter: number;
  clock: string;
  detail: string;
  opp: string;
  home: boolean;
  score: number;
  opp_score: number;
  possession: boolean;
  red_zone: boolean;
  down: string;
};
export type BoxScore = {
  week: number;
  is_final: boolean;
  matchup_id: number;
  my_roster_id: number | null;
  teams: { roster_id: number; team_id: string | null; name: string; avatar?: string | null; team_name?: string | null; team_abbr?: string | null; score: number; projected?: number; players: BoxPlayer[]; bench?: BoxPlayer[]; reserve?: BoxPlayer[] }[];
  win_chance?: [number, number] | null;
  // Two-week playoff rounds (asked with ?carry=): round totals and round win odds, in teams order.
  round?: { projected: [number, number]; score: [number, number]; win_chance: [number, number] | null } | null;
};

export type PlayerPage = {
  season: number;
  player_id: string;
  name: string;
  pos: string;
  nfl_team: string;
  inactive?: boolean;
  age: number | null;
  injury: string | null;
  injury_detail: string | null;
  ppg: number | null;
  weeks: { week: number; points: number | null; started: boolean }[];
  contract: {
    team_id: string;
    owner_name: string;
    salary: number;
    cap_hit: number;
    years_left: number;
    through: number;
    designation: 'taxi' | 'ir' | null;
    is_rookie: boolean;
  } | null;
  is_mine: boolean;
  transactions_enabled?: boolean;
  sleeper_league_id?: string;
  rostered_by?: { roster_id: number; owner_name: string; team_id: string | null } | null;
  bye_week: number | null;
  writeups?: { week: number; text: string; chips: string[]; date: string | null }[];
  nfl_ranked?: {
    games: number;
    pool: number | null;
    min_games: number;
    stats: { key: string; label: string; lower_better: boolean; total: number; per_game: number; rank_total: number | null; rank_per_game: number | null }[];
  } | null;
  nfl_season: {
    games: number;
    tiles: { value: string; label: string }[];
    snap_pct: number | null;
    snap_trend: 'up' | 'down' | null;
  } | null;
  league_season: {
    ppg: number | null;
    ppg_started: number | null;
    rank: { rank: number; of: number; pos: string; total: number } | null;
    started: number;
    played: number;
    per_dollar: number | null;
    best?: { week: number; points: number; opp: string } | null;
  };
  game_log: GameLogRow[];
  live?: boolean; // one of his games is being played right now
  next_game: {
    week: number;
    bye: boolean;
    opp?: string;
    home?: boolean;
    kickoff?: string | null;
    team_total?: number | null;
    yards_line?: { label: string; line: number } | null;
    out?: string | null; // on IR / ruled out: shown instead of a projection
    projected?: number | null;
    weather?: string | null;
    vs_pos?: { label: 'tough' | 'soft' | 'neutral' | null; text: string; allowed: number | null } | null;
  } | null;
  health: {
    status: string;
    healthy: boolean;
    detail: string | null;
    update: string | null;
    return: string | null;
    this_week: { week: number; practice: string | null; game_status: string | null; injury: string | null; days?: { day: string; practice: string | null }[] } | null;
    missed: { injury: string; season: number; games: number; back: boolean }[];
    estimate?: { injury: string; median_games: number; range: string; absences: number; scope: string; text: string } | null;
    report?: {
      hurt: { week: number; opp: string | null; season?: number } | null;
      missed_weeks: number[];
      on_ir: boolean;
      eligible_week: number | null;
      eligible_now?: boolean;
      missed_before?: number;
      estimate: { weeks?: [number, number | null]; past_usual?: boolean } | null;
      detail: string | null;
      news: { text: string; date: string | null } | null;
    } | null;
    // This week's call: chance he plays and the Official / Reported / Our call row (not for healthy or IR players).
    call?: { pct: number; verdict: string; why: string | null; official: string | null; reported: string | null; reported_date: string | null; ours: string } | null;
    summary?: { text: string; date: string | null; source: string } | null; // "Where he's at"
    // Return timeline read from the latest coach / reporter news ("Aiming for Week 16"); newer than ESPN's date.
    news_return?: {
      kind: 'season' | 'back' | 'not_before' | 'range';
      label: string;
      week?: number;
      weeks?: [number, number];
      not_weeks?: number[];
      sure?: 'expected' | 'aiming' | 'possible';
      game?: { week: number; date: string | null; opp: string; home: boolean };
      as_of?: string;
      source: string;
    } | null;
    // Away (reported stepping away / left the team) or Retired: the headlines behind it, shown instead of the injury sheet.
    away?: { status: string; official: boolean | null; since: string | null; headlines: { title: string; source: string; url: string | null; at: string }[] } | null;
  };
  role?: { chips: { slot: string; name: string; share: number; me: boolean }[]; rows: { label: string; value: string }[] } | null;
  rest_of_season?: {
    weeks: { week: number; opp: string; home: boolean; tone: 'easy' | 'avg' | 'tough' | null; playoff: boolean }[];
    playoff_rank: number | null;
    teams: number | null;
  } | null;
  past_seasons?: {
    columns: { key: string; label: string }[];
    seasons: ({ season: number; games: number; ppg: number | null; finish: number | null } & Record<string, number | null>)[];
  } | null;
  history: {
    kind: string;
    title: string;
    owner: string;
    team_id: string | null;
    date: string;
    salary: number | null;
    years: number | null;
    faab?: number | null;
    tag: string | null;
    live: boolean;
  }[];
};

export type GameLogRow = {
  week: number;
  opp: string;
  status: 'started' | 'bench' | 'out' | 'bye' | 'free_agent';
  points: number | null;
  rank?: string | null;
  live?: boolean; // game still going: points and line update every refresh
  line: {
    carries: number; rush_yds: number; rush_td: number;
    targets: number; rec: number; rec_yds: number; rec_td: number; fum?: number;
    snap_pct: number | null;
    comp?: number; att?: number; pass_yds?: number; pass_td?: number; ints?: number;
  } | null;
};

export type FreeAgent = {
  player_id: string;
  name: string;
  pos: string;
  nfl_team: string;
  injury: string | null;
  rookie: boolean;
  ppg: number | null;
  last_ppg: number | null;
  rank_ppg: number | null;
  points: number | null;
};
export type TradePlayer = {
  player_id: string; name: string; pos: string; nfl_team: string; salary: number | null; years: number | null; points_since?: number;
};
export type TradeSide = {
  owner: string; team_id: string | null; players: TradePlayer[]; picks: { label: string; original_owner: string | null }[];
  faab: number; cap_years?: { season: number; amount: number }[]; cap_change: number; points_since?: number; market_now?: number; market_share?: number | null;
};
export type Trade = {
  kind: 'trade'; id: string; season: number; week: number; date: string; at: string; owners: string[]; sides: TradeSide[];
  weeks_since?: number; winning: { owner: string; by: number } | null;
};
export type WaiverBid = { owner: string; amount: number; won: boolean };
export type MovePlayer = {
  player_id: string; name: string; pos: string; nfl_team: string; salary: number | null; years: number | null; faab?: number | null;
  bids?: WaiverBid[]; dead_cap?: number; dead_through?: number;
};
export type Move = {
  kind: 'move'; type: 'waiver' | 'free_agent' | 'commissioner' | 'drop'; id: string; season: number; week: number; date: string; at: string;
  owner: string; owners: string[]; team_id: string | null; adds: MovePlayer[]; drops: MovePlayer[];
};
export type Draft = {
  kind: 'draft'; id: string; season: number; date: string; at: string; owners: string[];
  picks: (MovePlayer & { owner: string; team_id: string | null; round: number | null; slot: number | null; amount: number | null })[];
};
export type ActivityItem = Trade | Move | Draft;
export type ActivityFeed = { items: ActivityItem[]; seasons: number[]; total: number; me: string | null };
export type FreeAgents = { season: number; last_season: number; season_started: boolean; players: FreeAgent[] };
// Every rostered player plus the best free agents (/market/players), for the Players tab and pull-down search.
export type LeaguePlayer = {
  player_id: string; name: string; pos: string; nfl_team: string; age: number | null; injury: string | null; rookie: boolean;
  rank_ppg: number | null; last_ppg: number | null; points: number | null;
  team_id: string | null; owner_name: string | null; is_mine: boolean;
  salary: number | null; years_left: number | null; rookie_deal: boolean; designation: 'taxi' | 'ir' | null;
  // This week, in league scoring (missing on older servers): projection, season average, last-3 form, next game.
  proj?: number | null; avg?: number | null; last3?: number | null; trend?: number | null; next?: NextGame | null;
  games?: number | null; pos_rank?: string | null; week_pts?: number | null; // games played, "WR41", points this week once his game starts
  // Same league-scoring lines as everything above (from build 92's server): games in the last-3 average, and one bar per
  // week for the last 6 weeks (pts null = didn't play; bye on his team's bye; live while this week's game is on).
  last3_games?: number | null; bars?: WeekBar[];
};
export type WeekBar = { week: number; pts: number | null; bye?: boolean; live?: boolean };
export type NextGame = {
  week: number; bye: boolean; opp?: string; home?: boolean; kickoff?: string | null; opp_rank?: number | null; teams?: number | null; final?: boolean;
  // live game state (pre / in / post) with the score from his team's side once it starts (from build 66's server)
  state?: 'pre' | 'in' | 'post'; score?: number | null; opp_score?: number | null; detail?: string | null;
};
export type LeagueOwner = { team_id: string; owner_name: string; team_name: string; is_mine: boolean };
export type LeaguePlayers = {
  season: number; last_season: number; season_started: boolean; players: LeaguePlayer[]; owners: LeagueOwner[];
  plan_question?: string; // the ★ Saved chip's GM question (from build 38)
  positions?: string[]; // positions this league starts, so no kicker filter in a league without one (from build 39)
  // The Bid / Drop / Trade button under each row (from 2026-12): my open bids by player, Sunday free agency, and
  // offseason (no games left), which makes every chip sort by Points.
  actions?: { enabled: boolean; free_agency_open: boolean; my_bids: Record<string, number>; offseason: boolean };
};
export type ExpiringPlayer = {
  player_id: string; name: string; pos: string; nfl_team: string; owner_name: string; team_id: string; salary: number;
  is_mine: boolean; rank_ppg: number | null; points: number | null;
};
export type Target = {
  player_id: string; name: string; pos: string; nfl_team: string; owner_name: string | null; team_id: string | null;
  salary: number | null; years_left: number | null; is_mine: boolean; rank_ppg: number | null; points: number | null;
};
export type Expiring = {
  season: number;
  years: number[];
  players: ExpiringPlayer[];
  sleeper_league_id: string;
  offseason: boolean;
  // Only between the final game and the June 30 rollover.
  calls: { window_open: boolean; deadline: string; players: (RookieDeal & { nfl_team: string })[] } | null;
  targets: Target[];
  targets_ready: boolean;
  plan_question: string;
};

export type FoTile = { value: string; label: string; tone: 'good' | 'warn' | null };
export type ReportCard = {
  record: Record<string, string>;
  open_calls: number;
  recent: { when: string; call: string; right: boolean; points: string; why: string | null }[];
  lessons: { lesson: string; seen: number }[];
  accuracy?: Accuracy | null;
  projections?: ProjectionCard | null;
};
// How the start/sit engine did on every lineup in the league (weekly, free), and this owner's own line.
export type AccuracyPair = { engine: number; owners: number; calls: number };
export type Accuracy = {
  season: number;
  overall: AccuracyPair;
  all_seasons: AccuracyPair | null;
  by_position: (AccuracyPair & { pos: string })[];
  by_week: (AccuracyPair & { week: number })[];
  you?: { engine: number; you: number; calls: number; points_per_call: number };
};
export type MissStats = { n: number; mae: number; bias: number; sd: number };
export type ProjectionCard = {
  season: number;
  through_week: number;
  factors: Record<string, number>;
  overall: { shown?: MissStats | null; calibrated?: MissStats | null; team_shown?: MissStats | null; team_calibrated?: MissStats | null; as_shown?: MissStats | null };
  by_position: (MissStats & { pos: string; factor: number })[];
  by_week: { week: number; shown?: MissStats | null; calibrated?: MissStats | null; team_calibrated?: MissStats | null; as_shown?: MissStats | null }[];
  learning?: ProjectionLearning | null;
};
export type ProjectionLearning = {
  signals: { signal: string; label: string; on: boolean; player_gain: number | null; team_gain: number | null }[];
  active: string[];
  causes: { cause: string; label: string; misses: number; points: number; status: string }[];
  gaps: { cause: string; label: string; misses: number; points: number; status: string }[];
  last_misses: { id: string; pos: string; week: number; player: string; projected: number; actual: number; why: string[] }[];
};
export type FoMove = { action: 'start' | 'sit'; player: string; slot: string; note: string };
export type FoHeader = {
  weakest: { slot: string; note: string } | null;
  odds: { pct: number; change: number | null; weeks_left: number; spots: number } | null;
  power: { rank: number; move: number | null } | null;
};
export type FrontOffice = {
  greeting: string;
  ai_ready: boolean;
  week: number;
  season: number;
  tiles: FoTile[];
  header?: FoHeader;
  moves?: FoMove[];
  win?: { pct: number; opponent: string } | null;
  brief: {
    injuries: { items: { player: string; status: string }[]; call?: string };
    matchup: { headline: string; lines: string[]; stakes?: string };
  };
  prompts: string[];
  report_card: ReportCard;
  sleeper_league_id: string | null;
};
// photos: screenshots sent with a question (the server keeps only their count and a text reading);
// uris: their thumbnails, only in the chat they were sent from.
// A move the GM proposed for the owner to confirm (api/gm_moves.py).
export type MoveOption = { id: string; label: string; sub?: string; pick?: boolean };
export type MoveCard = { id: string; kind: 'lineup' | 'trade' | 'bid' | 'add' | 'drop'; title: string; lines: string[];
  options: MoveOption[]; status: 'pending' | 'done' | 'failed' | 'dismissed'; result?: string | null; chosen?: string | null };
export type ChatMessage = { role: 'user' | 'assistant'; content: string; photos?: number; uris?: string[]; moves?: MoveCard[] };
export type ChatReply = { ok: boolean; text: string; conversation_id: string | null; moves?: MoveCard[] };
export type ChatEvent =
  | { e: 'status'; text: string }
  | { e: 'text'; d: string }
  | { e: 'reset' }
  | { e: 'round' }
  | { e: 'job'; question: string; conversation_id: string | null }
  | { e: 'none' }
  | { e: 'added'; text: string }
  | ({ e: 'done' } & ChatReply);
export type Conversations = { conversations: { id: string; title: string; updated_at: string | null }[] };
export type Conversation = { id: string; title: string; messages: ChatMessage[] };

export type HomeSide = {
  roster_id: number; name: string; score: number; rank?: number; top5?: boolean;
  avatar?: string | null; team_id?: string | null; season_rank?: number | null; wins?: number; losses?: number; ties?: number; ppg?: number | null;
};
export type LivePlayer = {
  player_id: string | null; name: string; pos: string; team: string; points: number;
  status: 'waiting' | 'playing' | 'final' | 'bye' | 'empty'; kickoff: string | null; injury: string | null; issue?: string;
};
export type TableRow = {
  rank: number; roster_id: number; name: string; wins: number; losses: number; ties: number; standing_points: number;
  is_me: boolean; in: boolean; team_id: string | null; avatar: string | null;
};
export type RaceRow = { rank: number; roster_id: number; name: string; score: number; top5: boolean; is_me: boolean; avatar: string | null };
export type HomeGame = { matchup_id?: number; me?: HomeSide; them?: HomeSide | null };
export type BracketSide = { roster_id: number; name: string; score: number | null; avatar?: string | null; seed?: number | null } | null;
export type PlayoffSide = { roster_id: number; name: string; score: number; avatar?: string | null; seed?: number | null; carry: number };
// My game this playoff round from our own bracket: round totals, and points banked in earlier weeks of the round (carry).
export type DraftPickOwner = { roster_id: number; name: string; avatar?: string | null; is_me: boolean; via: string | null; pct?: number };
export type DraftBoardData = {
  year: number; locked: number;
  rounds: { round: number; picks: { pick: string; locked: boolean; owner: DraftPickOwner; others?: DraftPickOwner[] }[] }[];
};
export type ByeSide = { roster_id: number; name: string; avatar?: string | null; score: number; proj?: number | null };
export type HomePlayoffGame = {
  label: string; bracket: 'winners' | 'losers'; leg: number; legs: number; matchup_id: number | null;
  state: 'pre' | 'live' | 'final'; me: PlayoffSide; them: PlayoffSide | null;
};
export type RookieDeal = {
  decision_id: string | null; player_id: string; name: string; pos: string; salary: number; ppg: number | null;
  choice: 'keep' | 'walk' | 'review' | null; open: boolean; status: string;
};
export type Riser = {
  player_id: string; name: string; pos: string; team: string; avg: number | null; proj: number; rise: number; last: number | null;
  roster_id: number | null; owner: string | null; is_mine: boolean; injury: string | null;
};
export type BoardSide = { roster_id: number; name: string; score: number; top5: boolean; left: number; projected?: number | null; is_me: boolean; avatar: string | null };
export type ShotgunRow = {
  roster_id: number; name: string; avatar: string | null; is_me: boolean; score: number; projected: number;
  left: number; playing: number; frozen: boolean; gap: number;
};
export type HomeBottom =
  | { mode: 'risers'; risers: Riser[] }
  | { mode: 'scoreboard'; scoreboard: { matchup_id: number; teams: BoardSide[]; mine: boolean }[]; race: RaceRow[] }
  | { mode: 'shotgun'; shotgun: {
      window: number; locked: boolean; last: ShotgunRow; danger: ShotgunRow[]; safe: ShotgunRow[];
      needs: { points: number; to_pass: string; who: string; who_is_me: boolean; to_pass_is_me: boolean } | null;
    } | null; scoreboard?: { matchup_id: number; teams: BoardSide[]; mine: boolean }[] };
export type HomeData = {
  // Home's page title for this stretch of the year (Game Day, Recap, Draft Week...); older servers send none.
  title?: string | null;
  phase: 'game_day' | 'recap' | 'playoffs' | 'decisions' | 'draft_prep';
  season: number;
  week: number;
  today: string;
  owner_name: string;
  salary_cap: number;
  me: { rank: number | null; wins: number; losses: number; ties: number; standing_points: number; cap_space: number; cap_by_year: CapYear[]; team_id: string };
  teams_count: number;
  playoff_teams: number;
  front_office: { line: string; prompts: string[] };
  game?: HomeGame & { week: number; is_final: boolean };
  recap?: {
    week: number; game: HomeGame | null; summary: { high: HomeSide; cut: HomeSide } | null; top_scorers: LivePlayer[]; standing_points: number;
    // Tuesday in the playoffs, when last week was a playoff week: my game from our bracket (round totals).
    playoff_game?: HomePlayoffGame | null;
  };
  weekday?: number;
  standings?: TableRow[];
  players?: { me: LivePlayer[]; them: LivePlayer[] };
  lineup_issues?: LivePlayer[];
  race?: RaceRow[];
  bottom?: HomeBottom;
  // score / projected / chance (my % to finish top 5) come with servers from 2026-11-30 on.
  top5_line?: { line: number; final: boolean; score?: number; projected?: number; chance?: number | null } | null;
  series?: { wins: number; losses: number; ties: number } | null;
  weeks_left?: number;
  bracket?: {
    round: number; week: number; weeks?: number[]; label: string;
    games: { a: BracketSide; b: BracketSide; winner: number | null; state?: string; placeholders?: (string | null)[] }[];
  }[];
  playoff_game?: HomePlayoffGame | null;
  // A consolation bye week: both bye teams (their scores still count) and who I play next.
  playoff_bye?: {
    me: ByeSide; them: ByeSide | null; matchup_id?: number | null; next_week: number | null; next_vs: string | null;
    feeder: { kind: 'w' | 'l'; names: string[] } | null;
  } | null;
  // The champion once the title game is final (stays on Home for 10 days).
  champion?: {
    roster_id: number; name: string; team_name?: string; avatar?: string | null; is_me: boolean; score: number;
    opponent: { roster_id: number; name: string; score: number } | null;
  } | null;
  draft_board?: DraftBoardData | null;
  decisions?: { window_open: boolean; deadline: string; players: RookieDeal[] };
  picks?: { year: number | null; picks: Pick[] };
  who_has_money?: { name: string; space: number; is_me: boolean; team_id: string | null; open_spots: number | null }[];
  roster_count?: number;
  roster_max?: number;
  coming_off?: { total: number; players: { name: string; player_id: string; pos: string; salary: number }[] };
};

// ---- trades between owners (off until the league leaves Sleeper) ----
export type TradeAsset = { player_id: string; contract_id: string; name: string; pos: string; nfl_team: string; salary: number; years: number; ppg: number | null; value: number };
export type TradePick = { pick_id: string; label: string; year: number; round: number; value: number };
export type TradeSideData = { team_id: string; owner_name: string; team_name?: string | null; avatar?: string | null; cap_space: number; cap_by_year?: CapYear[]; players: TradeAsset[]; picks: TradePick[] };
export type TradeWindow = { open: boolean; deadline_week: number | null; reopens_after_week: number; reopens_on?: string | null; reopens_label?: string | null; message: string | null };
// Past the deadline the server sends only enabled/window/season (the app shows the closed screen).
// cap_dollar_value: one dollar of cap space on the GM read's value scale (players and picks use the same scale).
export type TradeBuilder = { enabled: boolean; window?: TradeWindow; season?: number; sleeper_league_id: string; salary_cap: number; cap_dollar_value?: number; me: TradeSideData; them: TradeSideData; add: string | null };
export type OfferPiece = { kind: 'player' | 'pick' | 'cap'; amount?: number; season?: number | null; player_id: string | null; contract_id: string | null; pick_id: string | null; name: string; pos: string; nfl_team: string };
export type Offer = {
  id: string; partner: string; partner_team_id: string; you_get: OfferPiece[]; you_give: OfferPiece[]; note: string | null;
  created_at: string; status: string; decided_at: string | null; is_counter: boolean; line?: string; sent_by_you?: boolean;
};
export type BidPlayer = { player_id: string; name: string; pos: string; nfl_team: string };
export type Bid = { id: string; player: BidPlayer; bid: number; drop: BidPlayer | null; runs: string | null; process_at: string };
// A processed bid in Results: every bid on that player in that run, highest first.
export type BidResult = { kind: 'bid'; id: string; status: 'won' | 'lost' | 'failed'; line: string; player: BidPlayer; bid: number;
  bids: { owner: string; bid: number; won: boolean; mine: boolean }[]; decided_at: string };
export type TradeResult = Offer & { kind: 'trade'; line: string; sent_by_you: boolean };
export type Transactions = { enabled: boolean; trades_open?: boolean; needs_answer: Offer[]; sent: Offer[]; bids: Bid[]; results: (TradeResult | BidResult)[]; pending: number };
// The Bid / Add sheet for one free agent, and the Drop confirm (players carries each drop's dead cap).
export type WaiverSheet = {
  enabled: boolean;
  season: number;
  faab_left: number; // older servers: FAAB; now cap space left, floored at $0
  cap_left?: number; // cap space left this season (can be negative): what a bid comes out of (from 2026-12)
  salary_cap?: number;
  roster_count?: number;
  roster_slots?: number;
  free_agency_open: boolean;
  next_run: string;
  my_bid: { id: string; bid: number; drop_player_id: string | null } | null;
  roster_full: boolean;
  locked: boolean;
  players: (BidPlayer & { salary: number; dead_cap_text: string; designation: 'taxi' | 'ir' | null; locked: boolean;
    dead_cap: { this_season: number; total: number; through: number | null; by_season?: { season: number; amount: number; salary: number }[] } })[];
};

// Settings (behind the initials circle on Home).
export type OwnerProfile = { display_name: string; team_name: string; team_abbr: string; picture_url: string | null };
export type GmPrefs = { answer_length: 'short' | 'detailed'; team_plan: 'auto' | 'contend' | 'rebuild' };
export type TeamPeople = {
  co_owners: { user_id: string; email: string | null; is_me: boolean }[];
  invites: { id: string; email: string; expires_at: string | null }[];
  can_invite: boolean;
};
export type MySettings = {
  email: string | null; role: string; is_commissioner: boolean; is_co_owner: boolean; team_id: string;
  profile: OwnerProfile; gm: GmPrefs; people: TeamPeople;
  // Only when I'm in more than one league (the test copy). teams: in an open test league I run, every team I can play as.
  leagues?: LeagueChoice[];
};
export type LeagueChoice = {
  league_id: string; name: string; is_test: boolean; active: boolean;
  teams: { team_id: string; name: string; mine: boolean }[];
};
export type RulesView = { groups: { title: string; rows: [string, string][] }[]; house_rules: string | null };

// Settings > Commissioner.
export type CommishTeam = {
  team_id: string; owner_name: string; team_name: string; team_abbr?: string; avatar?: string | null;
  people: { user_id: string; email: string | null; role: string }[];
  invites: { id: string; email: string; role: string }[];
};
export type CommishHome = { season: number; activity?: boolean; teams: CommishTeam[]; switch: { enabled: boolean; armed?: boolean; test?: boolean; own_from_week: number | null; went_live_at?: string | null } };
export type CommishField = { key: string; label: string; kind: 'money' | 'int' | 'pct' | 'bool' | 'text'; value: number | string | boolean | null };
export type ScoringRow = { group: string; rule: string; key: string; points: number };
export type CommishRules = { fields: CommishField[]; scoring: ScoringRow[] };
export type DropPreview = { player_id: string; team_name: string; salary: number; years_left: number; dead_cap: number; dead_cap_pct: number };
export type ContractFix = { contract_id: string; team_id: string; end_season: number; seasons: { season: number; salary: number }[] };

// Owner activity (/commissioner/activity): only for the league owner's account.
export type ActStep = { at: string; t: string; name: string; kind: string; secs: number; detail?: { x?: number; y?: number; dir?: string; to_x?: number; to_y?: number } };
export type ActSession = { owner: string; user_id: string; source: string; start: string; minutes: number; steps: ActStep[]; frames: { at: string; path: string }[] };
export type ActOwner = {
  user_id: string; name: string; team: string | null; last_seen: string | null; days_since: number | null; days_active: number; sessions: number;
  minutes: number; app_share: number | null; build: string | null; actions: number; gm_questions: number; gm_cost: number;
  favorite_first_move: string | null; taps: number; app_opens: number; push_opens: number;
  device: { os?: string; idiom?: string; version?: string; build?: string; tz?: string; width?: number; height?: number; font_scale?: number } | null;
};
export type ActCount = { name: string; count: number };
export type ActPeriod = { period: string; owners: number; sessions: number; minutes: number; page_visits: number; actions: number;
  visits: ActCount[]; top_actions: ActCount[]; top_flows: { path: string; count: number }[] };
export type Activity = {
  days: number; tz: string; by: 'day' | 'week' | 'month'; periods: ActPeriod[];
  totals: { owners: number; active_today: number; active_7d: number; active_30d: number; sessions: number; median_session_min: number; minutes: number;
    sessions_per_owner_day: number; actions: number; gm_questions: number; gm_cost: number; errors: number; push_opens: number; taps: number; swipes: number; app_opens: number };
  daily: { date: string; owners: number; sessions: number; minutes: number }[];
  screens: { name: string; opens: number; minutes: number; owners: number; avg_secs: number; app: number; web: number }[];
  actions: { name: string; count: number; owners: number }[];
  unused: { screens: string[]; actions: string[]; rare_screens: string[] };
  paths: { pairs: { path: string; count: number }[]; starts: { path: string; count: number }[] };
  first_moves: ActCount[]; heatmap: number[][]; hours: number[];
  weekdays: { day: string; events: number; avg_owners: number; top_screens: string[]; top_actions: string[] }[];
  owners: ActOwner[]; quiet: string[]; builds: { build: string; owners: number }[]; gm_topics: { topic: string; count: number }[];
  errors: ActCount[]; sessions: ActSession[]; taps: { name: string; count: number; spots: number[][] }[]; platforms: Record<string, number>;
};

// Prospect Power Rankings (/prospects/rankings): the weekly GM article on the next rookie class.
export type Prospect = {
  rank: number; athlete_id: string; name: string; pos: 'QB' | 'RB' | 'WR' | 'TE'; school: string; size: string; line: string;
  role: string; tags: string[]; mock: string; boards: string; text: string; photo: string; move: 'up' | 'down' | 'new' | 'same'; was: number | null;
};
export type ProspectEdition = {
  date: string; season: number; number: number; headline: string; dek: string; lede: string; players: Prospect[];
  sources: { title: string; url: string }[];
};
export type ProspectPage = { edition: ProspectEdition | null; starred: string[] };

// League History (Settings > History): every season since the league began, computed from our own tables.
export type HistoryFinish = { season: number; rank: number; playoff: number | null };
export type HistoryOwner = {
  name: string; titles: number; finals: number; playoffs: number; seasons: number; w: number; l: number; sp: number; t5: number;
  pf: number; pa: number; avg_finish: number; best_finish: number; playoff_w: number; playoff_l: number;
  best_week: { points: number; season: number; week: number }; finishes: HistoryFinish[];
};
export type HistoryChampion = {
  season: number; in_progress?: boolean; leader?: string; note?: string; champion?: string; runner_up?: string; third?: string | null;
  score?: number | null; opp_score?: number | null; seed?: number; record?: string; roster?: { name: string; position: string; started?: boolean; player_id?: string | null }[];
};
export type HistoryTableRow = { rank: number; name: string; sp: number; w: number; l: number; t5: number; pf: number; pa: number; playoff: number | null };
export type HistoryGame = { season: number; week: number; pts: number; opp: number; won: boolean | null; playoff: boolean };
export type HistoryPair = { w: number; l: number; pf: number; pa: number; games: HistoryGame[] };
export type HistoryRecord = { label: string; name: string; value: string; detail: string; group?: string; player_id?: string | null };
export type HistoryTradeGrade = {
  owner: string; wins: number; grade: string; par: number; cap: number; proj: number; fair_share: number | null; settling: boolean;
  pieces: { name: string; par: number; cap: number; weeks: number; still: boolean }[];
};
export type HistoryTrade = { key?: string; season: number; week: number; date: string; summary?: string | null;
  sides: { owner: string; gets: string[]; ids?: (string | null)[]; grade?: HistoryTradeGrade | null }[] };
export type HistoryRing = { name: string; position: string; player_id?: string | null; count: number; started: number; wins: { season: number; owner: string; started: boolean }[] };
export type HistoryPick = { pick: string; overall: number; owner: string; player: string; pos: string; player_id?: string | null };
export type LeagueHistory = {
  league: string; first_season: number; seasons: number[]; me: string;
  owners: Record<string, { team_name: string | null; team_abbr: string | null }>;
  champions: HistoryChampion[]; alltime: HistoryOwner[]; tables: Record<string, HistoryTableRow[]>;
  h2h: Record<string, Record<string, HistoryPair>>; records: HistoryRecord[]; rings?: HistoryRing[]; trades: HistoryTrade[]; drafts: Record<string, HistoryPick[]>;
  awards?: SeasonAwards[];
};
// History > Awards (api/season_awards.py): one entry per finished, revealed season, newest first.
export type AwardWho = { name: string; team?: string; value: string; detail?: string; tag?: string; player_id?: string };
export type SeasonAward = {
  key: string; icon: string; label: string; sheet?: 'contracts'; win: AwardWho; runner?: AwardWho;
  pieces?: { owner: string; gets: string[]; tone: 'good' | 'bad' | 'even' }[];
};
export type AwardContract = { name: string; who: string; salary: string; pts: string; value: string; player_id?: string };
export type SeasonAwards = {
  season: number; columns: string[];
  moy: { name: string; team: string; grade: string; score: string; parts: [string, string][]; runner: string } | null;
  managers: { name: string; grade: string; pts: string; parts: string[] }[];
  groups: { title: string; awards: SeasonAward[] }[];
  contracts: { best: AwardContract[]; worst: AwardContract[] };
};
