import { useState } from 'react';
import { Animated, Modal, ScrollView, StyleSheet, Text, View } from 'react-native';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useSwipeClose } from '../SwipeSheet';

import { Pressable } from '../Pressable';
import { Card, Note, Pos, Segmented, Tile, Tiles, firstName, ordinal } from '../ui';
import type { HistoryOwner, HistoryPair, HistoryTableRow, HistoryTrade, LeagueHistory } from '../../lib/api';
import { colors } from '../../lib/theme';

const fmt = (n: number, d = 1) => n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const team = (h: LeagueHistory, name: string) => h.owners[name]?.team_name ?? '';
const PLACE = ['', 'Champion', 'Runner-up', '3rd', '4th'];

// Green-to-red heat like the old sheet: best in the column is green, worst is red.
function heat(value: number, all: number[], lowIsGood = false) {
  const lo = Math.min(...all);
  const hi = Math.max(...all);
  if (hi === lo) return 'transparent';
  let t = (value - lo) / (hi - lo);
  if (lowIsGood) t = 1 - t;
  return t >= 0.5 ? `rgba(76,195,138,${(t - 0.5) * 0.7})` : `rgba(169,74,74,${(0.5 - t) * 0.9})`;
}

function YearChips({ years, value, onChange }: { years: number[]; value: number; onChange: (y: number) => void }) {
  return (
    <View style={styles.years}>
      {years.map((y) => (
        <Pressable key={y} onPress={() => onChange(y)} style={[styles.year, y === value && styles.yearOn]}>
          <Text style={[styles.yearText, y === value && styles.yearTextOn]}>{y}</Text>
        </Pressable>
      ))}
    </View>
  );
}

// ---------- Champions: one banner per season, newest first, then the title count.
export function ChampionsView({ h }: { h: LeagueHistory }) {
  const [open, setOpen] = useState<number | null>(null);
  const titles = h.alltime.filter((o) => o.titles > 0);
  return (
    <>
      {h.champions.map((c) =>
        c.in_progress ? (
          <View key={c.season} style={[styles.banner, styles.bannerOpen]}>
            <Text style={styles.bannerYear}>{c.season}</Text>
            <Text style={styles.trophyMuted}>🏆</Text>
            <Text style={styles.tbd}>Title up for grabs</Text>
            <Text style={styles.bannerSub}>{c.note}</Text>
          </View>
        ) : (
          <Pressable key={c.season} onPress={() => setOpen(open === c.season ? null : c.season)} style={styles.banner}>
            <Text style={styles.bannerYear}>{c.season} CHAMPION</Text>
            <Text style={styles.trophy}>🏆</Text>
            <Text style={styles.champ}>{c.champion}</Text>
            <Text style={styles.champTeam}>{team(h, c.champion!)}</Text>
            <View style={styles.bannerStats}>
              <Stat label="SEED" value={`${c.seed}`} />
              <Stat label="RECORD" value={c.record ?? ''} />
              <Stat label="FINAL" value={c.score != null ? `${fmt(c.score)}-${fmt(c.opp_score ?? 0)}` : '-'} />
            </View>
            <Text style={styles.bannerSub}>Beat {c.runner_up} in the final{c.third ? ` · ${firstName(c.third)} took 3rd` : ''}</Text>
            {open === c.season ? (
              <View style={styles.roster}>
                <Text style={styles.rosterHead}>TITLE ROSTER</Text>
                <View style={styles.rosterWrap}>
                  {(c.roster ?? []).map((p) => (
                    <View key={p.name} style={styles.rosterChip}>
                      <Text style={styles.rosterPos}>{p.position}</Text>
                      <Text style={styles.rosterName}>{p.name}</Text>
                    </View>
                  ))}
                </View>
              </View>
            ) : (
              <Text style={styles.more}>Title roster ›</Text>
            )}
          </Pressable>
        ),
      )}
      <Rings h={h} />
      <Card title="Titles">
        {titles.map((o, i) => (
          <View key={o.name} style={[styles.line, i === 0 && styles.lineFirst]}>
            <Text style={[styles.lineName, styles.flex]}>{o.name}</Text>
            <Text style={styles.cups}>{'🏆'.repeat(o.titles)}</Text>
            <Text style={styles.lineSub}>{o.finals - o.titles ? `${o.finals - o.titles} runner-up` : ''}</Text>
          </View>
        ))}
      </Card>
    </>
  );
}

