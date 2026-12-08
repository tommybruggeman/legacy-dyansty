import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useState } from 'react';
import { Alert, Linking, StyleSheet, Text, View } from 'react-native';
import { Pressable } from '../../components/Pressable';

import { Headshot } from '../../components/Pictures';
import { InjuryReport } from '../../components/player/InjuryReport';
import { NflStatsCard } from '../../components/player/NflStatsCard';
import { WriteupCard } from '../../components/player/WriteupCard';
import { PointsChart } from '../../components/player/PointsChart';
import { PastSeasonsCard, RestOfSeasonCard, RoleCard } from '../../components/player/PlayerCards';
import { ErrorState, Loading } from '../../components/ScreenState';
import { Back, Screen, money } from '../../components/ui';
import { apiGet, apiSend, type PlayerPage, type WaiverSheet, useApi } from '../../lib/api';
import { LIVE_REFRESH_MS } from '../../components/team/TeamView';
import { colors } from '../../lib/theme';
import { useTargets } from '../../lib/targets';
import { useTradesOpen } from '../../lib/tradesOpen';

export { ScreenError as ErrorBoundary } from '../../components/ScreenState';

// Any player, from any list: real NFL stats next to how he's done in this
// league, the points chart (tap it for the full game log), next game,
// contract history and health.
export default function Player() {
  // section=health (from Home's Lineup check) opens the page scrolled to the Health card.
  const { id, section, name: passedName } = useLocalSearchParams<{ id: string; section?: string; name?: string }>();
  const [live, setLive] = useState(false);
  const [stackY, setStackY] = useState<number | null>(null);
  const [healthY, setHealthY] = useState<number | null>(null);
  // While his game is on, refresh as often as the team page does.
  const { data, error, loading, reload } = useApi<PlayerPage>(`/players/${id}`, live ? LIVE_REFRESH_MS : 0);
  useEffect(() => setLive(!!data?.live), [data]);
  const { isTarget, toggle } = useTargets();
  const tradesOpen = useTradesOpen();

  if (loading && !data) return <Loading label={passedName || 'player'} />;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  const c = data.contract;
  const ls = data.league_season ?? { ppg: null, ppg_started: null, rank: null, started: 0, played: 0, per_dollar: null };
  const nfl = data.nfl_season;
  const log = data.game_log ?? [];
  const history = data.history ?? [];
  const name = data.name ?? 'Player';
  const owner = c?.owner_name ?? data.rostered_by?.owner_name ?? '';
  const eyebrow = [data.pos, data.inactive ? 'NOT ACTIVE' : data.nfl_team, data.age ? `AGE ${Math.floor(data.age)}` : null, c?.is_rookie ? 'ROOKIE' : null].filter(Boolean).join(' · ');
  const h: PlayerPage['health'] = data.health ?? { healthy: true, status: 'Healthy', detail: null, update: null, return: null, this_week: null, missed: [] };
  // Trade (another owner's player), Drop (yours) or Bid (free agent). Until the league leaves Sleeper, all three open Sleeper.
  const ownerTeam = c?.team_id ?? data.rostered_by?.team_id ?? null;
  const sleeper = () => data.sleeper_league_id && Linking.openURL(`https://sleeper.com/leagues/${data.sleeper_league_id}`);
  // Drop: confirm with what it costs in dead cap, then it's done (no waiting period).
  const dropHim = async () => {
    let cost = '';
    try {
      const sheet = await apiGet<WaiverSheet>(`/waivers/player/${data.player_id}`);
      const me = sheet.players.find((p) => p.player_id === data.player_id);
      if (me?.locked) return Alert.alert("Can't drop him yet", 'His game has already started this week.');
      cost = me?.dead_cap_text ?? '';
    } catch {
      cost = '';
    }
    Alert.alert(`Drop ${name}?`, cost ? `${cost}.` : 'He becomes a free agent right away.', [
      { text: 'Keep him', style: 'cancel' },
      { text: 'Drop', style: 'destructive', onPress: async () => {
        try {
          await apiSend('POST', '/my-team/drop', { player_id: data.player_id });
          router.back();
        } catch (e) {
          Alert.alert('Not dropped', e instanceof Error ? e.message : 'Try again.');
        }
      } },
    ]);
  };
  const bid = () => router.push({ pathname: '/bid/[id]', params: { id: data.player_id, name, pos: data.pos ?? '', team: data.nfl_team ?? '' } });
  const action = data.is_mine
    ? { label: 'Drop', style: styles.pillDrop, onPress: data.transactions_enabled ? dropHim : sleeper }
    : c || data.rostered_by
      // Past the deadline the pill is grey and can't be tapped; Send opens Sleeper until the switch is on.
      ? !tradesOpen ? { label: 'Trade', style: styles.pillClosed, onPress: undefined }
      : { label: 'Trade', style: styles.pillTrade, onPress: ownerTeam ? () => router.push({ pathname: '/trade/[teamId]', params: { teamId: ownerTeam, add: data.player_id, from: name } }) : sleeper }
      : { label: 'Bid', style: styles.pillBid, onPress: data.transactions_enabled ? bid : sleeper };

  return (
    <Screen loading={loading} scrollTo={section === 'health' && stackY != null && healthY != null ? stackY + healthY : null}>
      <Back label="Back" />
      <View style={styles.stack} onLayout={(e) => setStackY(e.nativeEvent.layout.y)}>
        <View style={styles.hero}>
          <Headshot playerId={data.player_id} pos={data.pos} team={data.nfl_team} size={84} />
          <View style={styles.heroText}>
            <Text style={styles.eyebrow}>{eyebrow}</Text>
            <View style={styles.nameRow}>
              <Text style={styles.name} numberOfLines={1} adjustsFontSizeToFit minimumFontScale={0.7}>{name}</Text>
              {data.inactive ? null : <Text style={[styles.pill, h.healthy ? styles.pillOk : styles.pillOut]}>{h.healthy ? 'Healthy' : h.status}</Text>}
            </View>
            {/* Same spot and size for Drop (yours), Trade (another owner's) and Bid (free agent). A player out of the NFL gets none. */}
            {data.inactive ? null : (
              <Pressable onPress={action.onPress} disabled={!action.onPress} hitSlop={6} style={styles.actionWrap}>
                <Text style={[styles.action, action.style]}>{action.label}</Text>
              </Pressable>
            )}
          </View>
        </View>

        <View style={styles.tiles}>
          <Tile label="SALARY" value={c ? money(c.salary) : data.rostered_by || data.inactive ? '—' : 'FA'} sub={c ? `${c.years_left} yr${c.years_left === 1 ? '' : 's'} left` : data.rostered_by ? 'no contract yet' : data.inactive ? 'out of the NFL' : 'not signed'} />
          <Tile label="PPG" value={ls.ppg != null ? ls.ppg.toFixed(1) : '—'} sub={ls.ppg_started != null ? `${ls.ppg_started.toFixed(1)} as starter` : 'this season'} />
          <Tile label={`${data.pos} RANK`} value={ls.rank ? `#${ls.rank.rank}` : '—'} sub="in this league" />
        </View>

        {!h.healthy ? (
          <View onLayout={(e) => setHealthY(e.nativeEvent.layout.y)}>
            <InjuryReport h={h} />
          </View>
        ) : null}

        {data.writeups?.length ? <WriteupCard writeups={data.writeups} /> : null}

        {data.next_game ? <NextGame game={data.next_game} pos={data.pos} /> : null}

        {log.length ? (
          <PointsChart weeks={log} avg={ls.ppg} pos={data.pos} onOpenLog={() => router.push(`/player-games/${data.player_id}`)} />
        ) : null}

        {data.nfl_ranked ? (
          <NflStatsCard ranked={data.nfl_ranked} season={nfl ?? null} pos={data.pos} />
        ) : nfl ? (
          <View style={styles.card}>
            <Text style={styles.label}>IN THE NFL · {nfl.games} GAME{nfl.games === 1 ? '' : 'S'}</Text>
            <View style={styles.statRow}>
              {(nfl.tiles ?? []).map((t) => (
                <View key={t.label} style={styles.stat}>
                  <Text style={styles.statValue}>{t.value}</Text>
                  <Text style={styles.statLabel}>{t.label}</Text>
                </View>
              ))}
            </View>
            {nfl.snap_pct != null ? (
              <View style={styles.snapRow}>
                <Text style={styles.statLabel}>Snap share</Text>
                <View style={styles.snapTrack}><View style={[styles.snapFill, { width: `${Math.min(100, nfl.snap_pct)}%` }]} /></View>
                <Text style={styles.snapText}>{nfl.snap_pct}%{nfl.snap_trend === 'up' ? ' ▲' : nfl.snap_trend === 'down' ? ' ▼' : ''}</Text>
              </View>
            ) : null}
          </View>
        ) : null}

        {data.role ? <RoleCard role={data.role} /> : null}
        {data.rest_of_season ? <RestOfSeasonCard rest={data.rest_of_season} pos={data.pos} /> : null}
        {data.past_seasons ? <PastSeasonsCard past={data.past_seasons} pos={data.pos} /> : null}

        {history.length ? (
          <View style={styles.card}>
            <View style={styles.cardHead}>
              <Text style={styles.cardTitle}>History in the league</Text>
            </View>
            {history.map((e, i) => (
              <Pressable key={`${e.kind}-${e.date}-${i}`} style={styles.event} onPress={e.team_id ? () => router.push(`/team/${e.team_id}`) : undefined}>
                <View style={styles.rail}>
                  <View style={[styles.dot, { backgroundColor: DOT[e.kind] ?? (e.live ? colors.gold : '#4CC38A') }, e.live && { backgroundColor: colors.gold }]} />
                  {i < history.length - 1 ? <View style={styles.railLine} /> : null}
                </View>
                <View style={styles.eventBody}>
                  <View style={styles.eventHead}>
                    <Text style={styles.eventTitle}>{e.title}</Text>
                    {e.tag ? <Text style={[styles.tag, tagStyle(e)]}>{e.tag}</Text> : null}
                  </View>
                  <Text style={styles.small}>{eventSub(e)}</Text>
                </View>
              </Pressable>
            ))}
          </View>
        ) : !c && data.rostered_by ? (
          <Pressable style={styles.card} onPress={data.rostered_by.team_id ? () => router.push(`/team/${data.rostered_by!.team_id}`) : undefined}>
            <Text style={styles.cardTitle}>Contract</Text>
            <Text style={styles.small}>On {owner || 'a'}'s roster · contract not entered yet</Text>
          </Pressable>
        ) : c ? (
          <View style={styles.card}>
            <Text style={styles.cardTitle}>Contract</Text>
            <Text style={styles.small}>{[c.owner_name, `${money(c.salary)} a year through ${c.through}`, c.is_rookie ? 'rookie deal' : null].filter(Boolean).join(' · ')}</Text>
          </View>
        ) : null}

        {h.healthy && !data.inactive ? (
          <View onLayout={(e) => setHealthY(e.nativeEvent.layout.y)}>
            <InjuryReport h={h} />
          </View>
        ) : null}

        <Pressable onPress={() => router.navigate({ pathname: '/front-office', params: { q: `${data.is_mine ? 'Should I keep, start or trade' : 'What do you think of'} ${name}?`, at: String(Date.now()) } })} style={styles.ask}>
          <View style={styles.fo}><Text style={styles.foText}>FO</Text></View>
          <Text style={styles.askText}>Ask the Front Office about {name.split(' ').slice(-1)[0]}</Text>
        </Pressable>

        {id && !data.inactive ? (
          <Pressable onPress={() => toggle(id)} style={[styles.button, isTarget(id) && styles.saved]}>
            <Text style={[styles.buttonText, isTarget(id) && styles.savedText]}>
              {data.is_mine
                ? (isTarget(id) ? '★ Saved' : '☆ Save')
                : (isTarget(id) ? '★ Saved as a transfer target' : '☆ Save as a transfer target')}
            </Text>
          </Pressable>
        ) : null}

        {data.is_mine ? (
          <Pressable onPress={() => router.push('/ir')} style={styles.button}>
            <Text style={styles.buttonText}>Manage IR</Text>
          </Pressable>
        ) : null}
      </View>
    </Screen>
  );
}

