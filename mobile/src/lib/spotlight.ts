import { requireOptionalNativeModule } from 'expo';

// Makes iPhone home-screen search find the app for these words, not only "Legacy" (the name under the icon).
// Tommy's list (2026-12-10): legacy, dynasty, fantasy, football, and "fantasy football" as one search term.
// iOS shows app-indexed results once at least 4 letters are typed.
export const SEARCH_WORDS = ['legacy', 'dynasty', 'fantasy', 'football', 'fantasy football', 'fantasyfootball'];

// The native side (modules/legacy-spotlight) is only in App Store builds from 1.0.3 build 128 on. Older builds
// still get every over-the-air update, so the module is loaded only when the binary has it.
type SpotlightModule = {
  indexApp(id: string, title: string, details: string, keywords: string[]): Promise<void>;
};
const Spotlight = requireOptionalNativeModule<SpotlightModule>('LegacySpotlight');

let done = false;
export function addToPhoneSearch() {
  if (done || !Spotlight) return;
  done = true;
  // Same id every time, so it replaces itself instead of piling up.
  Spotlight.indexApp('legacy-dynasty-app', 'Legacy Dynasty', 'Fantasy football dynasty league', SEARCH_WORDS).catch(() => {
    done = false;
  });
}
