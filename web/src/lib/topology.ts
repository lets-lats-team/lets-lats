import type { Topology, TopologyLink } from '../api/contracts';

export function connectionGroups(t: Topology) {
  const groups = new Map<string, { f: number; links: TopologyLink[] }>();
  t.fragments.forEach((fr, f) => {
    for (const link of fr.suggestions ?? []) {
      if (!link.candidate) continue;
      const group = groups.get(link.candidate) ?? { f, links: [] };
      group.links.push(link);
      groups.set(link.candidate, group);
    }
  });
  return groups;
}

export function groupSelected(group: TopologyLink[], links: TopologyLink[]) {
  const selected = links.filter((l) => l.candidate === group[0].candidate);
  return selected.length === group.length && group.every((row) => selected.some((l) =>
    l.floors === 0 && l.from[0] === row.from[0] && l.from[1] === row.from[1]
    && l.to[0] === row.to[0] && l.to[1] === row.to[1]));
}

/** 묶음 보류 사유. 새 값이 더해질 수 있어 모르는 값은 "확인 필요" */
const HOLD: Record<string, string> = {
  NO_OUTDOOR: '실외기 없음', DISCONNECTED: '중간이 끊김', CYCLE: '고리로 읽힘', MULTIPLE_OUTDOOR: '실외기가 둘 이상',
  NOT_BINARY: '한 점에서 셋 이상으로 갈라짐', UNKNOWN_UNIT_KIND: '장비 종류 모름',
};
export const holdLabel = (reason: string | null) => (reason === null ? '완성' : HOLD[reason] ?? '확인 필요');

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
