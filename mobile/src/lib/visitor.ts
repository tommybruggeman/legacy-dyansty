import AsyncStorage from '@react-native-async-storage/async-storage';
import Constants from 'expo-constants';
import { AppState, Platform } from 'react-native';

// Anonymous usage while nobody is signed in (people who found the app but aren't in the league yet): screens, time,
// sign-in tries (the email's domain only, never the email or password) and the optional "How did you find us?".
// Goes only to our own Legacy API (POST /visitor/events). Nothing here may ever block or break the app.

const API_URL = (process.env.EXPO_PUBLIC_API_URL ?? '').replace(/\/$/, '');
const KEY = 'legacy.install_id';
const FOUND_KEY = 'legacy.found_answered';

type VisitorEvent = { kind: string; screen?: string; seconds?: number; at: string; detail?: Record<string, unknown> };
let queue: VisitorEvent[] = [];
let installId: string | null = null;
let timer: ReturnType<typeof setInterval> | null = null;

function newId() {
  const hex = () => Math.floor(Math.random() * 0x10000).toString(16).padStart(4, '0');
  return `${hex()}${hex()}-${hex()}-${hex()}-${hex()}-${hex()}${hex()}${hex()}${Date.now().toString(16).slice(-4)}`;
}

async function id(): Promise<string> {
  if (installId) return installId;
  try {
    installId = await AsyncStorage.getItem(KEY);
    if (!installId) {
      installId = newId();
      await AsyncStorage.setItem(KEY, installId);
    }
  } catch {
    installId = installId ?? newId();
  }
  return installId;
}

function profile() {
  const c = (Platform.constants ?? {}) as { osVersion?: string; interfaceIdiom?: string; Model?: string };
  let tz: string | undefined;
  let locale: string | undefined;
  try {
    const o = Intl.DateTimeFormat().resolvedOptions();
    tz = o.timeZone;
    locale = o.locale;
  } catch {
    // older engines
  }
  return {
    build: String(Constants.nativeBuildVersion ?? ''), version: String(Constants.nativeAppVersion ?? ''),
    os: `${Platform.OS} ${c.osVersion ?? Platform.Version}`, device: c.interfaceIdiom ?? Platform.OS, tz, locale,
  };
}

export function visit(kind: string, detail?: Record<string, unknown>, screen = '/sign-in', seconds = 0) {
  queue.push({ kind, screen, seconds, at: new Date().toISOString(), detail });
  if (queue.length > 200) queue = queue.slice(-200);
}

// Sends what's queued. token: right after a sign-in, so the server can tie this install to the account.
export async function flushVisits(token?: string) {
  if (!API_URL || queue.length === 0) return;
  const batch = queue;
  queue = [];
  try {
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (token) headers.Authorization = `Bearer ${token}`;
    const res = await fetch(`${API_URL}/visitor/events`, { method: 'POST', headers, body: JSON.stringify({ install_id: await id(), profile: profile(), events: batch }) });
    if (!res.ok) throw new Error(String(res.status));
  } catch {
    queue = [...batch, ...queue].slice(-200);
  }
}

// While the sign-in screen is up: an app_open, time on the screen, and a send every 20 seconds and on leaving.
export function startVisit(): () => void {
  let since = Date.now();
  const close = () => {
    const seconds = Math.round((Date.now() - since) / 1000);
    if (seconds > 0) visit('screen', undefined, '/sign-in', Math.min(seconds, 3600));
    since = Date.now();
  };
  visit('app_open');
  flushVisits();
  timer = setInterval(() => flushVisits(), 20_000);
  const sub = AppState.addEventListener('change', (s) => {
    if (s === 'active') {
      since = Date.now();
      visit('app_open');
    } else {
      close();
      visit('app_close');
      flushVisits();
    }
  });
  return () => {
    close();
    sub.remove();
    if (timer) clearInterval(timer);
    timer = null;
    flushVisits();
  };
}

export async function foundAnswered(): Promise<boolean> {
  try {
    return (await AsyncStorage.getItem(FOUND_KEY)) === '1';
  } catch {
    return false;
  }
}

export function answerFound(via: string, words: string) {
  visit('found', { via, words: words.trim().slice(0, 200) });
  AsyncStorage.setItem(FOUND_KEY, '1').catch(() => undefined);
  flushVisits();
}
