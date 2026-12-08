import { router, useLocalSearchParams } from 'expo-router';
import { useEffect, useMemo, useState } from 'react';
import { Alert, Animated, Linking, Modal, ScrollView, StyleSheet, Text, TextInput, View } from 'react-native';
import { Pressable } from '../../components/Pressable';
import { useSwipeClose } from '../../components/SwipeSheet';

import { Avatar, Headshot } from '../../components/Pictures';
import { ErrorState, Loading } from '../../components/ScreenState';
import { Back, Screen, Title, firstName, money, ui } from '../../components/ui';
import { type TradeAsset, type TradeBuilder, type TradePick, type TradeSideData, type TradeWindow, apiSend, useApi } from '../../lib/api';
import { colors } from '../../lib/theme';

export { ScreenError as ErrorBoundary } from '../../components/ScreenState';

const FAIR_BAND = 0.05;
const POSITIONS = ['All', 'QB', 'RB', 'WR', 'TE'] as const;
const ids = (value?: string) => new Set((value ?? '').split(',').filter(Boolean));

// Cap space by season: { 2026: 5, 2027: 3 }. Each side can send a different amount each season.
type CapByYear = Record<number, number>;
const CAP_YEARS_AHEAD = 3; // this season and the next three (same as the server)
const capTotal = (c: CapByYear) => Object.values(c).reduce((n, v) => n + (v > 0 ? v : 0), 0);
const capYears = (c: CapByYear) => Object.keys(c).map(Number).filter((y) => c[y] > 0).sort();
const shortYear = (y: number) => `'${String(y).slice(-2)}`;

// Your share of the value that moves (same read as api/trade_offers.grade): players with their contracts, picks and
// cap space, on one value scale.
function grade(gives: number, gets: number) {
  const total = gives + gets;
  if (total <= 0) return null;
  const share = gets / total;
  const lean = Math.abs(share - 0.5) <= FAIR_BAND ? 'fair' : share > 0.5 ? 'you' : 'them';
  return { share, lean, pct: Math.round(Math.abs(share - 0.5) * 200) };
}

// The trade page: opened from a player page or a team page ("Trade"), from Transactions ("Counter"), or by the GM.
// Two columns side by side: what you receive and what they receive. "+ Add" opens a sheet with that team's players
// and picks. After the league's trade deadline it shows only the closed screen.
const lastName = (name: string) => name.split(' ').slice(1).join(' ') || name;

