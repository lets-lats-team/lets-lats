import type { Point, Topology, TopologyFragment, TopologyLink, TopologySuggestion } from '../api/contracts';

export interface PickRef { kind: 'terminal' | 'unit'; f: number; i: number }

export const ptKey = (x: number, y: number) => `${x}:${y}`;
export const canAddLinks = (count: number, links: TopologyLink[]) => count + links.length <= 500;

export const pipeNoteLabel = (kind: string) => ({
  EXISTING_CONNECTION: '기존 배관에 접속', REUSE: '기존 배관 재사용', FLOOR_TRANSFER: '다른 층으로 이동',
  OUTDOOR_CONNECTION: '실외기로 연결', FUTURE_END: '추후 공사를 위한 배관 끝', DEMOLITION: '철거',
  UNRELATED: '배관과 무관', UNKNOWN: '문구 확인 필요',
} as Record<string, string>)[kind] ?? '문구 확인 필요';

export function connectionGroups(t: Topology) {
  const groups = new Map<string, { members: Set<number>; links: TopologySuggestion[] }>();
  t.fragments.forEach((fr, f) => {
    for (const link of fr.suggestions ?? []) {
      if (!link.candidate) continue;
      const group = groups.get(link.candidate) ?? { members: new Set<number>(), links: [] };
      group.members.add(f);
      group.links.push(link);
      groups.set(link.candidate, group);
    }
  });
  return groups;
}

/** 계통 전체에 실외기 기호가 없을 때만 워커가 받는 실외기 배관 끝을 대신 쓴다. */
function normalizeOutdoors(fragments: TopologyFragment[], indexes: number[]) {
  const positions = new Set<string>();
  for (const f of indexes) {
    const fr = fragments[f];
    const units = fr.units.filter((p) => {
      if (p.kind !== 'OUTDOOR') return true;
      const k = ptKey(p.x, p.y);
      if (positions.has(k)) return false;
      positions.add(k);
      return true;
    });
    if (units.length !== fr.units.length) fragments[f] = { ...fr, units };
  }
  if (positions.size) return positions.size;
  const ends = indexes.flatMap((f) => fragments[f].terminals.filter((p) => p.kind === 'OUTDOOR').map((p) => ({ f, p })));
  for (const { p } of ends) positions.add(ptKey(p.x, p.y));
  if (positions.size === 1) {
    const { f, p } = ends[0];
    const fr = fragments[f];
    fragments[f] = { ...fr, units: [...fr.units, p] };
  }
  return positions.size;
}

/** 화면에서 거른 뒤에도 도면과 지정 목록은 원래 묶음 번호를 함께 쓴다. */
export function linkScope(t: Topology, value: string) {
  const byKey = new Map<string, number[]>();
  const owner = new Map<string, number | null>();
  t.fragments.forEach((fr, f) => {
    const key = (fr.holdReason === null ? 'done:' : 'open:') + fr.systemKey;
    const parts = byKey.get(key) ?? [];
    parts.push(f);
    byKey.set(key, parts);
    for (const p of [...fr.terminals, ...fr.units]) {
      if (p.kind !== 'OPEN' && p.kind !== 'OUTDOOR') continue;
      const k = ptKey(p.x, p.y);
      owner.set(k, owner.has(k) && owner.get(k) !== f ? null : f);
    }
  });
  const options = new Map<string, string>();
  const unknown = new Set<number>();
  const fragments = [...t.fragments];
  for (const [key, indexes] of byKey) {
    const parts = indexes.map((f) => t.fragments[f]);
    const outdoors = normalizeOutdoors(fragments, indexes);
    const done = key.startsWith('done:');
    if (!done && (outdoors !== 1 || parts.some((p) => p.holdReason === 'NO_OUTDOOR' || p.holdReason === 'MULTIPLE_OUTDOOR'))) {
      indexes.forEach((f) => unknown.add(f));
      if (key === value) options.set(key, `${fragmentName(parts[0])} (소속 미확인)`);
      continue;
    }
    const count = parts.reduce((n, p) => n + p.indoorUnitCount, 0);
    options.set(key, `${parts[0].systemKey} (${done ? '완성' : '미완성'}, 실내기 ${count}대)`);
  }
  const targetOwner = new Map<string, number | null>();
  fragments.forEach((fr, f) => {
    for (const p of [...fr.terminals.filter(p=>p.kind === 'OPEN'), ...fr.units.filter(p=>p.kind === 'OUTDOOR')]) {
      const key = ptKey(p.x,p.y);
      targetOwner.set(key, targetOwner.has(key) && targetOwner.get(key) !== f ? null : f);
    }
  });
  const aliases = new Map<string, string>();
  fragments.forEach((fr, f) => {
    if (fr.units.length !== 1 || fr.units[0].kind !== 'OUTDOOR' || fr.terminals.length !== 2) return;
    const end = fr.terminals.find(p => p.kind === 'OPEN');
    const root = fr.terminals.find(p => p.kind === 'OUTDOOR');
    if (!end || !root) return;
    const start = ptKey(root.x, root.y), finish = ptKey(end.x, end.y);
    const unit = ptKey(fr.units[0].x, fr.units[0].y);
    if (start === finish || unit === finish || targetOwner.get(unit) !== f || targetOwner.get(finish) !== f) return;
    // 분기 없이 이어진 실외기 배관의 열린 끝은 실외기와 같은 접속 위치다.
    const edges = new Map<string, Set<string>>();
    for (const pipe of fr.pipes) {
      for (let i = 1; i < pipe.points.length; i++) {
        const a = ptKey(...pipe.points[i - 1]), b = ptKey(...pipe.points[i]);
        if (a === b) continue;
        if (edges.get(a)?.has(b)) return;
        if (!edges.has(a)) edges.set(a, new Set());
        if (!edges.has(b)) edges.set(b, new Set());
        edges.get(a)!.add(b);
        edges.get(b)!.add(a);
      }
    }
    if (!edges.has(start) || !edges.has(finish) || [...edges].some(([p, adjacent]) => adjacent.size !== (p === start || p === finish ? 1 : 2))) return;
    const visited = new Set<string>();
    let current: string | undefined = start;
    while (current !== undefined) {
      visited.add(current);
      current = [...edges.get(current)!].find(p => !visited.has(p));
    }
    if (visited.size !== edges.size || !visited.has(finish)) return;
    aliases.set(unit, finish);
    aliases.set(finish, unit);
  });
  if (unknown.size) options.set('unknown', `소속 미확인 배관 (${unknown.size}묶음)`);
  const primary = value === 'unknown' ? unknown : new Set(byKey.get(value));
  const related = new Set<number>();
  const groups = connectionGroups(t);
  const readOnly = value.startsWith('done:');
  for (const [key, group] of groups) {
    // 후보가 한쪽에만 기록돼도 반대편에서 찾는다. 겹친 좌표는 어느 쪽에도 배정하지 않는다.
    for (const link of group.links) {
      for (const point of [link.from, link.to]) {
        const f = owner.get(ptKey(...point));
        if (f != null) group.members.add(f);
      }
    }
    if (!value) continue;
    if (readOnly || ![...group.members].some((f) => primary.has(f))) groups.delete(key);
    else for (const f of group.members) if (!primary.has(f)) related.add(f);
  }
  return { topology: { ...t, fragments }, options, primary, related, unknown, groups, readOnly, targetOwner, aliases };
}