// Every player on a title roster gets a ring per title (2 titles = 2 rings), with who they won with.
function Rings({ h }: { h: LeagueHistory }) {
  const [all, setAll] = useState(false);
  const rings = h.rings ?? [];
  if (!rings.length) return null;
  const shown = all ? rings : rings.slice(0, 8);
  return (
    <Card title="Rings" right={<Text style={styles.lineSub}>{rings.length} players</Text>}>
      {shown.map((r, i) => (
        <View key={r.name + i} style={[styles.line, i === 0 && styles.lineFirst]}>
          <Pos label={r.position} />
          <View style={styles.flex}>
            <Text style={styles.lineName} numberOfLines={1}>{r.name}</Text>
            <Text style={styles.lineSub} numberOfLines={1}>{r.wins.map((w) => `${w.season} ${firstName(w.owner)}`).join(' · ')}</Text>
          </View>
          <Text style={styles.ringCount}>{'💍'.repeat(Math.min(r.count, 4))}{r.count > 4 ? ` ×${r.count}` : ''}</Text>
        </View>
      ))}
      {rings.length > 8 ? (
        <Pressable onPress={() => setAll(!all)}>
          <Text style={styles.showAll}>{all ? 'Show fewer' : `Show all ${rings.length}`}</Text>
        </Pressable>
      ) : null}
    </Card>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <View style={styles.stat}>
      <Text style={styles.statLabel}>{label}</Text>
      <Text style={styles.statValue}>{value}</Text>
    </View>
  );
}

// ---------- All-time: one row per owner across every season; tap for their career line.
export function AllTimeView({ h }: { h: LeagueHistory }) {
  const [open, setOpen] = useState<string | null>(null);
  const rows = h.alltime;
  const sps = rows.map((r) => r.sp);
  const avg = rows.map((r) => r.avg_finish);
  return (
    <>
      <View style={styles.table}>
        <View style={[styles.tr, styles.th]}>
          <Text style={[styles.rank, styles.thText]}>#</Text>
          <Text style={[styles.flex, styles.thText, styles.left]}>OWNER</Text>
          <Text style={[styles.c, styles.thText]}>🏆</Text>
          <Text style={[styles.c, styles.thText, styles.goldText]}>SP</Text>
          <Text style={[styles.cw, styles.thText]}>W-L</Text>
          <Text style={[styles.cw, styles.thText]}>AVG</Text>
        </View>
        {rows.map((r, i) => (
          <Pressable key={r.name} onPress={() => setOpen(open === r.name ? null : r.name)} style={[styles.trWrap, r.name === h.me && styles.me]}>
            <View style={styles.tr}>
              <Text style={styles.rank}>{i + 1}</Text>
              <View style={styles.flex}>
                <Text style={styles.name} numberOfLines={1}>{r.name}</Text>
                <Text style={styles.sub} numberOfLines={1}>{fmt(r.pf, 0)} PF · {r.t5} top-5</Text>
              </View>
              <Text style={[styles.c, styles.cell, styles.goldText]}>{r.titles || ''}</Text>
              <Text style={[styles.c, styles.cell, styles.bold, { backgroundColor: heat(r.sp, sps) }]}>{r.sp}</Text>
              <Text style={[styles.cw, styles.cell]}>{r.w}-{r.l}</Text>
              <Text style={[styles.cw, styles.cell, { backgroundColor: heat(r.avg_finish, avg, true) }]}>{fmt(r.avg_finish)}</Text>
            </View>
            {open === r.name ? <Career o={r} /> : null}
          </Pressable>
        ))}
      </View>
      <Note>SP = standing points (2 per win, 1 per top-5 week). AVG = average regular-season finish. Tap an owner for their career.</Note>
    </>
  );
}

function Career({ o }: { o: HistoryOwner }) {
  return (
    <View style={styles.career}>
      <View style={styles.finishes}>
        {o.finishes.map((f) => (
          <View key={f.season} style={[styles.finish, f.playoff === 1 && styles.finishGold]}>
            <Text style={styles.finishYear}>{f.season}</Text>
            <Text style={[styles.finishRank, f.playoff === 1 && styles.goldText]}>{f.playoff === 1 ? '🏆' : ordinal(f.rank)}</Text>
            <Text style={styles.finishSub}>{f.playoff ? PLACE[f.playoff] : f.rank <= 4 ? 'Playoffs' : 'Missed'}</Text>
          </View>
        ))}
      </View>
      <Text style={styles.careerLine}>Playoff record {o.playoff_w}-{o.playoff_l} · Best week {fmt(o.best_week.points)} ({o.best_week.season} wk {o.best_week.week})</Text>
      <Text style={styles.careerLine}>Points for {fmt(o.pf, 0)} · against {fmt(o.pa, 0)}</Text>
    </View>
  );
}