export default function TradePage() {
  const { teamId, add, give, get, parent, revise, from } = useLocalSearchParams<{ teamId: string; add?: string; give?: string; get?: string; parent?: string; revise?: string; from?: string }>();
  const { data, error, loading, reload } = useApi<TradeBuilder>(`/trade-builder/${teamId}${add ? `?add=${add}` : ''}`);
  const [mine, setMine] = useState<Set<string>>(() => ids(give));
  const [theirs, setTheirs] = useState<Set<string>>(() => new Set([...ids(get), ...(add ? [`p:${add}`] : [])]));
  const [adding, setAdding] = useState<'me' | 'them' | null>(null);
  // Cap space each side sends, by season: any amount (Tommy, 2026-11-17: no limit), staggered across years if wanted.
  const [cap, setCap] = useState<{ me: CapByYear; them: CapByYear }>({ me: {}, them: {} });
  const [sending, setSending] = useState(false);

  const picked = useMemo(() => {
    if (!data?.me || !data?.them) return null;
    const take = (side: TradeSideData, chosen: Set<string>) => ({
      players: side.players.filter((p) => chosen.has(p.contract_id) || chosen.has(`p:${p.player_id}`)),
      picks: side.picks.filter((p) => chosen.has(p.pick_id)),
    });
    return { give: take(data.me, mine), get: take(data.them, theirs) };
  }, [data, mine, theirs]);

  // The GM's take: a few sentences on how this trade changes your team (Tommy, 2026-12-03). It waits until you stop
  // changing the trade for a moment, and the server remembers each trade for a few hours, so it stays cheap.
  const takeBody = useMemo(() => {
    if (!picked || !data?.them) return null;
    const pieces = (s: NonNullable<typeof picked>['give']) => [...s.players.map((p) => ({ contract_id: p.contract_id })), ...s.picks.map((p) => ({ pick_id: p.pick_id }))];
    const give = pieces(picked.give);
    const get = pieces(picked.get);
    if (!give.length && !get.length) return null;
    return JSON.stringify({ to_team_id: data.them.team_id, give, get, give_cap: cap.me, get_cap: cap.them });
  }, [picked, data, cap]);
  const [gmTake, setGmTake] = useState<{ body: string; text: string | null; failed?: boolean } | null>(null);
  useEffect(() => {
    if (!takeBody || data?.window?.open === false) return;
    let live = true;
    const timer = setTimeout(async () => {
      setGmTake({ body: takeBody, text: null });
      try {
        const out = await apiSend<{ text: string }>('POST', `/trade-builder/${teamId}/take`, JSON.parse(takeBody));
        if (live) setGmTake({ body: takeBody, text: out.text || null, failed: !out.text });
      } catch {
        if (live) setGmTake({ body: takeBody, text: null, failed: true });
      }
    }, 900);
    return () => { live = false; clearTimeout(timer); };
  }, [takeBody, teamId, data?.window?.open]);

  if (loading && !data) return <Loading label="trade builder" />;
  if (error && !data) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;
  if (data.window && !data.window.open) return <Closed window={data.window} from={from} />;
  if (!picked) return null;

  const value = (s: { players: TradeAsset[]; picks: TradePick[] }) => s.players.reduce((n, p) => n + p.value, 0) + s.picks.reduce((n, p) => n + p.value, 0);
  const salary = (s: { players: TradeAsset[] }) => s.players.reduce((n, p) => n + p.salary, 0);
  const dollar = data.cap_dollar_value ?? 0;
  const g = grade(value(picked.give) + dollar * capTotal(cap.me), value(picked.get) + dollar * capTotal(cap.them));
  const me = firstName(data.me.owner_name);
  const them = firstName(data.them.owner_name);
  const season = data.season ?? new Date().getFullYear();
  // Cap after the trade, this season and any later season that has cap space in the deal. A player's salary counts in
  // each season his contract still runs.
  const salaryIn = (s: { players: TradeAsset[] }, k: number) => s.players.reduce((n, p) => n + (Math.max(1, p.years) > k ? p.salary : 0), 0);
  const spaceIn = (side: TradeSideData, y: number) => (y === season ? side.cap_space : side.cap_by_year?.find((c) => c.season === y)?.space);
  const capYearsShown = [...new Set([season, ...capYears(cap.me), ...capYears(cap.them)])].sort();
  const capAfter = capYearsShown.map((y) => {
    const k = y - season;
    const mySpace = spaceIn(data.me, y);
    const theirSpace = spaceIn(data.them, y);
    const moved = (cap.them[y] ?? 0) - (cap.me[y] ?? 0);
    return {
      year: y,
      me: mySpace == null ? null : mySpace + salaryIn(picked.give, k) - salaryIn(picked.get, k) + moved,
      them: theirSpace == null ? null : theirSpace + salaryIn(picked.get, k) - salaryIn(picked.give, k) - moved,
    };
  });
  const over = capAfter.some((c) => (c.me ?? 0) < 0 || (c.them ?? 0) < 0);
  const assets = picked.give.players.length + picked.give.picks.length + picked.get.players.length + picked.get.picks.length;
  const ready = assets > 0 && (picked.give.players.length + picked.give.picks.length + (capTotal(cap.me) > 0 ? 1 : 0)) > 0
    && (picked.get.players.length + picked.get.picks.length + (capTotal(cap.them) > 0 ? 1 : 0)) > 0;
  const capBody = (c: CapByYear) => Object.fromEntries(capYears(c).map((y) => [String(y), c[y]]));
  // "What this does for you" (Tommy, 2026-12-03: "Even" alone was too thin). Only your side, never a winner, and all
  // from numbers already on this page, so it costs nothing.
  const facts = ((): { key: string; text: string; bad?: boolean }[] => {
    const lines: { key: string; text: string; bad?: boolean }[] = [];
    const ppgIn = picked.get.players.filter((p) => p.ppg != null);
    const ppgOut = picked.give.players.filter((p) => p.ppg != null);
    if (ppgIn.length || ppgOut.length) {
      const net = ppgIn.reduce((n, p) => n + (p.ppg ?? 0), 0) - ppgOut.reduce((n, p) => n + (p.ppg ?? 0), 0);
      const who = [...ppgIn.map((p) => `${lastName(p.name)} ${p.ppg!.toFixed(1)} in`), ...ppgOut.map((p) => `${lastName(p.name)} ${p.ppg!.toFixed(1)} out`)].join(', ');
      lines.push({ key: 'pts', text: `Points: ${net >= 0 ? '+' : '−'}${Math.abs(net).toFixed(1)} a week (${who})` });
    }
    const posIn = picked.get.players.map((p) => p.pos);
    const posOut = picked.give.players.map((p) => p.pos);
    const rooms = [...new Set([...posIn, ...posOut])].map((pos) => [pos, posIn.filter((x) => x === pos).length - posOut.filter((x) => x === pos).length] as const)
      .filter(([, n]) => n !== 0).map(([pos, n]) => `${n > 0 ? '+' : '−'}${Math.abs(n)} ${pos}`);
    if (rooms.length) lines.push({ key: 'rooms', text: `Roster: ${rooms.join(' · ')}` });
    picked.get.players.forEach((p) => lines.push({ key: `c${p.contract_id}`, text: `${lastName(p.name)}: ${money(p.salary)} a year through ${season + Math.max(1, p.years) - 1}` }));
    const mine = capAfter.filter((c) => c.me != null);
    if (mine.length) lines.push({ key: 'cap', bad: mine.some((c) => (c.me ?? 0) < 0),
      text: `Cap left: ${mine.map((c) => `${money(c.me!)} in ${c.year}`).join(' · ')}${mine.some((c) => (c.me ?? 0) < 0) ? ' · over the cap' : ''}` });
    if (capAfter.some((c) => (c.them ?? 0) < 0)) lines.push({ key: 'them', bad: true, text: `${them} would be over the cap` });
    if (picked.give.picks.length) lines.push({ key: 'pg', text: `You give up ${picked.give.picks.map((p) => p.label).join(', ')}` });
    if (picked.get.picks.length) lines.push({ key: 'pr', text: `You get ${picked.get.picks.map((p) => p.label).join(', ')}` });
    return lines;
  })();
  // With the GM's take showing, only the warnings stay as lines; without it (still reading, or it failed) the plain
  // numbers show as before.
  const takeNow = gmTake && gmTake.body === takeBody ? gmTake : null;
  const forYou = takeNow?.text ? facts.filter((l) => l.bad) : facts;
  // The read never names a winner (Tommy, 2026-11-17): "Even", or nothing.
  const lean = g?.lean === 'fair' ? 'Even' : '';
  // Tapping the GM read opens the GM with this exact trade to talk over (Tommy, 2026-12-03).
  const listOf = (side: { players: { name: string }[]; picks: { label: string }[] }, c: CapByYear) =>
    [...side.players.map((p) => p.name), ...side.picks.map((p) => p.label), ...(capTotal(c) > 0 ? [`$${capTotal(c)} cap space`] : [])].join(', ') || 'nothing';
  const askGm = () => router.navigate({ pathname: '/front-office', params: {
    q: `Trade with ${data.them.owner_name}: I get ${listOf(picked.get, cap.them)}; ${them} gets ${listOf(picked.give, cap.me)}. Is this fair, and what would you change?`,
    at: String(Date.now()) } });

  const toggle = (side: 'me' | 'them', key: string, alt?: string) => {
    const [set, setter] = side === 'me' ? [mine, setMine] : [theirs, setTheirs];
    const next = new Set(set);
    if (next.has(key) || (alt && next.has(alt))) { next.delete(key); if (alt) next.delete(alt); } else next.add(key);
    setter(next);
  };

  const send = async () => {
    if (!data.enabled) {
      Linking.openURL(`https://sleeper.com/leagues/${data.sleeper_league_id}`);
      return;
    }
    setSending(true);
    try {
      await apiSend('POST', '/trade-offers', {
        to_team_id: data.them.team_id,
        give: [...picked.give.players.map((p) => ({ contract_id: p.contract_id, player_id: p.player_id, name: p.name })), ...picked.give.picks.map((p) => ({ pick_id: p.pick_id, label: p.label }))],
        get: [...picked.get.players.map((p) => ({ contract_id: p.contract_id, player_id: p.player_id, name: p.name })), ...picked.get.picks.map((p) => ({ pick_id: p.pick_id, label: p.label }))],
        give_cap: capBody(cap.me),
        get_cap: capBody(cap.them),
        parent_offer_id: parent ?? null,
      });
      // A revised trade replaces the one you sent: the new offer goes out first, then the old one is cancelled.
      if (revise) {
        try {
          await apiSend('POST', `/trade-offers/${revise}/cancel`);
        } catch {
          Alert.alert('Revised offer sent', 'Your earlier offer could not be cancelled. Cancel it on Transactions.');
        }
      }
      router.replace('/transactions');
    } catch (e) {
      Alert.alert('Offer not sent', e instanceof Error ? e.message : 'Try again.');
    } finally {
      setSending(false);
    }
  };

  return (
    <Screen>
      <Back label="Back" />
      <Title eyebrow={parent ? 'COUNTER OFFER' : revise ? 'REVISE OFFER' : undefined}>Trade</Title>
      <View style={styles.heads}>
        <View style={styles.head}><Avatar uri={data.me.avatar} name={data.me.team_name || data.me.owner_name} size={30} /><Text style={styles.headText} numberOfLines={1}>{`${me} Receives`}</Text></View>
        <View style={styles.swapGap} />
        <View style={styles.head}><Avatar uri={data.them.avatar} name={data.them.team_name || data.them.owner_name} size={30} /><Text style={styles.headText} numberOfLines={1}>{`${them} Receives`}</Text></View>
      </View>
      <View style={styles.cols}>
        <Column players={picked.get.players} picks={picked.get.picks} cap={cap.them} season={data.season} onRemove={(k, alt) => toggle('them', k, alt)}
          onClearCap={() => setCap({ ...cap, them: {} })} onAdd={() => setAdding('them')} />
        <View style={styles.swap}><Text style={styles.swapText}>⇄</Text></View>
        <Column players={picked.give.players} picks={picked.give.picks} cap={cap.me} season={data.season} onRemove={(k, alt) => toggle('me', k, alt)}
          onClearCap={() => setCap({ ...cap, me: {} })} onAdd={() => setAdding('me')} />
      </View>

      <Pressable onPress={askGm} disabled={!assets} style={styles.gm}>
        <View style={styles.gmTop}><Text style={styles.gmTitle}>HOW THIS HELPS YOUR TEAM</Text><Text style={styles.gmLean}>{lean}</Text></View>
        {takeNow?.text ? <Text style={styles.takeText}>{takeNow.text}</Text>
          : assets && !takeNow?.failed ? <Text style={styles.takeWait}>The GM is reading this trade…</Text> : null}
        {forYou.map((l) => (
          <View key={l.key} style={styles.forRow}>
            <Text style={[styles.forDot, l.bad && styles.capBad]}>•</Text>
            <Text style={[styles.forText, l.bad && styles.capBad]}>{l.text}</Text>
          </View>
        ))}
        {assets ? <Text style={styles.gmAsk}>Talk it over with the GM ›</Text> : null}
      </Pressable>

      <Pressable disabled={!ready || sending} onPress={send} style={[styles.send, (!ready || sending) && styles.sendOff]}>
        <Text style={styles.sendText}>{sending ? 'Sending…' : data.enabled ? (parent ? 'Send counter' : revise ? 'Send revised offer' : 'Send offer') : 'Open in Sleeper'}</Text>
      </Pressable>

      <AddSheet
        visible={adding != null}
        title={adding === 'me' ? `Add from your team` : `Add from ${them}`}
        side={adding === 'me' ? data.me : data.them}
        chosen={adding === 'me' ? mine : theirs}
        season={data.season}
        onToggle={(k, alt) => adding && toggle(adding, k, alt)}
        sender={adding === 'me' ? 'You' : them}
        cap={adding ? cap[adding] : {}}
        onCap={(y, n) => adding && setCap({ ...cap, [adding]: { ...cap[adding], [y]: n } })}
        onClose={() => setAdding(null)}
      />
    </Screen>
  );
}

