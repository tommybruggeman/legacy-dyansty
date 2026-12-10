// App Store capture mode: the simulator build that takes the store images (EXPO_PUBLIC_STORE_DEMO=1,
// set only by .github/workflows/app-store.yml) swaps every owner and team name for a made-up one and drops
// owner photos, so no league member's name or picture ends up on the public store page.
// Real builds never set the flag, so this does nothing there.

export const STORE_DEMO = process.env.EXPO_PUBLIC_STORE_DEMO === '1';

const OWNERS = ['Alex', 'Jordan', 'Casey', 'Riley', 'Taylor', 'Morgan', 'Drew', 'Jamie', 'Sam', 'Avery', 'Quinn', 'Devon', 'Kai', 'Reese', 'Blake', 'Parker'];
const TEAMS = ['Gridiron Kings', 'Fourth & Long', 'Red Zone Rebels', 'Blitz Brigade', 'Hail Mary Heroes', 'Two Minute Drill',
  'Pocket Passers', 'End Zone Elite', 'Sunday Legends', 'Goal Line Stand', 'Audible Kings', 'Play Action Pros',
  'Dynasty Dynamos', 'Cap Space Sharks', 'Waiver Wire Wolves', 'Prime Time Ballers'];

const owners = new Map<string, string>();
const teams = new Map<string, string>();

const OWNER_KEYS = new Set(['owner_name', 'owner', 'opponent', 'partner', 'display_name', 'original_owner', 'current_owner', 'via', 'manager']);
const TEAM_KEYS = new Set(['team_name']);
const PHOTO_KEYS = new Set(['avatar', 'avatar_url', 'photo', 'photos', 'photo_url', 'image']);
const PLAYER_HINTS = ['pos', 'position', 'player_id', 'nfl_team'];

function fake(map: Map<string, string>, list: string[], real: string): string {
  const key = real.trim();
  if (!key) return real;
  let out = map.get(key);
  if (!out) {
    out = list[map.size % list.length] + (map.size >= list.length ? ` ${Math.floor(map.size / list.length) + 1}` : '');
    map.set(key, out);
  }
  return out;
}

function abbr(name: string): string {
  return name.split(/[\s&]+/).filter(Boolean).map((w) => w[0]).join('').slice(0, 3).toUpperCase();
}

function isTeamLike(obj: Record<string, unknown>): boolean {
  if (PLAYER_HINTS.some((k) => k in obj)) return false;
  return 'roster_id' in obj || 'team_id' in obj || 'avatar' in obj || 'is_me' in obj || 'is_mine' in obj
    || 'score' in obj || 'projected' in obj || 'record' in obj || 'seed' in obj;
}

// Pass 1: learn every real owner and team name in the response.
function learn(value: unknown): void {
  if (Array.isArray(value)) { value.forEach(learn); return; }
  if (!value || typeof value !== 'object') return;
  const obj = value as Record<string, unknown>;
  for (const [k, v] of Object.entries(obj)) {
    if (typeof v === 'string' && v.trim()) {
      if (OWNER_KEYS.has(k)) fake(owners, OWNERS, v);
      else if (TEAM_KEYS.has(k)) fake(teams, TEAMS, v);
      else if (k === 'name' && isTeamLike(obj) && !teams.has(v.trim())) fake(owners, OWNERS, v);
    } else if (v && typeof v === 'object') learn(v);
  }
}

function escape(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

// Swaps known names inside free text (GM answers, recaps). A one-word owner name followed by a capitalised
// word is left alone, so an owner called "Josh" never turns "Josh Allen" into someone else.
function scrubText(text: string): string {
  let out = text;
  const all = [...teams.entries(), ...owners.entries()].sort((a, b) => b[0].length - a[0].length);
  for (const [real, made] of all) {
    if (real.length < 3 || !out.includes(real)) continue;
    const oneWord = !/\s/.test(real);
    out = out.replace(new RegExp(`(?<![\\w])${escape(real)}(?![\\w])${oneWord ? '(?!\\s+[A-Z])' : ''}`, 'g'), made);
  }
  return out;
}

// Pass 2: replace.
function swap(value: unknown, key?: string, parent?: Record<string, unknown>): unknown {
  if (Array.isArray(value)) return value.map((v) => swap(v, key, parent));
  if (typeof value === 'string') {
    if (key && OWNER_KEYS.has(key)) return owners.get(value.trim()) ?? value;
    if (key && TEAM_KEYS.has(key)) return teams.get(value.trim()) ?? value;
    if (key === 'team_abbr' && parent && typeof parent.team_name === 'string') return abbr(teams.get(parent.team_name.trim()) ?? parent.team_name);
    if (key === 'name' && parent && isTeamLike(parent)) return owners.get(value.trim()) ?? teams.get(value.trim()) ?? value;
    return scrubText(value);
  }
  if (!value || typeof value !== 'object') return value;
  const obj = value as Record<string, unknown>;
  const out: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(obj)) {
    out[k] = PHOTO_KEYS.has(k) ? (Array.isArray(v) ? [] : null) : swap(v, k, obj);
  }
  return out;
}

export function disguise<T>(body: T): T {
  if (!STORE_DEMO || body == null) return body;
  learn(body);
  return swap(body) as T;
}

export function disguiseName(kind: 'owner' | 'team', real: string | null): string | null {
  if (!STORE_DEMO || !real) return real;
  return kind === 'owner' ? fake(owners, OWNERS, real) : fake(teams, TEAMS, real);
}
