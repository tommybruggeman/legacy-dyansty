import { track } from './telemetry';
import * as Notifications from 'expo-notifications';
import { router } from 'expo-router';
import { Platform } from 'react-native';

import { apiSend } from './api';
import { markOpenedByLink } from './freshStart';

// League alerts come straight from our server through Apple (no Expo push service): this phone's Apple device
// token goes to POST /me/push-token with the phone's time zone (for quiet hours, 11 PM to 8 AM).

// Alerts show while the app is open too.
Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: true, shouldSetBadge: false }),
});

function timeZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone;
  } catch {
    return undefined;
  }
}

// Ask once for permission and hand this phone's token to the server. Quietly does nothing if the owner says no.
export async function registerForPush(): Promise<void> {
  if (Platform.OS !== 'ios') return;
  try {
    let { status } = await Notifications.getPermissionsAsync();
    if (status !== 'granted') status = (await Notifications.requestPermissionsAsync()).status;
    if (status !== 'granted') return;
    const { data: token } = await Notifications.getDevicePushTokenAsync();
    if (typeof token !== 'string' || !token) return;
    await apiSend('POST', '/me/push-token', { token, platform: Platform.OS, tz: timeZone() });
  } catch {
    // Alerts are a nice-to-have: never block the app on them.
  }
}

// On every launch: refresh the token only if the owner already said yes. Never shows Apple's prompt;
// that comes from askForAlertsOnHome, once Home has loaded.
export async function registerIfAllowed(): Promise<void> {
  if (await alertsAllowed()) await registerForPush();
}

// Whether Apple's prompt can still be shown (the owner hasn't answered it yet).
export async function canAskForAlerts(): Promise<boolean> {
  if (Platform.OS !== 'ios') return false;
  try {
    const { status, canAskAgain } = await Notifications.getPermissionsAsync();
    return status === 'undetermined' && canAskAgain !== false;
  } catch {
    return false;
  }
}

// Home, once it has loaded: show Apple's "Allow notifications?" popup if the owner hasn't answered it yet.
// Apple only ever shows it once; after that, alerts are turned on or off in iPhone Settings.
export async function askForAlertsOnHome(): Promise<void> {
  if (await canAskForAlerts()) await registerForPush();
}

export async function alertsAllowed(): Promise<boolean> {
  try {
    return (await Notifications.getPermissionsAsync()).status === 'granted';
  } catch {
    return false;
  }
}

function urlOf(response: Notifications.NotificationResponse | null): string | null {
  if (!response) return null;
  const { content, trigger } = response.notification.request;
  const fromData = (content.data as { url?: unknown } | undefined)?.url;
  if (typeof fromData === 'string' && fromData) return fromData;
  const payload = (trigger as { payload?: { url?: unknown; body?: { url?: unknown } } } | null)?.payload;
  const raw = payload?.url ?? payload?.body?.url;
  return typeof raw === 'string' && raw ? raw : null;
}

function kindOf(response: Notifications.NotificationResponse): string | null {
  const { content, trigger } = response.notification.request;
  const fromData = (content.data as { kind?: unknown } | undefined)?.kind;
  const payload = (trigger as { payload?: { kind?: unknown; body?: { kind?: unknown } } } | null)?.payload;
  const raw = fromData ?? payload?.kind ?? payload?.body?.kind;
  return typeof raw === 'string' && raw ? raw.slice(0, 40) : null;
}

const seenResponses = new Set<string>();

// Tapping an alert opens the page it's about (lineup, box score, Activity, Transactions...).
export function listenForTaps(): () => void {
  const open = (response: Notifications.NotificationResponse | null) => {
    const url = urlOf(response);
    if (response && !seenResponses.has(response.notification.request.identifier)) {
      seenResponses.add(response.notification.request.identifier);
      track('push_open', { to: url ?? null, alert: kindOf(response) }, url ?? '/');
    }
    if (url) {
      markOpenedByLink();
      router.push(url as never);
    }
  };
  Notifications.getLastNotificationResponseAsync().then(open).catch(() => {});
  const sub = Notifications.addNotificationResponseReceivedListener(open);
  return () => sub.remove();
}