const thru = (p: TradeAsset, season?: number) => (season ? `thru ${season + Math.max(1, p.years) - 1}` : `${p.years} yr${p.years === 1 ? '' : 's'}`);

function Column({ players, picks, cap, season, onRemove, onClearCap, onAdd }: {
  players: TradeAsset[]; picks: TradePick[]; cap: CapByYear; season?: number; onRemove: (key: string, alt?: string) => void; onClearCap: () => void; onAdd: () => void;
}) {
  const total = capTotal(cap);
  const years = capYears(cap);
  const capSub = years.length === 1 && years[0] === season ? 'cap space' : years.map((y) => `${money(cap[y])} in ${shortYear(y)}`).join(' · ');
  return (
    <View style={styles.col}>
      {players.map((p) => (
        <Pressable key={p.contract_id} onPress={() => onRemove(p.contract_id, `p:${p.player_id}`)} style={styles.piece}>
          <Headshot playerId={p.player_id} pos={p.pos} team={p.nfl_team} size={56} />
          <Text style={styles.pieceName} numberOfLines={1}>{p.name}</Text>
          <Text style={styles.pieceSub}>{`${money(p.salary)} · ${thru(p, season)}`}</Text>
          <Text style={styles.remove}>×</Text>
        </Pressable>
      ))}
      {picks.map((p) => (
        <Pressable key={p.pick_id} onPress={() => onRemove(p.pick_id)} style={styles.piece}>
          <View style={styles.pickBig}><Text style={styles.pickBigText}>{`R${p.round}`}</Text></View>
          <Text style={styles.pieceName} numberOfLines={1}>{`${p.year} R${p.round}`}</Text>
          <Text style={styles.pieceSub} numberOfLines={1}>{p.label.includes('(') ? p.label.slice(p.label.indexOf('(') + 1, -1) : 'own pick'}</Text>
          <Text style={styles.remove}>×</Text>
        </Pressable>
      ))}
      {total > 0 ? (
        <Pressable onPress={onClearCap} style={styles.piece}>
          <View style={styles.pickBig}><Text style={styles.pickBigText}>$</Text></View>
          <Text style={styles.pieceName} numberOfLines={1}>{years.length === 1 && years[0] === season ? money(total) : `${money(total)} cap`}</Text>
          <Text style={styles.pieceSub} numberOfLines={2}>{capSub}</Text>
          <Text style={styles.remove}>×</Text>
        </Pressable>
      ) : null}
      <Pressable onPress={onAdd} style={styles.add}><Text style={styles.addText}>+ Add</Text></Pressable>
    </View>
  );
}

