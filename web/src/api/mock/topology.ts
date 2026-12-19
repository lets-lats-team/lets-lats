import type { Point, Topology, TopologyFragment, TopologyHints } from '../contracts';
import { fragmentName } from '../../lib/topology';

/**
 * Mock 배관 잇기 데이터(GET /api/analyses/{id}/topology 초안 모양).
 * 실제 도면처럼 좌표를 크게(-518560, 1186201 근처) 두고 y가 위쪽이다. 옥상 실외기와 층별 배관이 끊겨 있다.
 * - ROOF-1~3: 옥상 실외기 하나씩과 짧은 배관(열린 끝 하나). 실내기는 없다
 * - PIPE-1~5: 층별 배관(실외기 없음, NO_OUTDOOR). 입상 자리에 열린 끝 하나
 * - PIPE-6: 중간이 끊김(DISCONNECTED). 끊긴 두 끝을 서로 잇고 실외기와도 이어야 완성
 * - PIPE-7: 아직 모르는 사유(LOOSE_END) → 화면은 "확인 필요"
 * - PIPE-8: 종류를 모르는 장비(UNKNOWN_UNIT_KIND). 장비 종류를 정하고 실외기와 이어야 완성
 * - PIPE-9: 장비 없는 배관 조각(실내기 0대, 열린 끝만 있음)
 * - DONE-1: 이미 완성된 계통(holdReason null)
 * 지정(topologyHints)을 받으면 서버처럼 처음부터 다시 맞춰 본다. 좌표가 끝 · 장비와 정확히 같아야 맞는다.
 */
const OX = -518560;
const OY = 1186201;
const W = 61400;
const H = 42000;
const P = (x: number, y: number): Point => [OX + x, OY + y];