// ---------- Seasons: pick a year for its final table.
export function SeasonsView({ h }: { h: LeagueHistory }) {
  const [year, setYear] = useState(h.seasons[0]);
  const rows: HistoryTableRow[] = h.tables[String(year)] ?? [];
  const champ = h.champions.find((c) => c.season === year);
  const topPf = [...rows].sort((a, b) => b.pf - a.pf)[0];
  const pfs = rows.map((r) => r.pf);
  const pas = rows.map((r) => r.pa);
  return (
    <>
      <YearChips years={h.seasons} value={year} onChange={setYear} />
      <Tiles>
        <Tile label="CHAMPION" value={champ?.champion ? firstName(champ.champion) : 'TBD'} sub={champ?.champion ? `${champ.seed} seed` : 'Playoffs on'} />
        <Tile label="MOST POINTS" value={topPf ? firstName(topPf.name) : '-'} sub={topPf ? fmt(topPf.pf, 0) : ''} />
        <Tile label="1ST IN SP" value={rows[0] ? firstName(rows[0].name) : '-'} sub={rows[0] ? `${rows[0].sp} SP` : ''} />
      </Tiles>
      <View style={styles.table}>
        <View style={[styles.tr, styles.th]}>
          <Text style={[styles.rank, styles.thText]}>#</Text>
          <Text style={[styles.flex, styles.thText, styles.left]}>OWNER</Text>
          <Text style={[styles.c, styles.thText, styles.goldText]}>SP</Text>
          <Text style={[styles.cw, styles.thText]}>W-L</Text>
          <Text style={[styles.c, styles.thText]}>T5</Text>
          <Text style={[styles.cw, styles.thText]}>PF</Text>
          <Text style={[styles.cw, styles.thText]}>PA</Text>
        </View>
        {rows.map((r) => (
          <View key={r.name} style={[styles.trWrap, r.name === h.me && styles.me]}>
            <View style={styles.tr}>
              <Text style={styles.rank}>{r.rank}</Text>
              <View style={styles.flex}>
                <Text style={styles.name} numberOfLines={1}>{firstName(r.name)} {r.playoff === 1 ? '🏆' : ''}</Text>
                {r.playoff && r.playoff > 1 ? <Text style={styles.sub}>{PLACE[r.playoff]}</Text> : null}
              </View>
              <Text style={[styles.c, styles.cell, styles.bold, styles.goldText]}>{r.sp}</Text>
              <Text style={[styles.cw, styles.cell]}>{r.w}-{r.l}</Text>
              <Text style={[styles.c, styles.cell]}>{r.t5}</Text>
              <Text style={[styles.cw, styles.cellSm, { backgroundColor: heat(r.pf, pfs) }]}>{fmt(r.pf, 0)}</Text>
              <Text style={[styles.cw, styles.cellSm, { backgroundColor: heat(r.pa, pas, true) }]}>{fmt(r.pa, 0)}</Text>
            </View>
          </View>
        ))}
      </View>
      <Note>Regular season only. Playoff finish under each name.</Note>
    </>
  );
}

// ---------- Rivals: head to head. List = one owner against everyone; Grid = the whole league at once.
export function RivalsView({ h }: { h: LeagueHistory }) {
  const [mode, setMode] = useState<'List' | 'Grid'>('Grid');
  const names = h.alltime.map((o) => o.name).sort();
  const chips = [h.me, ...names.filter((n) => n !== h.me)];
  const [who, setWho] = useState(h.me);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      <Segmented options={['Grid', 'List'] as const} value={mode} onChange={setMode} />
      {mode === 'List' ? (
        <>
          <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.ownerStrip} contentContainerStyle={styles.ownerInner}>
            {chips.map((n) => (
              <Pressable key={n} onPress={() => setWho(n)} style={[styles.year, n === who && styles.yearOn]}>
                <Text style={[styles.yearText, n === who && styles.yearTextOn]}>{firstName(n)}</Text>
              </Pressable>
            ))}
          </ScrollView>
          <View style={styles.table}>
            {Object.entries(h.h2h[who] ?? {})
              .sort((a, b) => b[1].w - b[1].l - (a[1].w - a[1].l))
              .map(([opp, p], i) => (
                <Pressable key={opp} onPress={() => setOpen(open === opp ? null : opp)} style={[styles.trWrap, i === 0 && styles.noTop]}>
                  <View style={styles.tr}>
                    <View style={styles.flex}>
                      <Text style={styles.name}>vs {opp}</Text>
                      <Text style={styles.sub}>{p.games.length} games · avg {fmt(p.pf / p.games.length)} to {fmt(p.pa / p.games.length)}</Text>
                    </View>
                    <Text style={[styles.h2h, { color: p.w > p.l ? colors.live : p.w < p.l ? colors.danger : colors.text }]}>{p.w}-{p.l}</Text>
                  </View>
                  {open === opp ? <Games p={p} /> : null}
                </Pressable>
              ))}
          </View>
          <Note>Every game, regular season and playoffs. Tap a rival to see each one.</Note>
        </>
      ) : (
        <Grid h={h} names={names} />
      )}
    </>
  );
}