function Tile({ label, value, sub }: { label: string; value: string; sub: string }) {
  return (
    <View style={styles.tile}>
      <Text style={styles.label}>{label}</Text>
      <Text style={styles.tileValue} numberOfLines={1}>{value}</Text>
      <Text style={styles.tileSub} numberOfLines={1}>{sub}</Text>
    </View>
  );
}

function NextGame({ game, pos }: { game: NonNullable<PlayerPage['next_game']>; pos: string }) {
  if (game.bye) {
    return (
      <View style={styles.card}>
        <View style={styles.cardHead}><Text style={styles.cardTitle}>Next game</Text><Text style={styles.small}>Week {game.week}</Text></View>
        <Text style={styles.value}>On bye this week</Text>
      </View>
    );
  }
  const when = game.kickoff
    ? new Date(game.kickoff).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' })
    : null;
  const vs = game.vs_pos;
  const tone = vs?.label === 'soft' ? styles.good : vs?.label === 'tough' ? styles.bad : null;
  return (
    <View style={styles.card}>
      <View style={styles.cardHead}><Text style={styles.cardTitle}>Next game</Text><Text style={styles.small}>Week {game.week}</Text></View>
      <View style={styles.gameRow}>
        <Headshot playerId={game.opp} pos="DEF" team={game.opp} size={44} ring="wait" />
        <View style={{ flex: 1 }}>
          <Text style={styles.gameTitle}>{game.home ? 'vs' : 'at'} {game.opp}</Text>
          {when ? <Text style={styles.small}>{when}{game.home ? ' · at home' : ' · away'}</Text> : null}
        </View>
        {game.out ? (
          <View style={styles.projBox}>
            <Text style={[styles.projValue, styles.outValue]}>{/^(ir|injured reserve)$/i.test(game.out) ? 'IR' : 'OUT'}</Text>
            <Text style={styles.factLabel}>{/^(ir|injured reserve)$/i.test(game.out) ? 'ON IR' : 'WON\'T PLAY'}</Text>
          </View>
        ) : game.projected != null ? (
          <View style={styles.projBox}>
            <Text style={styles.projValue}>{game.projected.toFixed(1)}</Text>
            <Text style={styles.factLabel}>PROJECTED</Text>
          </View>
        ) : null}
      </View>
      <View style={styles.facts}>
        {vs ? <Fact label={`VS ${pos}s`} value={vs.text} style={tone} /> : null}
        {game.yards_line ? (
          <Fact label={game.yards_line.label} value={`O/U ${game.yards_line.line}`} />
        ) : game.team_total != null ? <Fact label="TEAM TOTAL" value={`${game.team_total} pts`} /> : null}
        {game.weather ? <Fact label="WEATHER" value={game.weather} /> : null}
      </View>
    </View>
  );
}

