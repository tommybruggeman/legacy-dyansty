import { router } from 'expo-router';
import { StyleSheet, Text, View } from 'react-native';

import { Pressable } from '../Pressable';
import { type Transactions, useApi } from '../../lib/api';
import { colors } from '../../lib/theme';

// Top of Home, only while a trade offer sent to you is waiting on your answer (Tommy, 2026-12-03). Tap for
// Transactions, where you accept, counter or decline. Nothing else (bids, results) ever shows here.
export function TradeBanner() {
  const { data } = useApi<Transactions>('/transactions');
  const offers = data?.enabled ? data.needs_answer : [];
  if (!offers.length) return null;
  const first = offers[0];
  const names = (pieces: { name: string }[]) => pieces.map((p) => p.name).join(' + ') || 'nothing';
  return (
    <Pressable onPress={() => router.push('/transactions')} style={styles.banner}>
      <View style={styles.flex}>
        <Text style={styles.eyebrow}>{offers.length > 1 ? `${offers.length} TRADE OFFERS` : first.is_counter ? 'COUNTER OFFER' : 'TRADE OFFER'}</Text>
        <Text style={styles.title} numberOfLines={1}>
          {offers.length > 1 ? `${offers.length} trades are waiting on you` : `${first.partner} sent you a trade`}
        </Text>
        <Text style={styles.sub} numberOfLines={1}>{`${names(first.you_get)} for ${names(first.you_give)}`}</Text>
      </View>
      <Text style={styles.go}>›</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  banner: { flexDirection: 'row', alignItems: 'center', backgroundColor: '#3A181B', borderWidth: 1, borderColor: '#E5484D', borderRadius: 16,
    paddingHorizontal: 16, paddingVertical: 12, marginBottom: 14 },
  flex: { flex: 1 },
  eyebrow: { color: '#E5484D', fontSize: 11, fontWeight: '800', letterSpacing: 1 },
  title: { color: colors.text, fontSize: 16, fontWeight: '800', marginTop: 3 },
  sub: { color: colors.muted, fontSize: 12, marginTop: 3 },
  go: { color: colors.gold, fontSize: 26, fontWeight: '800', marginLeft: 10 },
});