function AddSheet({ visible, title, side, chosen, season, sender, cap, onToggle, onCap, onClose }: {
  visible: boolean; title: string; side: TradeSideData; chosen: Set<string>; season?: number; sender: string; cap: CapByYear;
  onToggle: (key: string, alt?: string) => void; onCap: (year: number, amount: number) => void; onClose: () => void;
}) {
  const [tab, setTab] = useState<'Players' | 'Picks' | 'Cap'>('Players');
  const [pos, setPos] = useState<(typeof POSITIONS)[number]>('All');
  const [query, setQuery] = useState('');
  const q = query.trim().toLowerCase();
  const players = side.players.filter((p) => (pos === 'All' || p.pos === pos) && (!q || p.name.toLowerCase().includes(q)));
  const years = [...new Set(side.picks.map((p) => p.year))];
  const isOn = (p: TradeAsset) => chosen.has(p.contract_id) || chosen.has(`p:${p.player_id}`);
  const swipe = useSwipeClose(visible, onClose);
  return (
    <Modal visible={visible} animationType="slide" transparent onRequestClose={onClose}>
      <Pressable style={styles.shade} onPress={onClose} />
      <Animated.View {...swipe.handlers} style={[styles.sheet, swipe.style]}>
        <View style={styles.grab} />
        <View style={styles.sheetTop}><Text style={styles.sheetTitle}>{title}</Text><Pressable onPress={onClose} hitSlop={8}><Text style={styles.done}>Done</Text></Pressable></View>
        <View style={styles.tabs}>
          {(['Players', 'Picks', 'Cap'] as const).map((t) => (
            <Pressable key={t} onPress={() => setTab(t)} style={[styles.tab, tab === t && styles.tabOn]}><Text style={[styles.tabText, tab === t && styles.tabTextOn]}>{t}</Text></Pressable>
          ))}
        </View>
        {tab === 'Players' ? (
          <>
            <TextInput value={query} onChangeText={setQuery} placeholder="Search players" placeholderTextColor={colors.muted} style={styles.search} />
            <View style={styles.chips}>
              {POSITIONS.map((p) => (
                <Pressable key={p} onPress={() => setPos(p)} style={[styles.chip, pos === p && styles.chipOn]}><Text style={[styles.chipText, pos === p && styles.chipTextOn]}>{p}</Text></Pressable>
              ))}
            </View>
          </>
        ) : null}
        {tab === 'Cap' ? <CapPicker cap={cap} side={side} sender={sender} season={season ?? new Date().getFullYear()} onCap={onCap} /> : null}
        <ScrollView style={[styles.list, tab === 'Cap' && styles.hidden]} contentContainerStyle={{ paddingBottom: 30 }} {...swipe.scroll}>
          {tab === 'Cap' ? null : tab === 'Players' ? players.map((p) => (
            <Pressable key={p.contract_id} onPress={() => onToggle(p.contract_id, `p:${p.player_id}`)} style={styles.row}>
              <Headshot playerId={p.player_id} pos={p.pos} team={p.nfl_team} size={40} />
              <View style={ui.flex}>
                <Text style={ui.name} numberOfLines={1}>{p.name}</Text>
                <Text style={ui.sub}>{[p.pos, money(p.salary), thru(p, season), p.ppg != null ? `${p.ppg.toFixed(1)} ppg` : null].filter(Boolean).join(' · ')}</Text>
              </View>
              <View style={[styles.check, isOn(p) && styles.checkOn]}><Text style={styles.checkText}>{isOn(p) ? '✓' : '+'}</Text></View>
            </Pressable>
          )) : years.map((y) => (
            <View key={y}>
              <Text style={styles.year}>{`${y} DRAFT`}</Text>
              {side.picks.filter((p) => p.year === y).map((p) => (
                <Pressable key={p.pick_id} onPress={() => onToggle(p.pick_id)} style={styles.row}>
                  <View style={styles.pick}><Text style={styles.pickText}>{`R${p.round}`}</Text></View>
                  <Text style={[ui.name, ui.flex]}>{p.label}</Text>
                  <View style={[styles.check, chosen.has(p.pick_id) && styles.checkOn]}><Text style={styles.checkText}>{chosen.has(p.pick_id) ? '✓' : '+'}</Text></View>
                </Pressable>
              ))}
            </View>
          ))}
          {tab === 'Players' && !players.length ? <Text style={[ui.sub, styles.empty]}>No players match.</Text> : null}
          {tab === 'Picks' && !years.length ? <Text style={[ui.sub, styles.empty]}>No tradeable picks.</Text> : null}
        </ScrollView>
      </Animated.View>
    </Modal>
  );
}