function Games({ p }: { p: HistoryPair }) {
  return (
    <View style={styles.games}>
      {[...p.games].reverse().map((g) => (
        <View key={`${g.season}-${g.week}`} style={styles.game}>
          <Text style={[styles.gameWl, { color: g.won ? colors.live : colors.danger }]}>{g.won ? 'W' : 'L'}</Text>
          <Text style={styles.gameWhen}>{g.season} wk {g.week}{g.playoff ? ' · playoffs' : ''}</Text>
          <Text style={styles.gameScore}>{fmt(g.pts)}-{fmt(g.opp)}</Text>
        </View>
      ))}
    </View>
  );
}

function Grid({ h, names }: { h: LeagueHistory; names: string[] }) {
  const ini = (n: string) => n.split(' ').map((x) => x[0]).join('');
  return (
    <>
      <View style={styles.grid}>
        <View style={styles.gridRow}>
          <View style={styles.gridHead} />
          {names.map((n) => (
            <Text key={n} style={[styles.gridCell, styles.gridTop]}>{ini(n)}</Text>
          ))}
        </View>
        {names.map((a) => (
          <View key={a} style={styles.gridRow}>
            <Text style={[styles.gridHead, a === h.me && styles.goldText]}>{firstName(a)}</Text>
            {names.map((b) => {
              const p = h.h2h[a]?.[b];
              const bg = a === b ? colors.card : !p ? 'transparent' : p.w > p.l ? 'rgba(76,195,138,0.35)' : p.w < p.l ? 'rgba(169,74,74,0.5)' : 'rgba(200,155,74,0.25)';
              return (
                <Text key={b} style={[styles.gridCell, { backgroundColor: bg }]}>{a === b ? '' : p ? `${p.w}-${p.l}` : '-'}</Text>
              );
            })}
          </View>
        ))}
      </View>
      <Note>Read across: each row's record against the owner on top.</Note>
    </>
  );
}

// ---------- Records: the league record book.
export function RecordsView({ h }: { h: LeagueHistory }) {
  return (
    <>
      {h.records.map((r, i) => (
        <View key={r.label}>
        {r.group && r.group !== h.records[i - 1]?.group ? <Text style={styles.recordGroup}>{r.group.toUpperCase()}</Text> : null}
        <View style={styles.record}>
          <View style={styles.flex}>
            <Text style={styles.recordLabel}>{r.label.toUpperCase()}</Text>
            <Text style={styles.recordName}>{r.name}</Text>
            <Text style={styles.recordDetail}>{r.detail}</Text>
          </View>
          <Text style={styles.recordValue}>{r.value}</Text>
        </View>
        </View>
      ))}
    </>
  );
}

