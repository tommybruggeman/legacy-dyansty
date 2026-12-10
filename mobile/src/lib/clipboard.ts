import { requireOptionalNativeModule } from 'expo';

// Screenshot paste needs expo-clipboard's native code, which App Store 1.0.1 (build 115) doesn't have.
// Those phones still get every over-the-air update (see .github/workflows/app-update.yml), so the module is only
// loaded when the app binary includes it; otherwise paste is simply hidden. Importing expo-clipboard directly
// would crash the whole app on those phones.
type ClipboardModule = typeof import('expo-clipboard');

export const Clipboard: ClipboardModule | null = requireOptionalNativeModule('ExpoClipboard')
  ? (require('expo-clipboard') as ClipboardModule)
  : null;