export function canPickTopology(scope: ReturnType<typeof linkScope>, scopeKey: string, used: Set<string>, pick: PickRef | null, ref: PickRef, linkCount = 0) {
  const { topology, readOnly, primary, related, unknown, targetOwner, aliases } = scope;
  const fr = topology.fragments[ref.f];
  if (!fr || readOnly) return false;
  const unit = ref.kind === 'unit' ? fr.units[ref.i] : null;
  const end = ref.kind === 'terminal' ? fr.terminals[ref.i] : null;
  const point = end ?? unit;
  if (!point) return false;
  const key = ptKey(point.x, point.y);
  const alias = aliases.get(key);
  const taken = used.has(key) || (alias !== undefined && used.has(alias));
  if (end && (end.kind !== 'OPEN' || fr.holdReason === null || taken)) return false;
  if (unit?.kind === 'INDOOR') return false;
  if (pick?.kind === 'terminal') {
    const origin = topology.fragments[pick.f]?.terminals[pick.i];
    if (!origin) return false;
    if (unit?.kind === 'UNIT') return false;
    const originKey = ptKey(origin.x, origin.y);
    if (key === originKey || alias === originKey) return ref.kind === pick.kind && ref.f === pick.f && ref.i === pick.i;
    if (linkCount >= 500 || targetOwner.get(key) === null) return false;
    if (origin.level != null && point.level != null && Math.abs(point.level - origin.level) > 100) return false;
  }
  if (unit?.kind === 'OUTDOOR') {
    if (pick?.kind !== 'terminal' || taken) return false;
    if (fr.terminals.some(t => t.kind === 'EXISTING_PIPE' || t.kind === 'FUTURE_END') &&
        !fr.terminals.some(t => t.kind === 'OPEN')) return false;
    if (scopeKey === 'unknown' || (primary.has(pick.f) && unknown.has(pick.f))) return true;
  }
  if (!scopeKey) return true;
  if (fr.holdReason === null) return false;
  if (unit?.kind === 'UNIT') return primary.has(ref.f);
  if (pick?.kind !== 'terminal') return primary.has(ref.f) || unknown.has(ref.f);
  // 한쪽은 반드시 선택한 범위에 있어야 한다.
  if (!primary.has(pick.f)) return primary.has(ref.f);
  return scopeKey === 'unknown' || unknown.has(pick.f) || primary.has(ref.f) || unknown.has(ref.f) || related.has(ref.f);
}