// Cap space this side sends, one row per season (this one and the next three), each its own amount. Any amount;
// going over the cap is allowed, but a team still over at Sunday's first kickoff takes an automatic loss.
function CapPicker({ cap, side, sender, season, onCap }: {
  cap: CapByYear; side: TradeSideData; sender: string; season: number; onCap: (year: number, amount: number) => void;
}) {
  const years = Array.from({ length: CAP_YEARS_AHEAD + 1 }, (_, i) => season + i);
  const total = capTotal(cap);
  const used = capYears(cap).length;
  const space = (y: number) => (y === season ? side.cap_space : side.cap_by_year?.find((c) => c.season === y)?.space);
  return (
    <ScrollView style={styles.capBox} contentContainerStyle={{ paddingBottom: 30 }} keyboardShouldPersistTaps="handled">
      <Text style={[ui.sub, styles.capHint]}>Send cap space for any season. Each year can be a different amount.</Text>
      {years.map((y) => (
        <CapYearRow key={y} year={y} amount={cap[y] ?? 0} space={space(y)} sender={sender} onChange={(n) => onCap(y, n)} />
      ))}
      <View style={styles.capTotal}>
        <Text style={ui.name}>Total sent</Text>
        <Text style={styles.capTotalValue}>{total > 0 ? `${money(total)} over ${used} season${used === 1 ? '' : 's'}` : '$0'}</Text>
      </View>
    </ScrollView>
  );
}

