import { router } from 'expo-router';
import { useEffect, useState } from 'react';
import { StyleSheet, Text, View } from 'react-native';
import { Pressable } from '../Pressable';

import { Avatar } from '../Pictures';
import { teamLabel } from '../ui';
import { ErrorState, Loading } from '../ScreenState';
import { type Game, type Matchups as MatchupsData, type MatchupTeam, LIVE_POLL_MS, prefetch, useApi } from '../../lib/api';
import { colors } from '../../lib/theme';
import { PlayoffsView } from './PlayoffsView';

const first = (name: string) => name.split(' ')[0];

// Live games refresh every 5 seconds while this screen is open.
const LIVE_REFRESH_MS = LIVE_POLL_MS;


// Built from the phone Weekly Matchups design: week picker, your game pinned first (Scorebug cards), gold rank = a Top 5 score this week.
// Tapping a game opens its box score.
export function MatchupsView() {
  const [week, setWeek] = useState<number | null>(null);
  const [live, setLive] = useState(true);
  const { data, error, loading, reload } = useApi<MatchupsData>(week ? `/matchups?week=${week}` : '/matchups', live ? LIVE_REFRESH_MS : 0);
  useEffect(() => { if (data) setLive(!data.is_final); }, [data]);
  // The current week always loads as /matchups (Home prefetches it), and the weeks on either side load in the
  // background, so the week arrows open instantly.
  const path = (w: number) => (w === data?.current_week ? '/matchups' : `/matchups?week=${w}`);
  const go = (w: number) => setWeek(w === data?.current_week ? null : w);
  const near = data ? [data.week - 1, data.week + 1].filter((w) => w >= 1 && w <= Math.min(data.last_week ?? 18, data.current_week)) : [];
  useEffect(() => {
    if (near.length) prefetch(near.map(path));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data?.week, data?.current_week]);

  if (loading && !data) return <Loading label="matchups" />;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  const last = data.last_week ?? 18;
  const mine = data.games.find((g) => g.teams.some((t) => t.roster_id === data.my_roster_id));
  const others = data.games.filter((g) => g !== mine);
  const shown = data.week;
  const started = data.games.some((g) => g.teams.some((t) => t.score > 0));
  const status = !started ? null : data.is_final ? 'FINAL' : 'LIVE';
  // Weekly ranks show from the week's first kickoff, ordered by projected final (server); before that the column is left out.
  const anyRanked = data.games.some((g) => g.teams.some(isRanked));

  return (
    <View style={styles.content}>
      <View style={styles.titleRow}>
        {status ? <Text style={[styles.badge, data.is_final ? styles.finalBadge : styles.liveBadge]}>{status}</Text> : <View />}
        <View style={styles.weekPicker}>
          <Pressable disabled={shown <= 1} onPress={() => go(shown - 1)} hitSlop={10}>
            <Text style={[styles.arrow, shown <= 1 && styles.dim]}>‹</Text>
          </Pressable>
          <Text style={styles.weekText}>Week {shown}</Text>
          <Pressable disabled={shown >= last} onPress={() => go(shown + 1)} hitSlop={10}>
            <Text style={[styles.arrow, shown >= last && styles.dim]}>›</Text>
          </Pressable>
        </View>
      </View>

      {data.playoffs ? <PlayoffsView view={data.playoffs} /> : null}
      {!data.playoffs && mine ? <GameCard game={mine} week={shown} myId={data.my_roster_id} weekFinal={data.is_final} showRanks={anyRanked} isMine /> : null}
      {!data.playoffs && others.map((game) => (
        <GameCard key={game.matchup_id} game={game} week={shown} myId={data.my_roster_id} weekFinal={data.is_final} showRanks={anyRanked} />
      ))}
    </View>
  );
}

// Scorebug cards (picked by Tommy from the 10 list designs): rank, owner face,
// record and score per row. No live edge (Tommy, 2026-11-15); finished games fade
// the loser and point at the winner. No footer line (Tommy, build 39).
function GameCard({ game, week, myId, weekFinal, showRanks, isMine }: {
  game: Game; week: number; myId: number | null; weekFinal: boolean; showRanks: boolean; isMine?: boolean;
}) {
  const [a, b] = game.teams;
  const playing = (a.playing ?? 0) + (b.playing ?? 0);
  const toPlay = (a.to_play ?? 0) + (b.to_play ?? 0);
  const started = a.score > 0 || b.score > 0 || playing > 0;
  const done = weekFinal || (started && playing === 0 && toPlay === 0 && a.playing != null);
  const state = done ? 'final' : started ? 'live' : 'pre';
  const winner = state === 'final' && a.score !== b.score ? (a.score > b.score ? a.roster_id : b.roster_id) : null;
  return (
    <Pressable onPress={() => router.push(`/game/${week}/${game.matchup_id}`)} style={[styles.card, isMine && styles.myCard]}>
      <TeamRow team={a} state={state} isMe={a.roster_id === myId} winner={winner} showRanks={showRanks} weekFinal={weekFinal} />
      <TeamRow team={b} state={state} isMe={b.roster_id === myId} winner={winner} showRanks={showRanks} weekFinal={weekFinal} />
    </Pressable>
  );
}

// Older servers don't send ranked; the old 50-point rule applies.
const isRanked = (t: MatchupTeam) => t.ranked ?? t.score >= 50;

