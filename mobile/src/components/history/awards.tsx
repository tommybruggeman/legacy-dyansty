// History > Awards: the twelve end-of-season awards for every finished season (api/season_awards.py). A season shows
// once its champion is known and its reveal time has passed; the push alert that day opens this tab.
import { useState } from 'react';
import { Modal, StyleSheet, Text, View } from 'react-native';

import { Pressable } from '../Pressable';
import type { LeagueHistory, SeasonAward, SeasonAwards } from '../../lib/api';
import { colors } from '../../lib/theme';

const tone = (g: string) => (g.startsWith('A') ? colors.live : g.startsWith('D') || g === 'F' ? '#E39A9A' : colors.text);

function ContractsSheet({ a, open, start, onClose }: { a: SeasonAwards; open: boolean; start: 'best' | 'worst'; onClose: () => void }) {
  const [tab, setTab] = useState<'best' | 'worst'>(start);
  const rows = a.contracts[tab];
  return (
    <Modal visible={open} transparent animationType="slide" onRequestClose={onClose} onShow={() => setTab(start)}>
      <Pressable style={s.scrim} onPress={onClose} />
      <View style={s.sheet}>
        <View style={s.grab} />
        <Text style={s.sheetTitle}>{a.season} contracts</Text>
        <Text style={s.sheetSub}>New contracts this season · Worst counts $10+ and no rookies</Text>
        <View style={s.seg}>
          {(['best', 'worst'] as const).map((k) => (
            <Pressable key={k} onPress={() => setTab(k)} style={[s.segBtn, tab === k && s.segOn]}>
              <Text style={[s.segText, tab === k && s.segTextOn]}>{k === 'best' ? 'Best 5' : 'Worst 5'}</Text>
            </Pressable>
          ))}
        </View>
        {rows.length === 0 ? <Text style={s.raceNote}>None this season.</Text> : null}
        {rows.map((c, i) => (
          <View key={`${c.name}-${i}`} style={[s.cRow, i > 0 && s.gLine]}>
            <Text style={s.cRank}>{i + 1}</Text>
            <View style={s.flex}>
              <Text style={s.gOwner}>{c.name}</Text>
              <Text style={s.gPts}>{c.who} · {c.pts}</Text>
            </View>
            <View style={s.cRight}>
              <Text style={s.cSal}>{c.salary}</Text>
              <Text style={[s.cVal, { color: tab === 'best' ? colors.live : '#E39A9A' }]}>{c.value}</Text>
            </View>
          </View>
        ))}
      </View>
    </Modal>
  );
}

function GradesSheet({ a, open, onClose }: { a: SeasonAwards; open: boolean; onClose: () => void }) {
  return (
    <Modal visible={open} transparent animationType="slide" onRequestClose={onClose}>
      <Pressable style={s.scrim} onPress={onClose} />
      <View style={s.sheet}>
        <View style={s.grab} />
        <Text style={s.sheetTitle}>Manager of the Year</Text>
        <Text style={s.sheetSub}>{a.season} grades for every manager</Text>
        <View style={s.gRow}>
          <Text style={[s.gName, s.gHead]}> </Text>
          {a.columns.map((c) => <Text key={c} style={[s.gCell, s.gHead]}>{c}</Text>)}
          <Text style={[s.gAll, s.gHead]}>ALL</Text>
        </View>
        {a.managers.map((m, i) => (
          <View key={m.name} style={[s.gRow, s.gLine, i === 0 && s.gMe]}>
            <View style={s.gName}>
              <Text style={s.gOwner}>{i + 1}. {m.name}</Text>
              <Text style={s.gPts}>{m.pts} pts</Text>
            </View>
            {m.parts.map((x, j) => <Text key={j} style={[s.gCell, { color: tone(x) }]}>{x}</Text>)}
            <Text style={s.gAllGrade}>{m.grade}</Text>
          </View>
        ))}
        <Text style={s.raceNote}>Auction, lineups, finish, trades, waivers and rookies. Fixed scale, not a curve.</Text>
      </View>
    </Modal>
  );
}

