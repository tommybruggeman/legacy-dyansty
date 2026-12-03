import { router } from 'expo-router';
import { StyleSheet, Text } from 'react-native';
import { Pressable } from '../Pressable';

import { type Transactions, useApi } from '../../lib/api';

// A small red circle with the count next to your name on My Team (Tommy, 2026-12-03: just "3", no "Pending"):
// offers to answer, trades you sent and open bids. Tap it for Transactions. Hidden when nothing is pending
// (and always while moves in the app are off).
export function PendingBadge() {
  const { data } = useApi<Transactions>('/transactions');
  if (!data?.enabled || !data.pending) return null;
  return (
    <Pressable onPress={() => router.push('/transactions')} hitSlop={10} style={styles.badge} accessibilityLabel={`${data.pending} pending moves`}>
      <Text style={styles.text}>{data.pending > 99 ? '99+' : String(data.pending)}</Text>
    </Pressable>
  );
}

const styles = StyleSheet.create({
  badge: { backgroundColor: '#E5484D', minWidth: 22, height: 22, borderRadius: 11, paddingHorizontal: 6, alignItems: 'center', justifyContent: 'center' },
  text: { color: '#fff', fontSize: 12, fontWeight: '900' },
});
