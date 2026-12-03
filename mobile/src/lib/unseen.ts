import AsyncStorage from '@react-native-async-storage/async-storage';
import { useEffect, useState } from 'react';

import { type Transactions } from './api';

// The red number on the My Team tab (Tommy, 2026-12-03): moves you haven't opened yet. A trade offer waiting on
// your answer, or a result (bid won or lost, trade accepted or declined), counts until you open Transactions.
// Seen ids live on the phone only; opening Transactions marks everything on it seen.
const KEY = 'moves_seen_v1';
const KEEP = 300; // newest ids kept, so the list never grows without end
let seen: Set<string> | null = null;
const listeners = new Set<() => void>();

async function load(): Promise<Set<string>> {
  if (seen) return seen;
  try {
    seen = new Set(JSON.parse((await AsyncStorage.getItem(KEY)) ?? '[]') as string[]);
  } catch {
    seen = new Set();
  }
  return seen;
}

// What counts: offers that need my answer, and every result from the last 7 days.
export const moveIds = (t: Transactions | null | undefined): string[] =>
  t?.enabled ? [...t.needs_answer.map((o) => `offer:${o.id}`), ...t.results.map((r) => `${r.kind}:${r.id}:${r.status}`)] : [];

export async function markSeen(ids: string[]) {
  const s = await load();
  const before = s.size;
  ids.forEach((id) => s.add(id));
  if (s.size === before) return;
  const keep = [...s].slice(-KEEP);
  seen = new Set(keep);
  AsyncStorage.setItem(KEY, JSON.stringify(keep)).catch(() => {});
  listeners.forEach((l) => l());
}

export const seenLoaded = () => seen != null;

// The ids in `t` not opened yet (empty until the stored list has loaded).
export function useUnseen(t: Transactions | null | undefined): Set<string> {
  const [, bump] = useState(0);
  useEffect(() => {
    const l = () => bump((n) => n + 1);
    listeners.add(l);
    load().then(l);
    return () => { listeners.delete(l); };
  }, []);
  if (!seen) return new Set();
  return new Set(moveIds(t).filter((id) => !seen!.has(id)));
}