function TeamRow({ team, state, isMe, winner, showRanks, weekFinal }: {
  team: MatchupTeam; state: 'pre' | 'live' | 'final'; isMe: boolean; winner: number | null; showRanks: boolean; weekFinal: boolean;
}) {
  // While the week is live: a team whose starters are all finished gets a dark gold FINAL tag under its score (Tommy, 2026-11-30, option D).
  const teamDone = !weekFinal && team.playing === 0 && team.to_play === 0 && team.locked != null;
  const lost = winner != null && winner !== team.roster_id;
  const ranked = isRanked(team);
  return (
    <View style={[styles.teamRow, lost && styles.lost]}>
      {showRanks ? (
        ranked ? (
          // Solid once the rank is locked (or the week is final); outlined with a small "PROJ" while it can still change.
          team.locked !== false ? (
            <View style={[styles.rank, team.top5 && styles.rankTop5]}>
              <Text style={[styles.rankText, team.top5 && styles.rankTextTop5]}>{team.rank}</Text>
            </View>
          ) : (
            <View style={styles.rankCol}>
              <View style={[styles.rank, styles.rankProj, team.top5 && styles.rankProjTop5]}>
                <Text style={[styles.rankText, team.top5 && styles.rankTextProjTop5]}>{team.rank}</Text>
              </View>
              <Text style={styles.rankProjLabel}>PROJ</Text>
            </View>
          )
        ) : <View style={styles.rankBlank} />
      ) : null}
      <Avatar uri={team.avatar} name={teamLabel(team)} size={30} me={isMe} />
      <View style={styles.nameBox}>
        <Text style={styles.teamName} numberOfLines={2} adjustsFontSizeToFit minimumFontScale={0.85}>{teamLabel(team)}</Text>
        {isMe ? <Text style={styles.you}>YOU</Text> : null}
        {team.record ? <Text style={styles.record}>{team.record}</Text> : null}
      </View>
      <View style={styles.scoreBox}>
        <View style={styles.scoreLine}>
          <Text style={[styles.score, state === 'pre' && styles.scorePre]}>{team.score.toFixed(2)}</Text>
          {winner === team.roster_id ? <Text style={styles.winArrow}>◀</Text> : null}
        </View>
        {teamDone ? <Text style={styles.finalTag}>FINAL</Text>
          : state !== 'final' && team.projected != null ? <Text style={styles.proj}>proj {team.projected.toFixed(1)}</Text> : null}
      </View>
    </View>
  );
}

const styles = StyleSheet.create({
  content: { gap: 12 },
  titleRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  weekPicker: {
    flexDirection: 'row', alignItems: 'center', gap: 10, borderWidth: 1, borderColor: colors.line,
    borderRadius: 12, paddingHorizontal: 12, paddingVertical: 8,
  },
  arrow: { color: colors.gold, fontSize: 22, fontWeight: '700' },
  dim: { opacity: 0.3 },
  weekText: { color: colors.text, fontSize: 16 },
  card: { borderRadius: 16, backgroundColor: colors.row, overflow: 'hidden', borderWidth: 1, borderColor: '#1B2E24' },
  myCard: { borderColor: colors.gold, borderWidth: 1.5 },
  teamRow: { flexDirection: 'row', alignItems: 'center', paddingLeft: 16, paddingRight: 14, paddingTop: 10, paddingBottom: 8, gap: 10 },
  lost: { opacity: 0.5 },
  rank: { width: 26, height: 26, borderRadius: 13, backgroundColor: colors.card, alignItems: 'center', justifyContent: 'center' },
  rankBlank: { width: 26, height: 26 },
  rankTop5: { backgroundColor: colors.gold },
  rankText: { color: colors.muted, fontSize: 12, fontWeight: '800' },
  rankCol: { width: 26, alignItems: 'center' },
  rankProj: { backgroundColor: 'transparent', borderWidth: 1.5, borderColor: '#5E7066', borderStyle: 'solid' },
  rankProjTop5: { borderColor: colors.gold, borderStyle: 'solid', borderWidth: 2, backgroundColor: 'rgba(194,164,92,0.08)' },
  rankTextProjTop5: { color: colors.gold },
  rankProjLabel: { color: colors.muted, fontSize: 7.5, fontWeight: '800', letterSpacing: 0.5, opacity: 0.8, marginTop: 2 },
  rankTextTop5: { color: colors.bg },
  nameBox: { flexDirection: 'row', alignItems: 'center', gap: 6, flexShrink: 1 },
  teamName: { color: colors.text, fontSize: 16, fontWeight: '800', flexShrink: 1 },
  you: { color: colors.gold, fontSize: 9.5, fontWeight: '800', letterSpacing: 0.6, backgroundColor: '#2A2A1A', paddingHorizontal: 6, paddingVertical: 2, borderRadius: 6, overflow: 'hidden' },
  record: { color: colors.muted, opacity: 0.6, fontSize: 11, fontWeight: '600' },
  scoreBox: { marginLeft: 'auto', alignItems: 'flex-end', minWidth: 86 },
  scoreLine: { flexDirection: 'row', alignItems: 'center', gap: 5 },
  score: { color: colors.text, fontSize: 21, fontWeight: '900' },
  scorePre: { opacity: 0.4 },
  winArrow: { color: colors.text, fontSize: 10 },
  proj: { color: colors.muted, fontSize: 10.5, fontWeight: '600', opacity: 0.55, marginTop: 1 },
  // Same dark gold as the YOU tag.
  finalTag: { color: colors.gold, fontSize: 9.5, fontWeight: '800', letterSpacing: 1.2, backgroundColor: '#2A2A1A', paddingHorizontal: 6, paddingVertical: 2, borderRadius: 6, overflow: 'hidden', marginTop: 3 },
  badge: { fontSize: 11, fontWeight: '800', letterSpacing: 1, paddingHorizontal: 10, paddingVertical: 3, borderRadius: 10, overflow: 'hidden' },
  liveBadge: { color: colors.live, backgroundColor: '#163626' },
  finalBadge: { color: colors.muted, backgroundColor: colors.row },
});
