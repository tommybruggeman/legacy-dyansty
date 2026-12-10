import Constants from 'expo-constants';
import { useEffect, useState } from 'react';
import { AppState, Linking, StyleSheet, Text, View } from 'react-native';

import { Pressable } from './Pressable';
import { colors } from '../lib/theme';

// Screen changes reach phones over the air, but a change to the app's native code needs a new App Store version.
// The server names the oldest build still allowed (GET /app/version, api/app_version.py); a phone below it shows
// this page instead of the app until the owner updates. If the check can't reach the server, nothing is blocked.
const API_URL = (process.env.EXPO_PUBLIC_API_URL ?? '').replace(/\/$/, '');
const STORE_URL = 'https://apps.apple.com/app/id6827836037';
const MIN_GAP_MS = 5 * 60_000;

// The build number of the installed binary (not of the over-the-air update, which carries the newest app.json).
function installedBuild(): number {
  const n = parseInt(String(Constants.nativeBuildVersion ?? ''), 10);
  return Number.isFinite(n) ? n : 0;
}

export function StoreUpdateGate() {
  const [store, setStore] = useState<string | null>(null);

  useEffect(() => {
    if (__DEV__ || !API_URL) return;
    let last = 0;
    const check = () => {
      if (Date.now() - last < MIN_GAP_MS) return;
      last = Date.now();
      const build = installedBuild();
      if (!build) return;
      fetch(`${API_URL}/app/version`)
        .then((r) => (r.ok ? r.json() : null))
        .then((v: { min_build?: number; store_url?: string } | null) => {
          if (v && typeof v.min_build === 'number') setStore(build < v.min_build ? v.store_url || STORE_URL : null);
        })
        .catch(() => {});
    };
    check();
    const sub = AppState.addEventListener('change', (s) => { if (s === 'active') check(); });
    return () => sub.remove();
  }, []);

  if (!store) return null;
  return (
    <View style={styles.page}>
      <Text style={styles.title}>Update Legacy Dynasty</Text>
      <Text style={styles.body}>This version is too old for the league. Get the new one from the App Store to keep playing.</Text>
      <Pressable onPress={() => Linking.openURL(store).catch(() => {})} style={styles.button}>
        <Text style={styles.buttonText}>Open the App Store</Text>
      </Pressable>
    </View>
  );
}

const styles = StyleSheet.create({
  page: { position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, zIndex: 1000, backgroundColor: colors.bg, alignItems: 'center', justifyContent: 'center', padding: 32 },
  title: { color: colors.text, fontSize: 24, fontWeight: '800', textAlign: 'center', marginBottom: 12 },
  body: { color: colors.muted, fontSize: 16, lineHeight: 22, textAlign: 'center', marginBottom: 28 },
  button: { backgroundColor: colors.gold, borderRadius: 999, paddingVertical: 14, paddingHorizontal: 28 },
  buttonText: { color: colors.bg, fontSize: 16, fontWeight: '800' },
});