export function AwardsView({ h }: { h: LeagueHistory }) {
  const list = h.awards ?? [];
  const [year, setYear] = useState<number | null>(null);
  const [sheet, setSheet] = useState(false);
  const [csheet, setCsheet] = useState<'best' | 'worst' | null>(null);
  const a = list.find((x) => x.season === year) ?? list[0];
  if (!a) return <Text style={s.empty}>Awards come out the Tuesday after each season's final.</Text>;
  const moy = a.moy;
  return (
    <>
      <View style={s.years}>
        {list.map((x) => (
          <Pressable key={x.season} onPress={() => setYear(x.season)} style={[s.year, x.season === a.season && s.yearOn]}>
            <Text style={[s.yearText, x.season === a.season && s.yearTextOn]}>{x.season}</Text>
          </Pressable>
        ))}
      </View>
      {moy ? (
        <Pressable onPress={() => setSheet(true)} style={s.banner}>
          <Text style={s.bannerYear}>{a.season} MANAGER OF THE YEAR</Text>
          <Text style={s.trophy}>👔</Text>
          <Text style={s.champ}>{moy.name}</Text>
          <Text style={s.champTeam}>{moy.team}</Text>
          <Text style={s.bigGrade}>{moy.grade}</Text>
          <View style={s.parts}>
            {moy.parts.map(([k, g]) => (
              <View key={k} style={s.part}>
                <Text style={s.partLabel}>{k}</Text>
                <Text style={s.partValue}>{g}</Text>
              </View>
            ))}
          </View>
          <Text style={s.moyScore}>{moy.score}</Text>
          <Text style={s.more}>Every manager's grades ›</Text>
        </Pressable>
      ) : null}
      <GradesSheet a={a} open={sheet} onClose={() => setSheet(false)} />
      <ContractsSheet a={a} open={!!csheet} start={csheet ?? 'best'} onClose={() => setCsheet(null)} />
      {a.groups.map((g) => (
        <View key={g.title}>
          <Text style={s.group}>{g.title}</Text>
          {g.awards.map((x) => <AwardCard key={x.key} a={x} onOpen={x.sheet ? () => setCsheet(x.key === 'worst' ? 'worst' : 'best') : undefined} />)}
        </View>
      ))}
    </>
  );
}

function AwardCard({ a, onOpen }: { a: SeasonAward; onOpen?: () => void }) {
  return (
    <Pressable onPress={onOpen} disabled={!onOpen} style={s.card}>
      <View style={s.top}>
        <Text style={s.icon}>{a.icon}</Text>
        <View style={s.flex}>
          <Text style={s.label}>{a.label}</Text>
          <View style={s.nameRow}>
            <Text style={s.name} numberOfLines={1}>{a.win.name}</Text>
            {a.win.tag ? <Text style={s.tag}>{a.win.tag}</Text> : null}
          </View>
          {a.win.team ? <Text style={s.team}>{a.win.team}</Text> : null}
          {a.win.detail ? <Text style={s.detail}>{a.win.detail}</Text> : null}
        </View>
        <Text style={s.value}>{a.win.value}</Text>
      </View>
      {a.pieces ? (
        <View style={s.sides}>
          {a.pieces.map((p, i) => (
            <View key={p.owner} style={[s.side, i > 0 && s.sideLine]}>
              <View style={s.sideHead}>
                <Text style={s.sideOwner}>{p.owner}</Text>
              </View>
              {p.gets.map((g, j) => <Text key={`${g}-${j}`} style={s.sideItem}>+ {g}</Text>)}
            </View>
          ))}
        </View>
      ) : null}
      {a.runner ? (
        <View style={s.runner}>
          <Text style={s.runnerLabel}>RUNNER-UP</Text>
          <Text style={s.runnerName} numberOfLines={1}>{a.runner.name}</Text>
          <Text style={s.runnerDetail}>{a.runner.detail}</Text>
          <Text style={s.runnerValue}>{a.runner.value}</Text>
        </View>
      ) : null}
      {onOpen ? <Text style={s.more}>Top 5 ›</Text> : null}
    </Pressable>
  );
}

