import { router } from 'expo-router';
import { useEffect } from 'react';
import { Linking } from 'react-native';

import { onLongReturn } from './api';

// After a long gap (6+ hours away, or a new day) the app opens on Home again, like a fresh start, instead of
// the page that was left open days ago. Pages reload behind the loader (lib/api). An alert tap or a link
// (the lock screen widget) still opens where it points: those count for a few seconds.
let linkedAt = 0;
export function markOpenedByLink() {
  linkedAt = Date.now();
}

export function useFreshStart(signedIn: boolean) {
  useEffect(() => {
    if (!signedIn) return undefined;
    const link = Linking.addEventListener('url', markOpenedByLink);
    const off = onLongReturn(() => {
      // The link usually lands just after the app wakes, so wait a beat before deciding.
      setTimeout(() => {
        if (Date.now() - linkedAt < 3_000) return;
        try {
          if (router.canDismiss()) router.dismissAll();
          router.navigate('/');
        } catch {
          // Navigation not ready yet (app still starting): it already opens on Home.
        }
      }, 300);
    });
    return () => {
      link.remove();
      off();
    };
  }, [signedIn]);
}