function base(): TopologyFragment[] {
  const out: TopologyFragment[] = [];
  // 옥상 실외기 3대: 장비에서 아래로 짧은 배관, 끝은 열려 있다
  [0, 1, 2].forEach((i) => {
    const x = 47000 + i * 4200;
    const [ux, uy] = P(x, 40600);
    const [ex, ey] = P(x, 38600);
    out.push({
      systemKey: `ROOF-${i + 1}`, holdReason: 'DISCONNECTED', indoorUnitCount: 0,
      pipes: [{ points: [[ux, uy], [ex, ey]] }],
      terminals: [{ x: ux, y: uy, kind: 'OUTDOOR' }, { x: ex, y: ey, kind: 'OPEN' }],
      units: [{ x: ux, y: uy + 700, kind: 'OUTDOOR' }],
    });
  });
  // 층별 배관: 입상 자리(오른쪽)에서 왼쪽으로, 실내기로 가지
  const floors: [number, number][] = [[14, 3000], [12, 9500], [9, 16000], [6, 22500], [3, 29000]];
  floors.forEach(([n, y], f) => {
    const riser = P(43000, y);
    const end = P(3000, y);
    const pipes: { points: Point[] }[] = [{ points: [riser, end] }];
    const terminals: TopologyFragment['terminals'] = [{ x: riser[0], y: riser[1], kind: 'OPEN' }];
    const units: TopologyFragment['units'] = [];
    const step = 38000 / n;
    for (let k = 0; k < n; k++) {
      const [bx, by] = P(41000 - k * step, y);
      const tip: Point = [bx, by + 1800];
      pipes.push({ points: [[bx, by], tip] });
      terminals.push({ x: tip[0], y: tip[1], kind: 'INDOOR' });
      units.push({ x: tip[0], y: tip[1] + 500, kind: 'INDOOR' });
    }
    out.push({ systemKey: `PIPE-${f + 1}`, holdReason: 'NO_OUTDOOR', indoorUnitCount: n, pipes, terminals, units });
  });
  // 중간이 끊긴 배관: 입상 끝, 끊긴 두 끝
  {
    const y = 34500;
    const riser = P(43000, y);
    const gapR = P(24000, y);
    const gapL = P(21000, y);
    const end = P(6000, y);
    const pipes: { points: Point[] }[] = [{ points: [riser, gapR] }, { points: [gapL, end] }];
    const terminals: TopologyFragment['terminals'] = [
      { x: riser[0], y: riser[1], kind: 'OPEN' }, { x: gapR[0], y: gapR[1], kind: 'OPEN' }, { x: gapL[0], y: gapL[1], kind: 'OPEN' },
    ];
    const units: TopologyFragment['units'] = [];
    [36000, 30000, 15000, 9000].forEach((x) => {
      const [bx, by] = P(x, y);
      pipes.push({ points: [[bx, by], [bx, by + 1800]] });
      terminals.push({ x: bx, y: by + 1800, kind: 'INDOOR' });
      units.push({ x: bx, y: by + 2300, kind: 'INDOOR' });
    });
    out.push({ systemKey: 'PIPE-6', holdReason: 'DISCONNECTED', indoorUnitCount: 4, pipes, terminals, units });
  }
  // 아직 모르는 사유
  {
    const a = P(52000, 26000);
    const b = P(52000, 18000);
    out.push({
      systemKey: 'PIPE-7', holdReason: 'LOOSE_END', indoorUnitCount: 2,
      pipes: [{ points: [a, b] }, { points: [P(52000, 22000), P(55000, 22000)] }],
      terminals: [{ x: a[0], y: a[1], kind: 'OPEN' }, { x: b[0], y: b[1], kind: 'INDOOR' }, { x: OX + 55000, y: OY + 22000, kind: 'INDOOR' }],
      units: [{ x: b[0], y: b[1] - 500, kind: 'INDOOR' }, { x: OX + 55500, y: OY + 22000, kind: 'INDOOR' }],
    });
  }
  // 종류를 모르는 장비
  {
    const a = P(57500, 14000);
    const u = P(57500, 6000);
    out.push({
      systemKey: 'PIPE-8', holdReason: 'UNKNOWN_UNIT_KIND', indoorUnitCount: 2,
      pipes: [{ points: [a, u] }, { points: [P(57500, 10000), P(60500, 10000)] }],
      terminals: [{ x: a[0], y: a[1], kind: 'OPEN' }, { x: u[0], y: u[1], kind: 'UNIT' }, { x: OX + 60500, y: OY + 10000, kind: 'INDOOR' }],
      units: [{ x: u[0], y: u[1] - 500, kind: 'UNIT' }, { x: OX + 60900, y: OY + 10000, kind: 'INDOOR' }],
    });
  }
  // 장비 없는 배관 조각
  {
    const a = P(30000, 1500);
    const b = P(36000, 1500);
    out.push({
      systemKey: 'PIPE-9', holdReason: 'DISCONNECTED', indoorUnitCount: 0,
      pipes: [{ points: [a, b] }],
      terminals: [{ x: a[0], y: a[1], kind: 'OPEN' }, { x: b[0], y: b[1], kind: 'OPEN' }],
      units: [],
    });
  }
  // 이미 완성된 계통
  {
    const ou = P(6000, 40000);
    const a = P(6000, 38500);
    const b = P(16000, 38500);
    out.push({
      systemKey: 'DONE-1', holdReason: null, indoorUnitCount: 3,
      pipes: [{ points: [a, b] }, ...[9000, 12000, 15000].map((x) => ({ points: [P(x, 38500), P(x, 37000)] as Point[] }))],
      terminals: [{ x: a[0], y: a[1], kind: 'OUTDOOR' }, ...[9000, 12000, 15000].map((x) => ({ x: OX + x, y: OY + 37000, kind: 'INDOOR' as const }))],
      units: [{ x: ou[0], y: ou[1], kind: 'OUTDOOR' }, ...[9000, 12000, 15000].map((x) => ({ x: OX + x, y: OY + 36500, kind: 'INDOOR' as const }))],
    });
  }
  return out;
}

const key = (x: number, y: number) => `${Math.round(x * 1000)}:${Math.round(y * 1000)}`;

/** 완성된 계통 하나(DONE-1)만 있는 도면(예시 도면용) */
export function completeTopology(): Topology {
  return { bounds: { minX: OX, minY: OY, maxX: OX + W, maxY: OY + H }, unmatchedLinkHints: 0, unmatchedUnitHints: 0, fragments: base().filter((f) => f.systemKey === 'DONE-1') };
}