const s = StyleSheet.create({
  flex: { flex: 1 },
  years: { flexDirection: 'row', gap: 8, marginBottom: 10 },
  year: { paddingHorizontal: 14, paddingVertical: 7, borderRadius: 16, backgroundColor: colors.card, borderWidth: 1, borderColor: colors.line },
  yearOn: { borderColor: colors.gold, backgroundColor: '#2A2A18' },
  yearText: { color: colors.muted, fontSize: 13, fontWeight: '700' },
  yearTextOn: { color: colors.gold },
  empty: { color: colors.muted, fontSize: 14, textAlign: 'center', marginTop: 30 },
  banner: { alignItems: 'center', borderWidth: 1, borderColor: colors.gold, borderRadius: 22, padding: 18, backgroundColor: '#1A2416', marginBottom: 14 },
  bannerYear: { color: colors.gold, fontSize: 12, fontWeight: '800', letterSpacing: 1.5 },
  trophy: { fontSize: 38, marginTop: 6 },
  champ: { color: colors.text, fontSize: 24, fontWeight: '800', marginTop: 4 },
  champTeam: { color: colors.muted, fontSize: 13, marginTop: 1 },
  parts: { flexDirection: 'row', flexWrap: 'wrap', gap: 6, marginTop: 12, justifyContent: 'center' },
  part: { width: '31%', backgroundColor: colors.row, borderRadius: 12, paddingVertical: 7, alignItems: 'center' },
  partLabel: { color: colors.muted, fontSize: 9, fontWeight: '700', letterSpacing: 1 },
  partValue: { color: colors.text, fontSize: 15, fontWeight: '800', marginTop: 2 },
  more: { color: colors.gold, fontSize: 13, fontWeight: '700', marginTop: 10 },
  seg: { flexDirection: 'row', backgroundColor: colors.row, borderRadius: 12, padding: 3, marginBottom: 8 },
  segBtn: { flex: 1, paddingVertical: 8, borderRadius: 10, alignItems: 'center' },
  segOn: { backgroundColor: colors.gold },
  segText: { color: colors.muted, fontWeight: '800', fontSize: 13 },
  segTextOn: { color: colors.bg },
  cRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 10, gap: 10 },
  cRank: { width: 18, color: colors.muted, fontWeight: '800', fontSize: 14 },
  cRight: { alignItems: 'flex-end' },
  cSal: { color: colors.gold, fontSize: 17, fontWeight: '800' },
  cVal: { fontSize: 11, fontWeight: '700' },
  scrim: { flex: 1, backgroundColor: 'rgba(0,0,0,0.55)' },
  sheet: { backgroundColor: colors.card, borderTopLeftRadius: 22, borderTopRightRadius: 22, padding: 16, paddingBottom: 34, borderTopWidth: 1, borderColor: colors.line },
  grab: { alignSelf: 'center', width: 40, height: 5, borderRadius: 3, backgroundColor: colors.line, marginBottom: 10 },
  sheetTitle: { color: colors.text, fontSize: 18, fontWeight: '800' },
  sheetSub: { color: colors.muted, fontSize: 12, marginBottom: 10 },
  gRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 7 },
  gLine: { borderTopWidth: 1, borderTopColor: colors.row },
  gMe: { backgroundColor: '#1C2A1C', borderRadius: 8 },
  gHead: { color: colors.muted, fontSize: 9, fontWeight: '800', letterSpacing: 0.5 },
  gName: { flex: 1, paddingLeft: 4 },
  gOwner: { color: colors.text, fontSize: 14, fontWeight: '700' },
  gPts: { color: colors.muted, fontSize: 10 },
  gCell: { width: 36, textAlign: 'center', fontSize: 13, fontWeight: '700' },
  gAll: { width: 40, textAlign: 'center' },
  gAllGrade: { width: 40, textAlign: 'center', color: colors.bg, backgroundColor: colors.gold, fontWeight: '900', fontSize: 14, borderRadius: 7, overflow: 'hidden', paddingVertical: 2 },
  race: { alignSelf: 'stretch', marginTop: 14, paddingTop: 10, borderTopWidth: 1, borderTopColor: colors.line },
  raceHead: { color: colors.gold, fontSize: 11, fontWeight: '800', letterSpacing: 1.2, marginBottom: 4 },
  raceRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 6, borderTopWidth: 1, borderTopColor: colors.card },
  raceFirst: { borderTopWidth: 0 },
  raceRank: { width: 22, color: colors.muted, fontSize: 13, fontWeight: '700' },
  raceName: { flex: 1, color: colors.text, fontSize: 14, fontWeight: '700' },
  raceGrade: { width: 34, color: colors.gold, fontSize: 14, fontWeight: '900', textAlign: 'center' },
  racePts: { width: 52, color: colors.text, fontSize: 13, textAlign: 'right' },
  raceNote: { color: colors.muted, fontSize: 11, marginTop: 6, textAlign: 'center' },
  bigGrade: { color: colors.bg, backgroundColor: colors.gold, fontSize: 22, fontWeight: '900', paddingHorizontal: 14, paddingVertical: 3, borderRadius: 10, overflow: 'hidden', marginTop: 8 },
  partPts: { color: colors.muted, fontSize: 10, marginTop: 1 },
  moyScore: { color: colors.gold, fontSize: 14, fontWeight: '800', marginTop: 10 },
  bannerSub: { color: colors.muted, fontSize: 12, marginTop: 10, textAlign: 'center' },
  group: { color: colors.muted, fontSize: 12, fontWeight: '800', letterSpacing: 1.4, marginTop: 6, marginBottom: 8 },
  card: { backgroundColor: colors.row, borderWidth: 1, borderColor: colors.line, borderRadius: 16, padding: 14, marginBottom: 10 },
  top: { flexDirection: 'row', alignItems: 'center', gap: 10 },
  icon: { fontSize: 24, width: 30, textAlign: 'center' },
  label: { color: colors.gold, fontSize: 11, fontWeight: '800', letterSpacing: 1.1 },
  nameRow: { flexDirection: 'row', alignItems: 'center', gap: 6, marginTop: 3 },
  name: { color: colors.text, fontSize: 16, fontWeight: '800', flexShrink: 1 },
  tag: { color: colors.gold, fontSize: 9, fontWeight: '800', letterSpacing: 0.8, borderWidth: 1, borderColor: colors.gold, borderRadius: 6, paddingHorizontal: 5, paddingVertical: 1 },
  team: { color: colors.muted, fontSize: 12, marginTop: 1 },
  detail: { color: colors.muted, fontSize: 12, marginTop: 2 },
  value: { color: colors.gold, fontSize: 22, fontWeight: '800' },
  runner: { flexDirection: 'row', alignItems: 'center', gap: 8, marginTop: 10, paddingTop: 10, borderTopWidth: 1, borderTopColor: colors.card },
  runnerLabel: { color: colors.muted, fontSize: 9, fontWeight: '800', letterSpacing: 1, width: 70 },
  runnerName: { color: colors.text, fontSize: 13, fontWeight: '700', flexShrink: 1 },
  runnerDetail: { color: colors.muted, fontSize: 11, flex: 1 },
  runnerValue: { color: colors.text, fontSize: 13, fontWeight: '800' },
  sides: { flexDirection: 'row', marginTop: 10, paddingTop: 10, borderTopWidth: 1, borderTopColor: colors.card },
  side: { flex: 1, paddingHorizontal: 6 },
  sideLine: { borderLeftWidth: 1, borderLeftColor: colors.line },
  sideHead: { flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 4 },
  sideOwner: { color: colors.gold, fontSize: 13, fontWeight: '800' },
  grade: { color: colors.bg, fontSize: 12, fontWeight: '900', paddingHorizontal: 7, paddingVertical: 2, borderRadius: 8, overflow: 'hidden' },
  sideItem: { color: colors.text, fontSize: 12, marginTop: 2 },
});
