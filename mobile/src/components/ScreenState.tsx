import { router, usePathname, type ErrorBoundaryProps } from 'expo-router';
import { useEffect, useRef, useState } from 'react';
import { Animated, Easing, StyleSheet, Text, View } from 'react-native';
import { Pressable } from './Pressable';

import { supabase } from '../lib/supabase';
import { reportCrash } from '../lib/telemetry';
import { colors } from '../lib/theme';

// Loading (Tommy, 2026-11-30): a gold spinning ring with "Loading <page>…" under it, centered on the page.
// A slow refresh still fades the saved page instead (Screen, ui.tsx).
export const SLOW_MS = 3000;

export function useSlow(loading: boolean) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    if (!loading) return setSlow(false);
    const timer = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(timer);
  }, [loading]);
  return slow;
}

export function Loading({ label }: { label?: string }) {
  const spin = useRef(new Animated.Value(0)).current;
  useEffect(() => {
    const loop = Animated.loop(Animated.timing(spin, { toValue: 1, duration: 900, easing: Easing.linear, useNativeDriver: true }));
    loop.start();
    return () => loop.stop();
  }, [spin]);
  const rotate = spin.interpolate({ inputRange: [0, 1], outputRange: ['0deg', '360deg'] });
  return (
    <View style={styles.center}>
      <Animated.View style={[styles.ring, { transform: [{ rotate }] }]} />
      <Text style={styles.loadingText}>{label ? `Loading ${label}…` : 'Loading…'}</Text>
    </View>
  );
}

export function ErrorState({ message, onRetry }: { message: string; onRetry: () => void }) {
  // Signed in, but the commissioner hasn't linked this login to a team yet (e.g. signed up without the invite link).
  if (message.includes("isn't linked to")) {
    return (
      <View style={styles.center}>
        <Text style={styles.title}>You’re not on a team yet</Text>
        <Text style={styles.error}>
          Open the invite link your commissioner emailed you, using this same email. Once it’s accepted, your team shows up here.
        </Text>
        <View style={styles.actions}>
          <Pressable onPress={onRetry} style={styles.retry}>
            <Text style={styles.retryText}>Check again</Text>
          </Pressable>
          <Pressable onPress={() => supabase.auth.signOut()} style={styles.retry}>
            <Text style={styles.retryText}>Sign out</Text>
          </Pressable>
        </View>
      </View>
    );
  }
  return (
    <View style={styles.center}>
      <Text style={styles.error}>{message}</Text>
      <Pressable onPress={onRetry} style={styles.retry}>
        <Text style={styles.retryText}>Try again</Text>
      </Pressable>
    </View>
  );
}

// Shown instead of crashing the app when a screen throws while drawing.
// Route files re-export it as ErrorBoundary; the message helps us find the bug.
export function ScreenError({ error, retry }: ErrorBoundaryProps) {
  const pathname = usePathname();
  useEffect(() => {
    reportCrash(error, pathname);
  }, [error, pathname]);
  return (
    <View style={styles.center}>
      <Text style={styles.title}>This page hit a snag</Text>
      <Text style={styles.error}>{error.message}</Text>
      <View style={styles.actions}>
        <Pressable onPress={retry} style={styles.retry}>
          <Text style={styles.retryText}>Try again</Text>
        </Pressable>
        {router.canGoBack() ? (
          <Pressable onPress={() => router.back()} style={styles.retry}>
            <Text style={styles.retryText}>Go back</Text>
          </Pressable>
        ) : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  ring: { width: 64, height: 64, borderRadius: 32, borderWidth: 5, borderColor: colors.line, borderTopColor: colors.gold },
  loadingText: { marginTop: 20, color: colors.muted, fontSize: 18, fontWeight: '700' },
  title: { color: colors.text, fontSize: 17, fontWeight: '800', marginBottom: 8 },
  actions: { flexDirection: 'row', gap: 16 },
  center: { flex: 1, alignItems: 'center', justifyContent: 'center', padding: 24, backgroundColor: colors.bg },
  error: { color: colors.muted, fontSize: 15, textAlign: 'center' },
  retry: { marginTop: 12, padding: 10 },
  retryText: { color: colors.gold, fontSize: 15, fontWeight: '700' },
});
