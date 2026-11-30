import { useEffect } from 'react';
import { AppState } from 'react-native';
import * as Updates from 'expo-updates';

// Load a new over-the-air update on the open where it's found, instead of the next one (Tommy, 2026-11-30:
// the "close and reopen twice" step kept hiding fixes). Checks on launch and whenever the app comes back to
// the front (at most once a minute); if a newer update exists it downloads it and restarts the JS right away.
const MIN_GAP_MS = 60_000;
let lastCheck = 0;
let busy = false;

async function checkNow() {
  if (__DEV__ || !Updates.isEnabled || busy || Date.now() - lastCheck < MIN_GAP_MS) return;
  busy = true;
  lastCheck = Date.now();
  try {
    const found = await Updates.checkForUpdateAsync();
    if (!found.isAvailable) return;
    const got = await Updates.fetchUpdateAsync();
    if (got.isNew) await Updates.reloadAsync();
  } catch {
    // offline or the update server is down: keep running what we have
  } finally {
    busy = false;
  }
}

export function useLiveUpdates() {
  useEffect(() => {
    checkNow();
    const sub = AppState.addEventListener('change', (state) => {
      if (state === 'active') checkNow();
    });
    return () => sub.remove();
  }, []);
}

// "update 3ef0fdf1 · Nov 29, 8:27 PM" for Settings, or "built-in" when running the code built into the app.
export function updateLabel(): string {
  if (!Updates.updateId || Updates.isEmbeddedLaunch) return 'built-in';
  const when = Updates.createdAt ? Updates.createdAt.toLocaleDateString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';
  return `update ${Updates.updateId.slice(0, 8)}${when ? ` · ${when}` : ''}`;
}
