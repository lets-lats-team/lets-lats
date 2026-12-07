import type { Analysis, SystemSummary } from '../api/contracts';

/** 지금 화면의 계통: 불러온 계통(A04 systemKey), 없으면 첫 계통 */
export const currentSystem = (a: Analysis): SystemSummary | undefined =>
  a.systems.find((s) => s.systemId === a.systemKey) ?? a.systems[0];

/** SHD를 만들 수 있는지: 계통의 확정하지 않은 SHD 필수 항목 수(A04)가 0. 서버가 주지 않으면(옛 응답) 구간 행으로 센다 */
export function shdBlockers(a: Analysis): number {
  const s = currentSystem(a);
  if (s?.shdRequiredUnconfirmedCount != null) return s.shdRequiredUnconfirmedCount;
  return a.reviewItems.filter((i) => (!s || i.systemId === s.systemId) && i.shdRequired && i.status !== 'CONFIRMED').length;
}
