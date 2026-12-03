import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { StyleSheet, Text } from 'react-native';
import { Pressable } from '../../components/Pressable';

import { ErrorState, Loading } from '../../components/ScreenState';
import { TeamView, refreshEvery } from '../../components/team/TeamView';
import { Back, Screen } from '../../components/ui';
import { type TeamPage, useApi } from '../../lib/api';
import { colors } from '../../lib/theme';
import { useTradesOpen } from '../../lib/tradesOpen';

export { ScreenError as ErrorBoundary } from '../../components/ScreenState';

export default function Team() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const [every, setEvery] = useState(0);
  const { data, error, loading, reload, refresh } = useApi<TeamPage>(`/teams/${id}`, every);
  const tradesOpen = useTradesOpen();
  useEffect(() => setEvery(refreshEvery(data)), [data]);

  if (loading && !data) return <Loading label="team" />;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  return (
    <Screen loading={loading}>
      <Back label="League" />
      <TeamView team={data} onChange={refresh} badge={data.is_me ? undefined : (
        // Opens the trade page with this team; past the deadline it's grey and can't be tapped.
        <Pressable disabled={!tradesOpen} onPress={() => router.push({ pathname: '/trade/[teamId]', params: { teamId: data.team_id, from: data.team_name } })} hitSlop={8}>
          <Text style={[styles.trade, !tradesOpen && styles.closed]}>Trade</Text>
        </Pressable>
      )} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  closed: { color: colors.muted, backgroundColor: colors.row, opacity: 0.6 },
  trade: { fontSize: 11, fontWeight: '900', color: colors.bg, backgroundColor: colors.gold, borderRadius: 9, overflow: 'hidden', paddingHorizontal: 9, paddingVertical: 3 },
});
