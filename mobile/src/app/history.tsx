import { useLocalSearchParams } from 'expo-router';
import { useState } from 'react';
import { ScrollView, StyleSheet, Text, View } from 'react-native';

import { Pressable } from '../components/Pressable';
import { ErrorState, Loading } from '../components/ScreenState';
import { Back, Screen, SwipeTabs, Title } from '../components/ui';
import { AllTimeView, ChampionsView, MovesView, RecordsView, RivalsView, SeasonsView } from '../components/history/views';
import { AwardsView } from '../components/history/awards';
import { type LeagueHistory, useApi } from '../lib/api';
import { colors } from '../lib/theme';

const TABS = ['Awards', 'Champions', 'All-time', 'Seasons', 'Rivals', 'Records', 'Moves'] as const;
type Tab = (typeof TABS)[number];

// League History, opened from Settings. Every number here comes from our own tables (games, playoffs, trades,
// drafts), so it fills itself in as each season ends.
export default function History() {
  const params = useLocalSearchParams<{ tab?: string }>();
  const [tab, setTab] = useState<Tab>((TABS as readonly string[]).includes(params.tab ?? '') ? (params.tab as Tab) : 'Champions');
  const { data, error, loading, reload } = useApi<LeagueHistory>('/league/history');
  if (loading && !data) return <Loading label="history" />;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;
  return (
    <Screen>
      <Back label="Settings" />
      <Title>History</Title>
      <TabChips value={tab} onChange={setTab} />
      <SwipeTabs
        options={TABS}
        value={tab}
        onChange={setTab}
        render={(t) => {
          if (t === 'Awards') return <AwardsView h={data} />;
          if (t === 'Champions') return <ChampionsView h={data} />;
          if (t === 'All-time') return <AllTimeView h={data} />;
          if (t === 'Seasons') return <SeasonsView h={data} />;
          if (t === 'Rivals') return <RivalsView h={data} />;
          if (t === 'Records') return <RecordsView h={data} />;
          return <MovesView h={data} />;
        }}
      />
    </Screen>
  );
}

// Six tabs don't fit a switcher on a phone, so they scroll sideways like the Market position chips.
function TabChips({ value, onChange }: { value: Tab; onChange: (t: Tab) => void }) {
  return (
    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.strip} contentContainerStyle={styles.stripInner}>
      {TABS.map((t) => (
        <Pressable key={t} onPress={() => onChange(t)} style={[styles.chip, t === value && styles.chipOn]}>
          <Text style={[styles.chipText, t === value && styles.chipTextOn]}>{t}</Text>
        </Pressable>
      ))}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  strip: { marginHorizontal: -16, marginBottom: 12, flexGrow: 0 },
  stripInner: { paddingHorizontal: 16, gap: 8 },
  chip: { paddingHorizontal: 14, paddingVertical: 8, borderRadius: 18, backgroundColor: colors.card, borderWidth: 1, borderColor: colors.line },
  chipOn: { backgroundColor: colors.gold, borderColor: colors.gold },
  chipText: { color: colors.muted, fontSize: 13, fontWeight: '700' },
  chipTextOn: { color: colors.bg },
});