function Fact({ label, value, style }: { label: string; value: string; style?: object | null }) {
  return (
    <View style={styles.fact}>
      <Text style={styles.factLabel}>{label}</Text>
      <Text style={[styles.factValue, style]} numberOfLines={1}>{value}</Text>
    </View>
  );
}

const DOT: Record<string, string> = { released: '#E8826F', traded: '#7FA6C9', expired: '#6F8F7E', draft_pick: '#C89B4A', commissioner: '#8E8676' };

function tagStyle(e: PlayerPage['history'][number]) {
  if (e.live) return styles.tagGold;
  if (e.kind === 'released') return styles.tagRed;
  if (e.kind === 'traded') return styles.tagBlue;
  if (e.tag === 'ROOKIE DEAL') return styles.tagGreen;
  return styles.tagMuted;
}

function eventSub(e: PlayerPage['history'][number]) {
  const money_ = e.salary != null ? `$${e.salary.toFixed(1)}${e.kind === 'released' ? '' : ' a year'}` : null;
  const years = e.years && !e.live && e.kind !== 'released' && e.kind !== 'traded' ? `${e.years} yr${e.years === 1 ? '' : 's'}` : null;
  const bid = e.faab != null ? `$${e.faab} FAAB` : null;
  return [e.owner, e.date, money_, years, bid].filter(Boolean).join(' · ');
}