// ---------- Moves: every trade and rookie draft, by year.
export function MovesView({ h }: { h: LeagueHistory }) {
  const [kind, setKind] = useState<'Trades' | 'Drafts'>('Trades');
  const years = kind === 'Trades' ? h.seasons : h.seasons.filter((y) => (h.drafts[String(y)] ?? []).length);
  const [year, setYear] = useState(h.seasons[0]);
  const y = years.includes(year) ? year : years[0];
  const trades = h.trades.filter((t) => t.season === y);
  const picks = h.drafts[String(y)] ?? [];
  return (
    <>
      <Segmented options={['Trades', 'Drafts'] as const} value={kind} onChange={setKind} />
      <YearChips years={years} value={y} onChange={setYear} />
      {kind === 'Trades' ? (
        trades.length ? (
          trades.map((t) => <TradeCard key={t.key ?? t.date + t.sides.map((s) => s.owner).join()} t={t} />)
        ) : (
          <Note>No trades in {y}.</Note>
        )
      ) : (
        <View style={styles.table}>
          {picks.map((p, i) => (
            <View key={p.pick} style={[styles.trWrap, i === 0 && styles.noTop]}>
              <View style={styles.tr}>
                <Text style={styles.pick}>{p.pick}</Text>
                <View style={styles.flex}>
                  <Text style={styles.name} numberOfLines={1}>{p.player}</Text>
                  <Text style={styles.sub}>{p.owner}</Text>
                </View>
                <Pos label={p.pos} />
              </View>
            </View>
          ))}
        </View>
      )}
    </>
  );
}

// One trade, short: owners, grade badges and the first two pieces each side got. Tap for the full breakdown.
function TradeCard({ t }: { t: HistoryTrade }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Pressable onPress={() => setOpen(true)} style={styles.trade}>
        <View style={styles.tradeTop}>
          <Text style={styles.tradeWhen}>{when(t)}</Text>
          <Text style={styles.tradeOpen}>›</Text>
        </View>
        <View style={styles.tradeSides}>
          {t.sides.map((s, i) => (
            <View key={s.owner} style={[styles.side, i > 0 && styles.sideLine]}>
              <View style={styles.sideHead}>
                <Text style={[styles.sideOwner, styles.flex]} numberOfLines={1}>{firstName(s.owner)}</Text>
                {s.grade ? <Text style={[styles.gradeBadge, { backgroundColor: gradeColor(s.grade.grade) }]}>{s.grade.grade}</Text> : null}
              </View>
              {s.gets.slice(0, 2).map((g) => (
                <Text key={g} style={styles.sideItem} numberOfLines={1}>{g}</Text>
              ))}
              {s.gets.length > 2 ? <Text style={styles.sideMore}>+{s.gets.length - 2} more</Text> : null}
            </View>
          ))}
        </View>
      </Pressable>
      <TradeSheet t={t} open={open} onClose={() => setOpen(false)} />
    </>
  );
}

const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
function when(t: HistoryTrade) {
  const [y, m, d] = t.date.split('-').map(Number);
  return `${MONTHS[(m || 1) - 1]} ${d}, ${y} · ${t.week ? `Week ${t.week}` : 'Offseason'}`;
}

// The full trade: each side's grade, wins added and every piece (points above a replacement starter, cap cost), then
// the fair-at-the-time split. Nothing here costs anything: it's all worked out on the server from our own data.
function TradeSheet({ t, open, onClose }: { t: HistoryTrade; open: boolean; onClose: () => void }) {
  const insets = useSafeAreaInsets();
  const swipe = useSwipeClose(open, onClose);
  const fair = t.sides.every((s) => s.grade?.fair_share != null) ? t.sides : null;
  return (
    <Modal visible={open} animationType="slide" transparent onRequestClose={onClose}>
      <Pressable style={styles.shade} onPress={onClose} />
      <Animated.View {...swipe.handlers} style={[styles.sheet, { paddingBottom: insets.bottom + 12 }, swipe.style]}>
        <View style={styles.grab} />
        <Text style={styles.sheetTitle}>Trade</Text>
        <Text style={styles.sheetSub}>{when(t)}</Text>
        <ScrollView {...swipe.scroll}>
          {t.sides.map((s) => (
            <View key={s.owner} style={styles.sheetSide}>
              <View style={styles.sheetSideHead}>
                <View style={styles.flex}>
                  <Text style={styles.sheetOwner}>{s.owner}</Text>
                  {s.grade ? (
                    <Text style={styles.sheetWins}>
                      {s.grade.wins >= 0 ? '+' : ''}{s.grade.wins.toFixed(1)} wins added{s.grade.settling ? ' · still settling' : ''}
                    </Text>
                  ) : null}
                </View>
                {s.grade ? <Text style={[styles.gradeBig, { backgroundColor: gradeColor(s.grade.grade) }]}>{s.grade.grade}</Text> : null}
              </View>
              {(s.grade?.pieces.length ? s.grade.pieces : s.gets.map((g) => ({ name: g, par: 0, cap: 0, weeks: 0, still: false }))).map((p) => (
                <View key={p.name} style={styles.pieceRow}>
                  <View style={styles.flex}>
                    <Text style={styles.pieceName}>{p.name}</Text>
                    <Text style={styles.pieceSub}>
                      {[p.weeks ? `${p.weeks} weeks on roster` : null, p.cap ? `cap −${Math.round(p.cap)}` : null, p.still ? 'still on the roster' : null].filter(Boolean).join(' · ') || ' '}
                    </Text>
                  </View>
                  {s.grade ? <Text style={[styles.piecePts, { color: p.par > 0 ? colors.live : p.par < 0 ? colors.danger : colors.muted }]}>{p.par > 0 ? '+' : ''}{Math.round(p.par)} pts</Text> : null}
                </View>
              ))}
            </View>
          ))}
          {fair ? (
            <View style={styles.fairBox}>
              <Text style={styles.fairHead}>FAIR AT THE TIME</Text>
              <View style={styles.fairBar}>
                {fair.map((s, i) => (
                  <View key={s.owner} style={{ flex: Math.max(0.04, s.grade!.fair_share ?? 0), backgroundColor: i === 0 ? colors.gold : colors.green }} />
                ))}
              </View>
              <View style={styles.fairNames}>
                {fair.map((s) => (
                  <Text key={s.owner} style={styles.fairName}>{firstName(s.owner)} {Math.round((s.grade!.fair_share ?? 0) * 100)}%</Text>
                ))}
              </View>
            </View>
          ) : null}
          <Text style={styles.howText}>
            Points are scored as a starter above a replacement starter. Picks count as the player drafted with them. Salary and cap sent are counted at the league's going rate. Grades update every week until every piece is gone.
          </Text>
        </ScrollView>
      </Animated.View>
    </Modal>
  );
}

