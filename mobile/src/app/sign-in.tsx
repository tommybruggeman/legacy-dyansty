import { useEffect, useState } from 'react';
import { ActivityIndicator, Image, KeyboardAvoidingView, Linking, Platform, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { Pressable } from '../components/Pressable';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { SUPPORT_URL, WEBSITE } from '../lib/links';
import { supabase } from '../lib/supabase';
import { colors } from '../lib/theme';
import { answerFound, flushVisits, foundAnswered, startVisit, visit } from '../lib/visitor';


// Same email and password owners use on the website.
export default function SignIn() {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const insets = useSafeAreaInsets();
  const ready = !!email.trim() && !!password && !busy;
  // "How did you find us?" for people who aren't in the league yet (asked once, optional).
  const [askFound, setAskFound] = useState(false);
  const [foundOpen, setFoundOpen] = useState(false);
  const [via, setVia] = useState<string | null>(null);
  const [words, setWords] = useState('');
  const [thanks, setThanks] = useState(false);

  useEffect(() => {
    const stop = startVisit();
    foundAnswered().then((done) => setAskFound(!done));
    return stop;
  }, []);

  function sendFound() {
    if (!via) return;
    answerFound(via, words);
    setThanks(true);
    setFoundOpen(false);
  }

  async function signIn() {
    if (!ready) return;
    setBusy(true);
    setError(null);
    const { data, error } = await supabase.auth.signInWithPassword({ email: email.trim(), password });
    // Only the email's domain is kept (e.g. gmail.com), never the address or the password.
    visit('sign_in', { ok: !error, domain: email.trim().split('@')[1]?.toLowerCase().slice(0, 60) ?? '', reason: error ? (error.message === 'Invalid login credentials' ? 'wrong' : 'other') : undefined });
    flushVisits(data.session?.access_token);
    if (error) setError(error.message === 'Invalid login credentials' ? 'That email and password don’t match.' : error.message);
    setBusy(false);
  }

  return (
    <KeyboardAvoidingView style={styles.screen} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={[styles.scroll, { paddingTop: insets.top + 16, paddingBottom: insets.bottom + 16 }]} keyboardShouldPersistTaps="handled">
      <View style={styles.hero}>
        <Image source={require('../../assets/mark.png')} style={styles.crest} resizeMode="contain" />
        <Text style={styles.subtitle}>Sign in with your league account</Text>
      </View>
      <View style={styles.form}>
        <TextInput
          style={styles.input}
          placeholder="Email"
          placeholderTextColor={colors.muted}
          autoCapitalize="none"
          autoComplete="email"
          keyboardType="email-address"
          textContentType="username"
          returnKeyType="next"
          value={email}
          onChangeText={setEmail}
        />
        <TextInput
          style={styles.input}
          placeholder="Password"
          placeholderTextColor={colors.muted}
          secureTextEntry
          autoComplete="current-password"
          textContentType="password"
          returnKeyType="go"
          value={password}
          onChangeText={setPassword}
          onSubmitEditing={signIn}
        />
        {error ? <Text style={styles.error}>{error}</Text> : null}
        <Pressable style={[styles.button, !ready && styles.buttonOff]} onPress={signIn} disabled={!ready}>
          {busy ? <ActivityIndicator color={colors.bg} /> : <Text style={styles.buttonText}>Sign in</Text>}
        </Pressable>
        <Pressable onPress={() => { visit('tap_link', { link: 'reset' }); Linking.openURL(WEBSITE); }} hitSlop={8} style={styles.help}>
          <Text style={styles.helpText}>Forgot your password? Reset it on the website</Text>
        </Pressable>
        <View style={styles.newOwner}>
          <Text style={styles.newTitle}>New to the league?</Text>
          <Text style={styles.newText}>
            Your commissioner sends you an invite email. Open its link to make your password, and your team is linked for you. Then sign in here.
          </Text>
          <Pressable onPress={() => { visit('tap_link', { link: 'help' }); flushVisits(); Linking.openURL(SUPPORT_URL); }} hitSlop={8}>
            <Text style={styles.newLink}>No invite? Get help</Text>
          </Pressable>
          {thanks ? <Text style={styles.newText}>Thanks for telling us!</Text> : askFound && !foundOpen ? (
            <Pressable onPress={() => { setFoundOpen(true); visit('found_open'); }} hitSlop={8}>
              <Text style={styles.newLink}>Just looking around? Tell us how you found us</Text>
            </Pressable>
          ) : null}
          {foundOpen ? (
            <View style={styles.found}>
              <Text style={styles.newTitle}>How did you find Legacy Dynasty?</Text>
              <View style={styles.chips}>
                {FOUND_OPTIONS.map((o) => (
                  <Pressable key={o} onPress={() => setVia(o)} style={[styles.chip, via === o && styles.chipOn]}>
                    <Text style={[styles.chipText, via === o && styles.chipTextOn]}>{o}</Text>
                  </Pressable>
                ))}
              </View>
              {via ? (
                <TextInput
                  style={styles.input}
                  placeholder={via === 'App Store search' ? 'What did you search for?' : 'Where? (optional)'}
                  placeholderTextColor={colors.muted}
                  value={words}
                  onChangeText={setWords}
                  maxLength={200}
                  returnKeyType="send"
                  onSubmitEditing={sendFound}
                />
              ) : null}
              <View style={styles.foundRow}>
                <Pressable onPress={() => setFoundOpen(false)} hitSlop={8}><Text style={styles.helpText}>Not now</Text></Pressable>
                <Pressable onPress={sendFound} disabled={!via} style={[styles.foundSend, !via && styles.buttonOff]}><Text style={styles.foundSendText}>Send</Text></Pressable>
              </View>
            </View>
          ) : null}
        </View>
      </View>
      </ScrollView>
    </KeyboardAvoidingView>
  );
}

const FOUND_OPTIONS = ['App Store search', 'Browsing the App Store', 'A friend or league member', 'A website', 'Social media', 'Something else'];

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: colors.bg },
  scroll: { flexGrow: 1, paddingHorizontal: 24, justifyContent: 'center' },
  hero: { alignItems: 'center', marginBottom: 28 },
  crest: { width: 150, height: 182 },
  subtitle: { color: colors.muted, fontSize: 15, marginTop: 16 },
  form: { gap: 12 },
  input: { backgroundColor: colors.row, borderWidth: 1, borderColor: colors.line, color: colors.text, borderRadius: 14, padding: 15, fontSize: 16 },
  error: { color: '#E39A9A', fontSize: 14 },
  button: { backgroundColor: colors.gold, borderRadius: 14, padding: 15, alignItems: 'center', marginTop: 4 },
  buttonOff: { opacity: 0.5 },
  buttonText: { color: colors.bg, fontSize: 16, fontWeight: '800' },
  help: { alignSelf: 'center', marginTop: 8 },
  helpText: { color: colors.muted, fontSize: 13 },
  newOwner: { marginTop: 22, borderTopWidth: 1, borderTopColor: colors.line, paddingTop: 16, gap: 6 },
  newTitle: { color: colors.text, fontSize: 14, fontWeight: '800' },
  newText: { color: colors.muted, fontSize: 13, lineHeight: 19 },
  newLink: { color: colors.gold, fontSize: 13, fontWeight: '700', marginTop: 2 },
  found: { gap: 10, marginTop: 10 },
  chips: { flexDirection: 'row', flexWrap: 'wrap', gap: 8 },
  chip: { borderWidth: 1, borderColor: colors.line, borderRadius: 16, paddingVertical: 7, paddingHorizontal: 12, backgroundColor: colors.row },
  chipOn: { borderColor: colors.gold, backgroundColor: colors.gold },
  chipText: { color: colors.text, fontSize: 13 },
  chipTextOn: { color: colors.bg, fontWeight: '800' },
  foundRow: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' },
  foundSend: { backgroundColor: colors.gold, borderRadius: 12, paddingVertical: 9, paddingHorizontal: 20 },
  foundSendText: { color: colors.bg, fontWeight: '800', fontSize: 14 },
});
