import { router } from 'expo-router';
import { useState } from 'react';
import { ActivityIndicator, Alert, Animated, Modal, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { PlayerFace } from '../PlayerFace';
import { Pressable } from '../Pressable';
import { SheetScrollProvider, useSheetScroll, useSwipeClose } from '../SwipeSheet';
import { ui } from '../ui';
import { apiSend, type WaiverSheet, useApi } from '../../lib/api';
import { colors } from '../../lib/theme';

// The Market's Bid and Drop half sheets (Tommy, 2026-12-03, option A): one sheet with the amount on top and, when
// the roster is full, the whole roster below to pick who goes. Dead cap only shows on the player you pick. "You have"
// is cap space left: a bid comes out of it, and a win may still take you over (forfeit if you start Sunday over).

export type SheetPlayer = { player_id: string; name: string; pos: string; nfl_team: string };
type Mine = WaiverSheet['players'][number];

const RED = '#E08A8A';
const GREEN = colors.live;
// $3 for whole dollars, $2.50 otherwise; negative as -$3.
export const usd = (n: number) => {
  const a = Math.abs(Math.round(n * 100) / 100);
  return `${n < 0 ? '-' : ''}$${Number.isInteger(a) ? a.toFixed(0) : a.toFixed(2)}`;
};
const capLeft = (d: WaiverSheet) => d.cap_left ?? d.faab_left;
// What dropping him frees this season: his cap hit off, the dead cap that stays behind on.
const frees = (p: Mine | null | undefined) => (p ? p.salary - p.dead_cap.this_season : 0);
const yearsLeft = (p: Mine) => p.dead_cap.by_season?.length ?? null;
const contract = (p: Mine) => `${usd(p.salary)}${yearsLeft(p) ? ` · ${yearsLeft(p)}y` : ''}`;
const deadText = (p: Mine) => (p.dead_cap.total ? p.dead_cap_text : 'Free to drop');

function Sheet({ open, onClose, children }: { open: boolean; onClose: () => void; children: React.ReactNode }) {
  const insets = useSafeAreaInsets();
  const swipe = useSwipeClose(open, onClose);
  return (
    <Modal visible={open} animationType="slide" transparent onRequestClose={onClose}>
      <Pressable style={styles.shade} onPress={onClose} />
      <Animated.View {...swipe.handlers} style={[styles.sheet, { paddingBottom: insets.bottom + 12 }, swipe.style]}>
        <View style={styles.grab} />
        <SheetScrollProvider value={swipe.scroll}>{children}</SheetScrollProvider>
      </Animated.View>
    </Modal>
  );
}

function Head({ p, title, sub }: { p: SheetPlayer; title: string; sub: string }) {
  return (
    <View style={styles.head}>
      <PlayerFace name={p.name} team={p.nfl_team} pos={p.pos} size={44} />
      <View style={ui.flex}>
        <Text style={styles.title} numberOfLines={1}>{title}</Text>
        <Text style={ui.sub} numberOfLines={1}>{sub}</Text>
      </View>
    </View>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: 'red' | 'green' }) {
  return (
    <View>
      <Text style={styles.statLabel}>{label}</Text>
      <Text style={[styles.statValue, tone === 'red' && { color: RED }, tone === 'green' && { color: GREEN }]}>{value}</Text>
    </View>
  );
}

// ---- Bid (or Sun/Mon Add $1) --------------------------------------------------------------------------------------

export function BidSheet({ player, onClose, onDone }: { player: SheetPlayer | null; onClose: () => void; onDone?: () => void }) {
  return (
    <Sheet open={!!player} onClose={onClose}>
      {player ? <BidForm player={player} onDone={() => { onClose(); onDone?.(); }} /> : null}
    </Sheet>
  );
}

// The sheet's body, also used full screen by /bid/[id] (player page and Transactions open that).
export function BidForm({ player, onDone }: { player: SheetPlayer; onDone: () => void }) {
  const { data, error, loading } = useApi<WaiverSheet>(`/waivers/player/${player.player_id}`);
  const [bid, setBid] = useState<string | null>(null);
  const [drop, setDrop] = useState<string | null | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const sheetScroll = useSheetScroll();

  if (!data) {
    return <View style={styles.wait}>{loading ? <ActivityIndicator color={colors.gold} /> : <Text style={ui.sub}>{error ?? 'Try again.'}</Text>}</View>;
  }
  const sunday = data.free_agency_open;
  const amount = bid ?? String(data.my_bid?.bid ?? 1);
  const value = /^\d+$/.test(amount) ? Number(amount) : NaN;
  const dropId = drop === undefined ? data.my_bid?.drop_player_id ?? null : drop;
  // Taxi and IR players can be dropped too (Tommy, 2026-12-20: normal rules, as long as the roster stays within its
  // limit). They don't hold a roster spot, so dropping one doesn't make room on a full roster.
  const roster = [...data.players.filter((p) => !p.designation), ...data.players.filter((p) => p.designation)];
  const dropping = data.players.find((p) => p.player_id === dropId) ?? null;
  const salary = sunday ? 1 : Math.max(1, value || 0); // a $0 win still signs at $1
  const left = capLeft(data);
  const after = left + frees(dropping) - salary;
  const ceiling = data.salary_cap ?? 225;
  const bad = !sunday && (Number.isNaN(value) || value > ceiling);
  const needDrop = data.roster_full && (!dropping || !!dropping.designation);
  const set = (n: number) => setBid(String(Math.max(0, Math.min(ceiling, n))));
  const room = Math.max(0, Math.floor(left + frees(dropping)));
  const runs = `runs ${data.next_run.replace(' 3 AM', ' 3 AM ET')}`;

  async function send() {
    setBusy(true);
    try {
      if (sunday) {
        await apiSend('POST', '/waivers/add', { player_id: player.player_id, drop_player_id: dropId });
        Alert.alert('Signed', `${player.name} is on your roster at $1 for this season.`);
      } else {
        await apiSend('POST', '/waivers/bid', { player_id: player.player_id, bid: value, drop_player_id: dropId });
        Alert.alert('Bid placed', `${usd(value)} on ${player.name}. Bids run ${data!.next_run}.`);
      }
      onDone();
    } catch (e) {
      Alert.alert('Not saved', e instanceof Error ? e.message : 'Try again.');
    } finally {
      setBusy(false);
    }
  }

  async function cancel() {
    if (!data?.my_bid) return;
    setBusy(true);
    try {
      await apiSend('POST', `/waivers/bid/${data.my_bid.id}/cancel`);
      onDone();
    } catch (e) {
      Alert.alert('Not cancelled', e instanceof Error ? e.message : 'Try again.');
    } finally {
      setBusy(false);
    }
  }

  const you = left < 0 ? `you're ${usd(-left)} over the cap` : `you have ${usd(left)}`;
  const label = sunday ? 'Add now for $1' : data.my_bid ? `Update bid to ${usd(value || 0)}` : `Bid ${usd(value || 0)}`;
  const off = busy || data.locked || needDrop || bad || !data.enabled;
  return (
    <>
      <Head p={player} title={`${sunday ? 'Add' : 'Bid on'} ${player.name}`}
        sub={[player.pos, player.nfl_team, sunday ? 'signs right away' : runs, you].filter(Boolean).join(' · ')} />
      {!data.enabled ? <Text style={styles.warn}>Pickups in the app turn on when the league leaves Sleeper.</Text> : null}
      {data.locked ? <Text style={styles.warn}>His game has already started, so he can't be added this week.</Text> : null}

      {sunday ? (
        <Text style={[ui.sub, styles.center, styles.gap]}>Free agency is open: he signs right away for $1 this season.</Text>
      ) : (
        <>
          <View style={styles.amountRow}>
            <Pressable style={styles.step} onPress={() => set((value || 0) - 1)} hitSlop={6}><Text style={styles.stepText}>−</Text></Pressable>
            <View style={styles.amountBox}>
              <Text style={styles.dollar}>$</Text>
              <TextInput value={amount} onChangeText={(t) => setBid(t.replace(/[^0-9]/g, ''))} keyboardType="number-pad" style={styles.amount} maxLength={3} />
            </View>
            <Pressable style={styles.step} onPress={() => set((value || 0) + 1)} hitSlop={6}><Text style={styles.stepText}>+</Text></Pressable>
          </View>
          <View style={styles.quick}>
            {[0, 1, 5, 10].map((n) => (
              <Pressable key={n} onPress={() => set(n)} style={styles.q}><Text style={styles.qText}>{usd(n)}</Text></Pressable>
            ))}
            <Pressable onPress={() => set(room)} style={styles.q}><Text style={styles.qText}>Max</Text></Pressable>
          </View>
        </>
      )}

      {data.roster_full || roster.some((p) => p.designation) ? (
        <>
          <Text style={styles.label}>{data.roster_full ? 'YOUR ROSTER IS FULL · PICK WHO TO DROP' : 'DROP SOMEONE TOO? (OPTIONAL)'}</Text>
          <ScrollView style={styles.list} {...sheetScroll}>
            {roster.map((p) => {
              const on = dropId === p.player_id;
              return (
                <Pressable key={p.player_id} disabled={p.locked} onPress={() => setDrop(on ? null : p.player_id)} style={[styles.rr, p.locked && styles.dim]}>
                  <PlayerFace name={p.name} team={p.nfl_team} pos={p.pos} size={32} />
                  <View style={ui.flex}>
                    <Text style={styles.rn} numberOfLines={1}>{p.name} <Text style={styles.tm}>{p.nfl_team}</Text></Text>
                    <Text style={ui.sub} numberOfLines={1}>
                      {contract(p)}
                      {p.locked ? ' · Locked, his game started' : on ? <Text style={{ color: p.dead_cap.total ? RED : GREEN }}>{` · ${deadText(p)}`}</Text> : null}
                      {p.designation ? ` · ${p.designation === 'ir' ? 'IR' : 'Taxi'}, doesn't free a spot` : null}
                    </Text>
                  </View>
                  <View style={[styles.radio, on && styles.radioOn]} />
                </Pressable>
              );
            })}
          </ScrollView>
        </>
      ) : null}
      {!data.roster_full ? (
        <View style={styles.sum}>
          <Stat label="Roster" value={data.roster_slots ? `${data.roster_count ?? 0} of ${data.roster_slots}` : 'Open spot'} />
          <Stat label="Salary if you win" value={`${usd(salary)} this season`} />
          <Stat label="Cap after" value={after < 0 ? `${usd(-after)} over` : `${usd(after)} left`} tone={after < 0 ? 'red' : undefined} />
        </View>
      ) : null}

      {!bad && after < 0 && !needDrop ? (
        <Text style={styles.warn}>A win puts you {usd(-after)} over the cap. Get under before Sunday's first kickoff or you forfeit that week.</Text>
      ) : null}
      {bad ? <Text style={styles.warn}>Bids are whole dollars, up to the {usd(ceiling)} cap.</Text> : null}

      <Pressable disabled={off} onPress={send} style={[styles.btn, off && styles.btnOff]}>
        {busy ? <ActivityIndicator color={colors.bg} /> : <Text style={styles.btnText}>{label}{dropping ? ` · drop ${shortName(dropping.name)}` : ''}</Text>}
      </Pressable>
      {needDrop && !data.locked ? (
        <Text style={[ui.sub, styles.center]}>
          {dropping ? `${shortName(dropping.name)} is on ${dropping.designation === 'ir' ? 'IR' : 'taxi'}, so dropping him doesn't open a spot. Drop him from My Team, then pick someone else here.` : 'Pick someone to drop first.'}
        </Text>
      ) : null}
      {data.my_bid && !sunday ? (
        <Pressable onPress={cancel} disabled={busy} hitSlop={8}><Text style={[styles.cancel, { color: RED }]}>Cancel my bid</Text></Pressable>
      ) : null}
    </>
  );
}

// ---- Drop (your own player, from Rostered) -------------------------------------------------------------------------

export function DropSheet({ player, onClose, onDone }: { player: SheetPlayer | null; onClose: () => void; onDone?: () => void }) {
  return (
    <Sheet open={!!player} onClose={onClose}>
      {player ? <DropForm player={player} onClose={onClose} onDone={() => { onClose(); onDone?.(); }} /> : null}
    </Sheet>
  );
}

function DropForm({ player, onClose, onDone }: { player: SheetPlayer; onClose: () => void; onDone: () => void }) {
  const { data, error, loading } = useApi<WaiverSheet>(`/waivers/player/${player.player_id}`);
  const [busy, setBusy] = useState(false);
  const me = data?.players.find((p) => p.player_id === player.player_id);
  if (!data || !me) {
    return <View style={styles.wait}>{loading ? <ActivityIndicator color={colors.gold} /> : <Text style={ui.sub}>{error ?? "He isn't on your roster anymore."}</Text>}</View>;
  }
  const seasons = me.dead_cap.by_season ?? [];
  const after = capLeft(data) + frees(me);
  const years = seasons.length;

  async function drop() {
    setBusy(true);
    try {
      await apiSend('POST', '/my-team/drop', { player_id: player.player_id });
      onDone();
    } catch (e) {
      Alert.alert('Not dropped', e instanceof Error ? e.message : 'Try again.');
    } finally {
      setBusy(false);
    }
  }

  const off = busy || me.locked || !data.enabled;
  return (
    <>
      <Head p={player} title={`Drop ${player.name}?`}
        sub={[player.pos, player.nfl_team, `${usd(me.salary)} ${years > 1 ? 'a season' : 'this season'}`,
          years ? `${years} year${years === 1 ? '' : 's'} left${years > 1 ? ` (${seasons.map((s) => s.season).join(', ')})` : ''}` : null].filter(Boolean).join(' · ')} />
      <View style={styles.sum}>
        <Stat label="Dead cap" value={me.dead_cap.total ? me.dead_cap_text.replace(' dead cap', '') : '$0'} tone={me.dead_cap.total ? 'red' : 'green'} />
        <Stat label="Cap after" value={after < 0 ? `${usd(-after)} over` : `${usd(after)} left`} tone={after < 0 ? 'red' : undefined} />
        {data.roster_slots ? <Stat label="Roster" value={`${Math.max(0, (data.roster_count ?? 1) - (me.designation ? 0 : 1))} of ${data.roster_slots}`} /> : null}
      </View>
      {me.dead_cap.total && seasons.length > 1 ? (
        <>
          <Text style={styles.label}>WHAT IT COSTS</Text>
          {seasons.map((s) => (
            <View key={s.season} style={styles.rr}>
              <View style={ui.flex}>
                <Text style={styles.rn}>{s.season}</Text>
                <Text style={ui.sub}>{`${usd(s.salary)} salary off · ${usd(s.amount)} dead cap`}</Text>
              </View>
              <Text style={[styles.dc, { color: GREEN }]}>saves {usd(s.salary - s.amount)}</Text>
            </View>
          ))}
        </>
      ) : null}
      <Text style={[ui.sub, styles.center, styles.gap]}>
        {me.locked ? "His game has already started, so he can't be dropped this week."
          : !data.enabled ? 'Drops in the app turn on when the league leaves Sleeper.'
          : 'He becomes a free agent right away. Anyone can bid on him.'}
      </Text>
      <Pressable disabled={off} onPress={drop} style={[styles.btn, styles.btnRed, off && styles.btnOff]}>
        {busy ? <ActivityIndicator color={colors.text} /> : <Text style={[styles.btnText, { color: colors.text }]}>Drop him</Text>}
      </Pressable>
      <Pressable onPress={onClose} hitSlop={8}><Text style={styles.cancel}>Cancel</Text></Pressable>
    </>
  );
}

// "Kenneth Gainwell" -> "K. Gainwell"
const shortName = (name: string) => {
  const [first, ...rest] = name.split(' ');
  return rest.length ? `${first[0]}. ${rest.join(' ')}` : first;
};

// Where Trade goes from Market: the trade page with him already in the offer.
export const openTrade = (p: { player_id: string; name: string; team_id?: string | null }) =>
  p.team_id && router.push({ pathname: '/trade/[teamId]', params: { teamId: p.team_id, add: p.player_id, from: p.name } });

const styles = StyleSheet.create({
  shade: { flex: 1, backgroundColor: 'rgba(0,0,0,0.55)' },
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '88%', backgroundColor: '#0C2419', paddingHorizontal: 18, paddingTop: 10,
    borderTopLeftRadius: 24, borderTopRightRadius: 24, borderTopWidth: 1, borderColor: colors.gold },
  grab: { alignSelf: 'center', width: 40, height: 5, borderRadius: 3, backgroundColor: colors.line, marginBottom: 12 },
  wait: { paddingVertical: 40, alignItems: 'center' },
  head: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  title: { color: colors.text, fontSize: 18, fontWeight: '800' },
  amountRow: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 20, marginTop: 16, marginBottom: 6 },
  step: { width: 46, height: 46, borderRadius: 23, borderWidth: 1, borderColor: colors.gold, alignItems: 'center', justifyContent: 'center' },
  stepText: { color: colors.gold, fontSize: 26, fontWeight: '700', marginTop: -2 },
  amountBox: { flexDirection: 'row', alignItems: 'center', justifyContent: 'center', minWidth: 110 },
  dollar: { color: colors.text, fontSize: 40, fontWeight: '800' },
  amount: { color: colors.text, fontSize: 46, fontWeight: '800', minWidth: 40, textAlign: 'center', padding: 0 },
  quick: { flexDirection: 'row', justifyContent: 'center', gap: 6, marginTop: 6, marginBottom: 4 },
  q: { borderWidth: 1, borderColor: colors.line, borderRadius: 12, paddingHorizontal: 10, paddingVertical: 4 },
  qText: { color: colors.muted, fontSize: 12, fontWeight: '700' },
  label: { color: colors.gold, fontSize: 11, fontWeight: '800', letterSpacing: 1, marginTop: 14, marginBottom: 6 },
  list: { maxHeight: 300 },
  rr: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 8, borderBottomWidth: 1, borderBottomColor: '#1b3326' },
  rn: { color: colors.text, fontSize: 14, fontWeight: '700' },
  tm: { color: colors.muted, fontSize: 11, fontWeight: '700' },
  dc: { fontSize: 12, fontWeight: '800' },
  dim: { opacity: 0.45 },
  radio: { width: 22, height: 22, borderRadius: 11, borderWidth: 2, borderColor: colors.line },
  radioOn: { borderColor: colors.gold, borderWidth: 7 },
  sum: { flexDirection: 'row', justifyContent: 'space-between', backgroundColor: colors.card, borderRadius: 12, padding: 12, marginTop: 12 },
  statLabel: { color: colors.muted, fontSize: 12 },
  statValue: { color: colors.text, fontSize: 14, fontWeight: '800', marginTop: 2 },
  warn: { color: RED, fontSize: 12, textAlign: 'center', marginTop: 10 },
  center: { textAlign: 'center', marginTop: 8 },
  gap: { marginTop: 12 },
  btn: { backgroundColor: colors.gold, borderRadius: 14, paddingVertical: 14, alignItems: 'center', marginTop: 12 },
  btnRed: { backgroundColor: colors.danger },
  btnOff: { opacity: 0.4 },
  btnText: { color: colors.bg, fontSize: 16, fontWeight: '800' },
  cancel: { color: colors.muted, fontSize: 13, textAlign: 'center', marginTop: 12 },
});