/** 끊긴 배관이 있는 도면. 지정(hints)을 받으면 맞춰 본 결과를 돌려준다 */
export function brokenTopology(hints?: TopologyHints | null): Topology {
  const frags = base();
  const bounds = { minX: OX, minY: OY, maxX: OX + W, maxY: OY + H };
  if (!hints || (!hints.links.length && !hints.units.length)) return { bounds, unmatchedLinkHints: 0, unmatchedUnitHints: 0, fragments: frags };

  const openAt = new Map<string, number>(); // 열린 끝 → 묶음 번호
  const outdoorAt = new Map<string, number>(); // 실외기(장비 · 끝) → 묶음 번호
  const unitAt = new Map<string, number>(); // 종류 모르는 장비 → 묶음 번호
  frags.forEach((f, i) => {
    f.terminals.forEach((t) => { if (t.kind === 'OPEN') openAt.set(key(t.x, t.y), i); if (t.kind === 'OUTDOOR') outdoorAt.set(key(t.x, t.y), i); });
    f.units.forEach((u) => { if (u.kind === 'OUTDOOR') outdoorAt.set(key(u.x, u.y), i); if (u.kind === 'UNIT') unitAt.set(key(u.x, u.y), i); });
  });
  const parent = frags.map((_, i) => i);
  const find = (i: number): number => (parent[i] === i ? i : (parent[i] = find(parent[i])));
  const join = (a: number, b: number) => { parent[find(a)] = find(b); };
  const outdoors = new Map<number, Set<string>>(); // 묶음 → 실외기(자리)
  const addOutdoor = (i: number, k: string) => { const s = outdoors.get(i) ?? new Set(); s.add(k); outdoors.set(i, s); };
  frags.forEach((f, i) => f.units.forEach((u) => u.kind === 'OUTDOOR' && addOutdoor(i, key(u.x, u.y))));
  const resolvedUnit = new Set<number>();
  const gapLinked = new Set<number>();
  let unmatchedLinkHints = 0;
  let unmatchedUnitHints = 0;

  for (const l of hints.links) {
    const a = openAt.get(key(...l.from));
    const b = openAt.get(key(...l.to)) ?? outdoorAt.get(key(...l.to));
    if (a === undefined || b === undefined || !Number.isFinite(l.floors)) { unmatchedLinkHints++; continue; }
    if (a === b) gapLinked.add(a);
    const fr = frags[a];
    fr.appliedLinks = [...(fr.appliedLinks ?? []), { ...l, fromLabel: fragmentName(fr), toLabel: fragmentName(frags[b]) }];
    join(a, b);
  }
  for (const u of hints.units) {
    const k = key(u.x, u.y);
    const open = openAt.get(k);
    const unit = unitAt.get(k);
    if (u.kind === 'OUTDOOR' && open !== undefined) addOutdoor(open, k);
    else if (unit !== undefined) { resolvedUnit.add(unit); if (u.kind === 'OUTDOOR') addOutdoor(unit, k); }
    else unmatchedUnitHints++;
  }

  // 묶음끼리 합친 무리마다: 실외기 수, 실내기 수
  const groups = new Map<number, number[]>();
  frags.forEach((_, i) => { const r = find(i); groups.set(r, [...(groups.get(r) ?? []), i]); });
  let n = 0;
  for (const members of groups.values()) {
    const ous = new Set(members.flatMap((i) => [...(outdoors.get(i) ?? [])]));
    const indoor = members.reduce((s, i) => s + frags[i].indoorUnitCount, 0);
    if (members.length === 1 && frags[members[0]].holdReason === null) continue;
    if (!ous.size || !indoor) continue; // 아직 실외기나 실내기가 없는 무리는 그대로
    const sys = `OU-${++n}`;
    members.forEach((i) => {
      const f = frags[i];
      // 실외기가 둘 이상인 무리는 계통이 될 수 없다
      if (ous.size > 1) { f.holdReason = 'MULTIPLE_OUTDOOR'; return; }
      // 끊긴 자리를 잇지 않았거나 장비 종류를 정하지 않은 묶음은 그대로 남는다
      if (f.holdReason === 'DISCONNECTED' && f.indoorUnitCount > 0 && !gapLinked.has(i)) return;
      if (f.holdReason === 'UNKNOWN_UNIT_KIND' && !resolvedUnit.has(i)) return;
      f.holdReason = null;
      f.systemKey = sys;
    });
  }
  return { bounds, unmatchedLinkHints, unmatchedUnitHints, fragments: frags };
}