function gradeColor(g: string) {
  if (g.startsWith('A')) return 'rgba(76,195,138,0.85)';
  if (g.startsWith('B')) return 'rgba(76,195,138,0.45)';
  if (g.startsWith('C')) return 'rgba(200,155,74,0.6)';
  return 'rgba(169,74,74,0.85)';
}

const styles = StyleSheet.create({
  flex: { flex: 1 },
  goldText: { color: colors.gold },
  left: { textAlign: 'left', paddingLeft: 4 },
  bold: { fontWeight: '800' },
  banner: { backgroundColor: '#1C2414', borderWidth: 1.5, borderColor: colors.gold, borderRadius: 18, padding: 16, marginBottom: 12, alignItems: 'center' },
  bannerOpen: { backgroundColor: colors.row, borderColor: colors.line, borderStyle: 'dashed' },
  bannerYear: { color: colors.gold, fontSize: 12, fontWeight: '800', letterSpacing: 1.5 },
  trophy: { fontSize: 40, marginTop: 6 },
  trophyMuted: { fontSize: 32, marginTop: 6, opacity: 0.35 },
  tbd: { color: colors.text, fontSize: 18, fontWeight: '800', marginTop: 4 },
  champ: { color: colors.text, fontSize: 24, fontWeight: '800', marginTop: 4 },
  champTeam: { color: colors.muted, fontSize: 13, marginTop: 1 },
  bannerStats: { flexDirection: 'row', gap: 8, marginTop: 12, alignSelf: 'stretch' },
  stat: { flex: 1, backgroundColor: colors.row, borderRadius: 12, paddingVertical: 8, alignItems: 'center' },
  statLabel: { color: colors.muted, fontSize: 10, fontWeight: '700', letterSpacing: 1 },
  statValue: { color: colors.text, fontSize: 15, fontWeight: '800', marginTop: 2 },
  bannerSub: { color: colors.muted, fontSize: 12, marginTop: 10, textAlign: 'center' },
  more: { color: colors.gold, fontSize: 13, fontWeight: '700', marginTop: 10 },
  roster: { alignSelf: 'stretch', marginTop: 12 },
  rosterHead: { color: colors.gold, fontSize: 11, fontWeight: '800', letterSpacing: 1.2, marginBottom: 8 },
  rosterWrap: { flexDirection: 'row', flexWrap: 'wrap', gap: 6 },
  rosterChip: { flexDirection: 'row', alignItems: 'center', gap: 5, backgroundColor: colors.row, borderRadius: 10, paddingHorizontal: 8, paddingVertical: 5 },
  rosterPos: { color: colors.gold, fontSize: 10, fontWeight: '800' },
  rosterName: { color: colors.text, fontSize: 12 },
  line: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 10, borderTopWidth: 1, borderTopColor: colors.card },
  lineFirst: { borderTopWidth: 0 },
  lineName: { color: colors.text, fontSize: 15, fontWeight: '700' },
  lineSub: { color: colors.muted, fontSize: 12 },
  cups: { fontSize: 16 },
  ringCount: { fontSize: 15 },
  showAll: { color: colors.gold, fontSize: 13, fontWeight: '700', textAlign: 'center', paddingTop: 10 },
  table: { borderWidth: 1, borderColor: colors.line, borderRadius: 18, overflow: 'hidden', backgroundColor: colors.row, marginBottom: 4 },
  th: { backgroundColor: colors.card, paddingVertical: 11 },
  thText: { color: colors.muted, fontSize: 11, fontWeight: '700', letterSpacing: 1, textAlign: 'center' },
  trWrap: { borderTopWidth: 1, borderTopColor: colors.card },
  noTop: { borderTopWidth: 0 },
  me: { backgroundColor: '#1C2A1C', borderLeftWidth: 4, borderLeftColor: colors.gold },
  tr: { flexDirection: 'row', alignItems: 'center', paddingHorizontal: 8, paddingVertical: 11, gap: 4 },
  rank: { width: 22, textAlign: 'center', color: colors.muted, fontSize: 14, fontWeight: '700' },
  name: { color: colors.text, fontSize: 15, fontWeight: '700' },
  sub: { color: colors.muted, fontSize: 11, marginTop: 1 },
  c: { width: 30, textAlign: 'center' },
  cw: { width: 46, textAlign: 'center' },
  cell: { color: colors.text, fontSize: 14, paddingVertical: 4, borderRadius: 6, overflow: 'hidden' },
  cellSm: { color: colors.text, fontSize: 13, paddingVertical: 4, borderRadius: 6, overflow: 'hidden' },
  career: { paddingHorizontal: 12, paddingBottom: 12 },
  finishes: { flexDirection: 'row', gap: 8, marginBottom: 8 },
  finish: { flex: 1, backgroundColor: colors.card, borderRadius: 12, paddingVertical: 8, alignItems: 'center', borderWidth: 1, borderColor: colors.line },
  finishGold: { borderColor: colors.gold },
  finishYear: { color: colors.muted, fontSize: 11, fontWeight: '700' },
  finishRank: { color: colors.text, fontSize: 17, fontWeight: '800', marginTop: 2 },
  finishSub: { color: colors.muted, fontSize: 10, marginTop: 1 },
  careerLine: { color: colors.muted, fontSize: 12, marginTop: 3 },
  years: { flexDirection: 'row', gap: 8, marginBottom: 12 },
  year: { paddingHorizontal: 14, paddingVertical: 7, borderRadius: 16, backgroundColor: colors.card, borderWidth: 1, borderColor: colors.line },
  yearOn: { borderColor: colors.gold, backgroundColor: '#2A2A18' },
  yearText: { color: colors.muted, fontSize: 13, fontWeight: '700' },
  yearTextOn: { color: colors.gold },
  ownerStrip: { marginHorizontal: -16, marginBottom: 12, flexGrow: 0 },
  ownerInner: { paddingHorizontal: 16, gap: 8 },
  h2h: { fontSize: 20, fontWeight: '800', width: 56, textAlign: 'right' },
  games: { paddingHorizontal: 12, paddingBottom: 10 },
  game: { flexDirection: 'row', alignItems: 'center', paddingVertical: 4, gap: 10 },
  gameWl: { width: 16, fontWeight: '800', fontSize: 13 },
  gameWhen: { flex: 1, color: colors.muted, fontSize: 12 },
  gameScore: { color: colors.text, fontSize: 13, fontWeight: '700' },
  grid: { borderWidth: 1, borderColor: colors.line, borderRadius: 14, overflow: 'hidden', backgroundColor: colors.row, padding: 4 },
  gridRow: { flexDirection: 'row', alignItems: 'center' },
  gridHead: { width: 52, color: colors.text, fontSize: 11, fontWeight: '700', paddingLeft: 4 },
  gridTop: { color: colors.muted, fontWeight: '800', fontSize: 10 },
  gridCell: { flex: 1, textAlign: 'center', color: colors.text, fontSize: 10, paddingVertical: 7, margin: 1, borderRadius: 4, overflow: 'hidden' },
  record: { flexDirection: 'row', alignItems: 'center', backgroundColor: colors.row, borderWidth: 1, borderColor: colors.line, borderRadius: 16, padding: 14, marginBottom: 10, gap: 10 },
  recordGroup: { color: colors.muted, fontSize: 12, fontWeight: '800', letterSpacing: 1.4, marginTop: 6, marginBottom: 8 },
  recordLabel: { color: colors.gold, fontSize: 11, fontWeight: '800', letterSpacing: 1.1 },
  recordName: { color: colors.text, fontSize: 16, fontWeight: '800', marginTop: 3 },
  recordDetail: { color: colors.muted, fontSize: 12, marginTop: 2 },
  recordValue: { color: colors.gold, fontSize: 24, fontWeight: '800' },
  trade: { backgroundColor: colors.row, borderWidth: 1, borderColor: colors.line, borderRadius: 16, padding: 12, marginBottom: 10 },
  tradeWhen: { color: colors.muted, fontSize: 11, fontWeight: '700', letterSpacing: 0.5, marginBottom: 8 },
  tradeSides: { flexDirection: 'row' },
  side: { flex: 1, paddingHorizontal: 6 },
  sideLine: { borderLeftWidth: 1, borderLeftColor: colors.line },
  sideOwner: { color: colors.gold, fontSize: 13, fontWeight: '800' },
  sideHead: { flexDirection: 'row', alignItems: 'center', gap: 6, marginBottom: 4 },
  gradeBadge: { color: colors.bg, fontSize: 12, fontWeight: '900', paddingHorizontal: 7, paddingVertical: 2, borderRadius: 8, overflow: 'hidden' },
  tradeTop: { flexDirection: 'row', alignItems: 'center', marginBottom: 8 },
  tradeOpen: { color: colors.gold, fontSize: 18, fontWeight: '700', marginLeft: 'auto' },
  sideMore: { color: colors.muted, fontSize: 11, marginTop: 3 },
  shade: { flex: 1, backgroundColor: 'rgba(0,0,0,0.55)' },
  sheet: { position: 'absolute', left: 0, right: 0, bottom: 0, maxHeight: '82%', backgroundColor: '#0C2419', paddingHorizontal: 16, paddingTop: 10,
    borderTopLeftRadius: 24, borderTopRightRadius: 24, borderWidth: 1, borderColor: colors.line },
  grab: { alignSelf: 'center', width: 40, height: 5, borderRadius: 3, backgroundColor: colors.line, marginBottom: 10 },
  sheetTitle: { color: colors.text, fontSize: 20, fontWeight: '800', textAlign: 'center' },
  sheetSub: { color: colors.muted, fontSize: 12, textAlign: 'center', marginTop: 2, marginBottom: 12 },
  sheetSide: { backgroundColor: colors.row, borderWidth: 1, borderColor: colors.line, borderRadius: 16, padding: 12, marginBottom: 10 },
  sheetSideHead: { flexDirection: 'row', alignItems: 'center', marginBottom: 6 },
  sheetOwner: { color: colors.text, fontSize: 16, fontWeight: '800' },
  sheetWins: { color: colors.muted, fontSize: 12, marginTop: 2 },
  gradeBig: { color: colors.bg, fontSize: 20, fontWeight: '900', minWidth: 46, textAlign: 'center', paddingVertical: 6, borderRadius: 12, overflow: 'hidden' },
  pieceRow: { flexDirection: 'row', alignItems: 'center', paddingVertical: 8, borderTopWidth: 1, borderTopColor: colors.card, gap: 10 },
  pieceName: { color: colors.text, fontSize: 14, fontWeight: '600' },
  pieceSub: { color: colors.muted, fontSize: 11, marginTop: 1 },
  piecePts: { fontSize: 16, fontWeight: '800', minWidth: 40, textAlign: 'right' },
  fairBox: { marginTop: 4, marginBottom: 10 },
  fairHead: { color: colors.gold, fontSize: 11, fontWeight: '800', letterSpacing: 1.1, marginBottom: 6 },
  fairBar: { flexDirection: 'row', height: 8, borderRadius: 4, overflow: 'hidden', gap: 2 },
  fairNames: { flexDirection: 'row', justifyContent: 'space-between', marginTop: 5 },
  fairName: { color: colors.muted, fontSize: 12, fontWeight: '700' },
  howText: { color: colors.muted, fontSize: 11, lineHeight: 16, marginTop: 4, marginBottom: 8 },
  sideItem: { color: colors.text, fontSize: 12, marginTop: 2 },
  pick: { width: 44, color: colors.gold, fontSize: 14, fontWeight: '800' },
});