export function connectionPartners(scope: ReturnType<typeof linkScope>, scopeKey: string, used: Set<string>, pick: PickRef | null, linkCount = 0) {
  if (pick?.kind !== 'terminal') return [];
  const eligible = scope.topology.fragments.flatMap((fr, f) => [
    ...fr.terminals.map((point, i) => ({ point, ref: { kind: 'terminal' as const, f, i } })),
    ...fr.units.map((point, i) => ({ point, ref: { kind: 'unit' as const, f, i } })),
  ]).filter(({ ref }) => !(ref.kind === pick.kind && ref.f === pick.f && ref.i === pick.i) && canPickTopology(scope, scopeKey, used, pick, ref, linkCount));
  return [...new Map(eligible.map(item => {
    const key = ptKey(item.point.x, item.point.y);
    return [[key, scope.aliases.get(key) ?? key].sort()[0], item] as const;
  })).values()];
}

export function groupSelected(group: TopologyLink[], links: TopologyLink[]) {
  const selected = links.filter((l) => l.candidate === group[0].candidate);
  return selected.length === group.length && group.every((row) => selected.some((l) => sameLink(l, row)));
}

export const sameLink = (a: TopologyLink, b: TopologyLink) => a.floors === b.floors
  && (a.candidate ?? null) === (b.candidate ?? null) && ptKey(...a.from) === ptKey(...b.from) && ptKey(...a.to) === ptKey(...b.to);

export const plainLink = ({ from, to, floors, candidate, fromLabel, toLabel }: TopologyLink): TopologyLink => ({ from, to, floors,
  ...(candidate ? { candidate } : {}), ...(fromLabel ? { fromLabel: fromLabel.slice(0, 500) } : {}), ...(toLabel ? { toLabel: toLabel.slice(0, 500) } : {}) });

export function fragmentName(fr: TopologyFragment, includeKey = true) {
  const floors = [...new Set([...fr.units, ...fr.terminals].map((p) => p.floor).filter(Boolean))];
  const names = fr.systemNames?.join(', ') || (includeKey ? fr.systemKey : '');
  const outdoor = [...fr.units, ...fr.terminals].some((p) => p.kind === 'OUTDOOR');
  return [floors.join(', '), outdoor ? '실외기' : '', fr.indoorUnitCount ? `실내기 ${fr.indoorUnitCount}대` : '', names, fr.rooms?.[0]]
    .filter(Boolean).join(' ') || fr.systemKey;
}

export function pointOwner(fragments: TopologyFragment[], point: Point) {
  const key = ptKey(...point);
  const terminals = fragments.filter((fr) => [...fr.terminals, ...fr.units].some((p) => ptKey(p.x, p.y) === key));
  if (terminals.length) return terminals.length === 1 ? terminals[0] : undefined;
  const pipes = fragments.filter((fr) => fr.pipes.some((line) => line.points.some((p) => ptKey(...p) === key)));
  return pipes.length === 1 ? pipes[0] : undefined;
}

/** 묶음 보류 사유. 새 값이 더해질 수 있어 모르는 값은 "확인 필요" */
const HOLD: Record<string, string> = {
  NO_OUTDOOR: '실외기 없음', DISCONNECTED: '중간이 끊김', CYCLE: '고리로 읽힘', MULTIPLE_OUTDOOR: '실외기가 둘 이상',
  NOT_BINARY: '한 점에서 셋 이상으로 갈라짐', UNKNOWN_UNIT_KIND: '장비 종류 모름',
};
export const holdLabel = (reason: string | null) => (reason === null ? '완성' : HOLD[reason] ?? '확인 필요');

const LINK_ACTION: Record<string, string> = {
  NO_OUTDOOR: '실외기 쪽 끝을 이어 주세요.', DISCONNECTED: '남은 열린 끝을 확인하고 이어 주세요.',
  CYCLE: '고리로 이어진 배관과 기존 지정을 확인해 주세요.', MULTIPLE_OUTDOOR: '잘못 이은 실외기를 확인해 주세요.',
  UNKNOWN_UNIT_KIND: '종류를 모르는 장비를 확인하고 지정해 주세요.', NOT_BINARY: '분기관과 연결된 배관을 확인해 주세요.',
};
export const holdAction = (reason: string | null) => LINK_ACTION[reason ?? ''] ?? '남은 배관 끝과 장비를 확인해 주세요.';

/** 못 이은 배관 묶음: 아직 계통이 아니고 실내기가 달린 묶음(실외기만 있는 묶음은 세지 않는다) */
export const unlinkedOf = (t: Topology) => t.fragments.filter((f) => f.holdReason !== null && f.indoorUnitCount > 0);

/** 결과 안내: 완성된 계통 수(같은 systemKey는 하나), 못 이은 묶음 수, 서버가 자리를 못 찾은 지정 수 */
export function linkSummary(t: Topology) {
  return {
    systems: new Set(t.fragments.filter((f) => f.holdReason === null).map((f) => f.systemKey)).size,
    unlinked: unlinkedOf(t).length,
    unmatched: (t.unmatchedLinkHints ?? 0) + (t.unmatchedUnitHints ?? 0),
  };
}