function CapYearRow({ year, amount, space, sender, onChange }: { year: number; amount: number; space?: number; sender: string; onChange: (n: number) => void }) {
  const [text, setText] = useState(amount ? String(amount) : '');
  const set = (n: number) => {
    const v = Math.max(0, Math.round(n * 100) / 100);
    setText(v ? String(v) : '');
    onChange(v);
  };
  const type = (value: string) => {
    const clean = value.replace(/[^0-9.]/g, '');
    setText(clean);
    const n = Math.round(Number(clean) * 100) / 100;
    onChange(Number.isFinite(n) && n > 0 ? n : 0);
  };
  const has = sender === 'You' ? 'You have' : `${sender} has`;
  return (
    <View style={[styles.capYear, amount > 0 && styles.capYearOn]}>
      <View style={ui.flex}>
        <Text style={styles.capYearLabel}>{year}</Text>
        {space != null ? <Text style={ui.sub}>{`${has} ${money(space)} of space`}</Text> : null}
      </View>
      <Pressable onPress={() => set(amount - 1)} style={styles.stepBtn} hitSlop={6}><Text style={styles.stepText}>−</Text></Pressable>
      <View style={styles.capAmount}>
        <Text style={[styles.capDollar, !amount && styles.capZero]}>$</Text>
        <TextInput value={text} onChangeText={type} keyboardType="decimal-pad" placeholder="0" placeholderTextColor="#5d6b62"
          style={[styles.capInput, !amount && styles.capZero]} />
      </View>
      <Pressable onPress={() => set(amount + 1)} style={styles.stepBtn} hitSlop={6}><Text style={styles.stepText}>+</Text></Pressable>
    </View>
  );
}

