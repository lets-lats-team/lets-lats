import { OUTDOOR_SERIES, type CatalogModel, type ReviewValue } from '../api/contracts';

export const KIND_LABEL: Record<string, string> = { OUTDOOR_UNIT: '실외기', INDOOR_UNIT: '실내기' };

/** 실외기 모델을 시리즈별로 묶는다. 순서는 OUTDOOR_SERIES, 그 밖의 시리즈는 이름 순, 시리즈가 없는 모델은 맨 뒤 */
export function bySeries(models: CatalogModel[]): { series: string | null; models: CatalogModel[] }[] {
  const map = new Map<string | null, CatalogModel[]>();
  for (const m of models) {
    const k = m.series?.trim() || null;
    map.set(k, [...(map.get(k) ?? []), m]);
  }
  const rank = (k: string | null) => (k == null ? Infinity : OUTDOOR_SERIES.includes(k) ? OUTDOOR_SERIES.indexOf(k) : OUTDOOR_SERIES.length);
  return [...map.entries()]
    .sort(([a], [b]) => rank(a) - rank(b) || (a ?? '').localeCompare(b ?? '', 'ko'))
    .map(([series, models]) => ({ series, models }));
}

type Comparison = Extract<ReviewValue, { valueType: 'COMPARISON' }>;

/**
 * 내역서 대조 줄 이름. 모델이 있으면 모델로, 모델 없이 (종류, 냉방 kW)별로 센 줄(#66)이면 "실내기 6 kW"처럼 종류와 용량으로 보인다.
feature/comparison-capacity-kw

 * capacityKw는 워커가 저장하지만 API 계약(ComparisonValue)에 아직 없어, 서버에 더해지기 전에는 실제 응답에 없다
main
 */
export function comparisonLabel(c: Comparison): string {
  const kind = c.kind ? KIND_LABEL[c.kind] ?? c.kind : '';
  if (c.model) return kind ? `${kind} ${c.model}` : c.model;
  const kw = c.capacityKw;
  if (typeof kw === 'number' && Number.isFinite(kw)) return `${kind || '장비'} ${+kw.toFixed(2)} kW`;
  return kind || '대조 항목';
}