const styles = StyleSheet.create({
  stack: { gap: 14 },
  hero: { flexDirection: 'row', gap: 14, alignItems: 'center' },
  heroText: { flex: 1, gap: 4 },
  eyebrow: { color: colors.gold, fontSize: 11, fontWeight: '700', letterSpacing: 1 },
  name: { flexShrink: 1, color: colors.text, fontSize: 26, fontWeight: '800', lineHeight: 30 },
  nameRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  actionWrap: { alignSelf: 'flex-start', marginTop: 2 },
  action: { fontSize: 14, fontWeight: '800', borderRadius: 12, overflow: 'hidden', paddingHorizontal: 14, paddingVertical: 6 },
  pill: { fontSize: 11, fontWeight: '800', borderRadius: 10, overflow: 'hidden', paddingHorizontal: 8, paddingVertical: 3 },
  pillTrade: { color: colors.bg, backgroundColor: colors.gold },
  pillDrop: { color: '#FFD9D9', backgroundColor: '#7A2F2F' },
  pillBid: { color: '#D5E6FF', backgroundColor: '#2C4A6E' },
  pillClosed: { color: colors.muted, backgroundColor: colors.row, opacity: 0.6 },
  pillOk: { color: colors.live, borderWidth: 1, borderColor: '#2F7A57' },
  pillOut: { color: '#E8826F', borderWidth: 1, borderColor: '#7A3F35' },
  tiles: { flexDirection: 'row', gap: 8 },
  tile: { flex: 1, backgroundColor: colors.card, borderRadius: 14, padding: 12 },
  label: { color: colors.muted, fontSize: 10, fontWeight: '700', letterSpacing: 1 },
  tileValue: { color: colors.text, fontSize: 22, fontWeight: '800', marginTop: 4 },
  tileSub: { color: colors.muted, fontSize: 11 },
  card: { backgroundColor: colors.card, borderRadius: 16, padding: 16, gap: 10 },
  cardHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'baseline' },
  cardTitle: { color: colors.text, fontSize: 15, fontWeight: '700' },
  small: { color: colors.muted, fontSize: 13 },
  value: { color: colors.text, fontSize: 14 },
  statRow: { flexDirection: 'row', gap: 6 },
  stat: { flex: 1 },
  statValue: { color: colors.text, fontSize: 19, fontWeight: '800' },
  statLabel: { color: colors.muted, fontSize: 11 },
  snapRow: { flexDirection: 'row', alignItems: 'center', gap: 8 },
  snapTrack: { flex: 1, height: 8, borderRadius: 4, backgroundColor: '#1F3F31', overflow: 'hidden' },
  snapFill: { height: 8, backgroundColor: colors.live },
  snapText: { color: colors.text, fontSize: 12, fontWeight: '700' },
  gameRow: { flexDirection: 'row', gap: 12, alignItems: 'center' },
  gameTitle: { color: colors.text, fontSize: 16, fontWeight: '700' },
  projBox: { alignItems: 'flex-end' },
  projValue: { color: colors.gold, fontSize: 24, fontWeight: '800' },
  outValue: { color: '#E8826F' },
  facts: { flexDirection: 'row', gap: 8 },
  fact: { flex: 1, borderWidth: 1, borderColor: '#2C5140', borderRadius: 10, padding: 8 },
  factLabel: { color: colors.muted, fontSize: 10 },
  factValue: { color: colors.text, fontSize: 14, fontWeight: '700' },
  good: { color: colors.live },
  bad: { color: '#E8826F' },
  event: { flexDirection: 'row', gap: 12 },
  rail: { width: 14, alignItems: 'center' },
  dot: { width: 12, height: 12, borderRadius: 6, marginTop: 3 },
  railLine: { flex: 1, width: 2, backgroundColor: '#2C5140', marginVertical: 3 },
  eventBody: { flex: 1, paddingBottom: 14, gap: 3 },
  eventHead: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', gap: 8 },
  eventTitle: { color: colors.text, fontSize: 15, fontWeight: '700', flexShrink: 1 },
  tag: { fontSize: 10, fontWeight: '800', letterSpacing: 0.5, borderRadius: 8, overflow: 'hidden', paddingHorizontal: 7, paddingVertical: 3 },
  tagGold: { color: colors.bg, backgroundColor: colors.gold },
  tagRed: { color: '#E8826F', backgroundColor: '#2A1D18' },
  tagBlue: { color: '#9DC0E0', backgroundColor: '#1A2A38' },
  tagGreen: { color: colors.live, backgroundColor: '#143D2B' },
  tagMuted: { color: colors.muted, backgroundColor: '#1F3F31' },
  ask: { flexDirection: 'row', alignItems: 'center', gap: 10, borderWidth: 1, borderColor: colors.gold, borderRadius: 24, paddingVertical: 12, paddingHorizontal: 16 },
  fo: { width: 22, height: 22, borderRadius: 11, backgroundColor: colors.gold, alignItems: 'center', justifyContent: 'center' },
  foText: { color: colors.bg, fontSize: 11, fontWeight: '800' },
  askText: { color: colors.text, fontSize: 14 },
  button: { borderWidth: 1, borderColor: '#2C5140', borderRadius: 14, padding: 14, alignItems: 'center' },
  buttonText: { color: colors.text, fontWeight: '700', fontSize: 15 },
  saved: { borderColor: colors.gold },
  savedText: { color: colors.gold },
});