// After the deadline the Trade button opens only this.
function Closed({ window, from }: { window: TradeWindow; from?: string }) {
  return (
    <Screen>
      <Back label="Back" />
      <View style={styles.closed}>
        <View style={styles.lock}><Text style={styles.lockText}>🔒</Text></View>
        <Text style={styles.closedTitle}>Trades are closed</Text>
        <Text style={styles.closedText}>{window.message ?? `The trade deadline was Week ${window.deadline_week}. Trading reopens the Monday after the Super Bowl.`}</Text>
        <View style={styles.dates}>
          <View><Text style={styles.dateLabel}>DEADLINE</Text><Text style={styles.dateValue}>{`Week ${window.deadline_week}`}</Text></View>
          <View style={styles.dateLine} />
          <View><Text style={styles.dateLabel}>REOPENS</Text><Text style={[styles.dateValue, styles.green]}>{window.reopens_label ?? `After Week ${window.reopens_after_week}`}</Text></View>
        </View>
        <Pressable onPress={() => router.back()} style={styles.backBtn}><Text style={styles.backText}>{from ? `Back to ${from}` : 'Go back'}</Text></Pressable>
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  capBox: { flex: 1, paddingTop: 4 },
  hidden: { display: 'none' },
  capHint: { marginBottom: 10 },
  capYear: { flexDirection: 'row', alignItems: 'center', gap: 8, backgroundColor: colors.card, borderWidth: 1, borderColor: '#2F4136', borderRadius: 14, paddingVertical: 10, paddingHorizontal: 12, marginBottom: 8 },
  capYearOn: { borderColor: colors.gold },
  capYearLabel: { color: colors.text, fontSize: 17, fontWeight: '900' },
  stepBtn: { width: 32, height: 32, borderRadius: 16, borderWidth: 1, borderColor: '#3A5446', alignItems: 'center', justifyContent: 'center' },
  stepText: { color: colors.gold, fontSize: 18, fontWeight: '900' },
  capAmount: { flexDirection: 'row', alignItems: 'center', minWidth: 58, justifyContent: 'center' },
  capDollar: { color: colors.text, fontSize: 20, fontWeight: '900' },
  capInput: { color: colors.text, fontSize: 20, fontWeight: '900', paddingVertical: 4, minWidth: 26, textAlign: 'center' },
  capZero: { color: '#5d6b62' },
  capTotal: { flexDirection: 'row', justifyContent: 'space-between', borderTopWidth: 1, borderTopColor: colors.line, paddingTop: 12, marginTop: 6 },
  capTotalValue: { color: colors.gold, fontSize: 15, fontWeight: '900' },
  capNote: { textAlign: 'center', marginTop: 10, fontSize: 11 },
  heads: { flexDirection: 'row', alignItems: 'center', marginBottom: 8 },
  head: { flex: 1, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', gap: 7 },
  headText: { color: colors.text, fontSize: 14, fontWeight: '900', flexShrink: 1 },
  swapGap: { width: 22 },
  cols: { flexDirection: 'row', alignItems: 'stretch', gap: 4 },
  col: { flex: 1, minWidth: 0, backgroundColor: colors.card, borderWidth: 1, borderColor: colors.line, borderRadius: 16, padding: 8 },
  swap: { justifyContent: 'center', width: 18, alignItems: 'center' },
  swapText: { color: colors.gold, fontSize: 18, fontWeight: '900' },
  piece: { backgroundColor: '#0E201A', borderRadius: 14, paddingVertical: 10, paddingHorizontal: 6, marginBottom: 7, alignItems: 'center' },
  pieceName: { color: colors.text, fontSize: 13, fontWeight: '800', marginTop: 8 },
  pieceSub: { color: colors.muted, fontSize: 10, fontWeight: '600' },
  remove: { position: 'absolute', top: 4, right: 8, color: colors.muted, fontSize: 15, fontWeight: '800' },
  pickBig: { width: 56, height: 56, borderRadius: 28, borderWidth: 1.5, borderColor: colors.gold, alignItems: 'center', justifyContent: 'center' },
  pickBigText: { color: colors.gold, fontSize: 14, fontWeight: '900' },
  add: { borderWidth: 1.5, borderStyle: 'dashed', borderColor: '#3A5446', borderRadius: 12, paddingVertical: 8, alignItems: 'center', marginTop: 4 },
  addText: { color: colors.gold, fontSize: 12, fontWeight: '800' },
  gm: { borderRadius: 16, borderWidth: 1, borderColor: colors.gold, padding: 12, marginTop: 10 },
  gmTop: { flexDirection: 'row', justifyContent: 'space-between' },
  gmTitle: { color: colors.gold, fontSize: 11, fontWeight: '900', letterSpacing: 1.3 },
  gmLean: { color: colors.text, fontSize: 12, fontWeight: '800' },
  forRow: { flexDirection: 'row', marginTop: 6 },
  forDot: { color: colors.gold, fontSize: 14, fontWeight: '900', width: 14 },
  forText: { flex: 1, color: colors.text, fontSize: 14, lineHeight: 19 },
  takeText: { color: colors.text, fontSize: 15, lineHeight: 21, marginTop: 8 },
  takeWait: { color: colors.muted, fontSize: 14, fontStyle: 'italic', marginTop: 8 },
  gmAsk: { color: colors.gold, fontSize: 13, fontWeight: '800', marginTop: 8 },
  capLine: { textAlign: 'center', marginTop: 6 },
  capBad: { color: '#E07C7C' },
  send: { backgroundColor: colors.gold, borderRadius: 14, paddingVertical: 13, alignItems: 'center', marginTop: 10, marginBottom: 20 },
  sendOff: { opacity: 0.4 },
  sendText: { color: colors.bg, fontSize: 15, fontWeight: '900' },
  shade: { flex: 1, backgroundColor: 'rgba(0,0,0,0.55)' },
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, height: '78%', backgroundColor: colors.bg, borderTopLeftRadius: 22, borderTopRightRadius: 22, borderWidth: 1, borderColor: colors.line, paddingHorizontal: 16 },
  grab: { alignSelf: 'center', width: 40, height: 5, borderRadius: 3, backgroundColor: colors.line, marginTop: 8, marginBottom: 10 },
  sheetTop: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 },
  sheetTitle: { color: colors.text, fontSize: 18, fontWeight: '900' },
  done: { color: colors.gold, fontSize: 15, fontWeight: '800' },
  tabs: { flexDirection: 'row', backgroundColor: colors.card, borderRadius: 12, padding: 3, marginBottom: 10 },
  tab: { flex: 1, alignItems: 'center', paddingVertical: 7, borderRadius: 10 },
  tabOn: { backgroundColor: colors.gold },
  tabText: { color: colors.muted, fontSize: 13, fontWeight: '800' },
  tabTextOn: { color: colors.bg },
  search: { borderWidth: 1, borderColor: colors.line, borderRadius: 12, color: colors.text, paddingHorizontal: 12, paddingVertical: 9, marginBottom: 8 },
  chips: { flexDirection: 'row', gap: 6, marginBottom: 6 },
  chip: { borderWidth: 1, borderColor: colors.line, borderRadius: 14, paddingHorizontal: 11, paddingVertical: 5 },
  chipOn: { backgroundColor: colors.gold, borderColor: colors.gold },
  chipText: { color: colors.muted, fontSize: 12, fontWeight: '800' },
  chipTextOn: { color: colors.bg },
  list: { flex: 1 },
  row: { flexDirection: 'row', alignItems: 'center', gap: 10, paddingVertical: 7, borderTopWidth: 1, borderTopColor: '#1A3127' },
  check: { width: 26, height: 26, borderRadius: 13, borderWidth: 1.5, borderColor: colors.gold, alignItems: 'center', justifyContent: 'center' },
  checkOn: { backgroundColor: colors.gold },
  checkText: { color: colors.gold, fontSize: 14, fontWeight: '900' },
  pick: { width: 40, height: 40, borderRadius: 20, borderWidth: 1.5, borderColor: colors.gold, alignItems: 'center', justifyContent: 'center' },
  pickText: { color: colors.gold, fontSize: 11, fontWeight: '900' },
  year: { color: colors.muted, fontSize: 11, fontWeight: '900', letterSpacing: 1.2, marginTop: 10, marginBottom: 4 },
  empty: { textAlign: 'center', marginTop: 20 },
  closed: { alignItems: 'center', paddingHorizontal: 20, paddingTop: 110 },
  lock: { width: 96, height: 96, borderRadius: 48, borderWidth: 2, borderColor: '#E07C7C', backgroundColor: 'rgba(224,124,124,0.12)', alignItems: 'center', justifyContent: 'center', marginBottom: 22 },
  lockText: { fontSize: 38 },
  closedTitle: { color: colors.text, fontSize: 28, fontWeight: '900', marginBottom: 10 },
  closedText: { color: colors.muted, fontSize: 15, lineHeight: 22, textAlign: 'center', maxWidth: 300 },
  dates: { flexDirection: 'row', gap: 22, marginTop: 24, backgroundColor: colors.card, borderWidth: 1, borderColor: colors.line, borderRadius: 14, paddingVertical: 12, paddingHorizontal: 18 },
  dateLine: { width: 1, backgroundColor: colors.line },
  dateLabel: { color: colors.muted, fontSize: 10, fontWeight: '900', letterSpacing: 1.2 },
  dateValue: { color: colors.text, fontSize: 16, fontWeight: '900', marginTop: 3 },
  green: { color: colors.live },
  backBtn: { marginTop: 28, borderWidth: 1, borderColor: colors.gold, borderRadius: 14, paddingVertical: 12, paddingHorizontal: 36 },
  backText: { color: colors.gold, fontSize: 15, fontWeight: '900' },
});
