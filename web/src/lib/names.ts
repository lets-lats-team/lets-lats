import type { Analysis, PlanNode, ValueItem } from '../api/contracts';

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-/i;

/**
 * 화면에 보일 구간 이름. 서버의 itemId는 긴 ID라 보이지 않고 elementId로 이름을 만든다.
 *  seg-1 → 구간 1, branch-1 → 분기 1, seg-1-feed-2 → 구간 1 연결관 2
 * 모르는 모양은 짧으면 그대로(Mock의 S-01 등), 길면 '구간'
 */
export function elementName(elementId: string | null | undefined, fallback?: string | null): string {
  const el = elementId ?? '';
  const feed = /^seg-(\d+)-feed-(\d+)$/.exec(el);
  if (feed) return `구간 ${feed[1]} 연결관 ${feed[2]}`;
  const run = /^seg-(\d+)-run-(\d+)$/.exec(el);
  if (run) return `구간 ${run[1]} 배관 ${run[2]}`;
  const seg = /^seg-(\d+)$/.exec(el);
  if (seg) return `구간 ${seg[1]}`;
  const br = /^branch-(\d+)$/.exec(el);
  if (br) return `분기 ${br[1]}`;
  for (const s of [el, fallback ?? '']) if (s && s.length <= 16 && !UUID.test(s)) return s;
  return '구간';
}

/** 검토 행(ReviewItem) · 값 항목(ValueItem)의 화면 이름 */
export const itemName = (it: { itemId: string; elementId?: string | null }) => elementName(it.elementId, it.itemId);

/** 관경 글자. 값이 비면 SHD 필수 항목은 확인을 요청하고, 그 밖은 LATS가 가져올 때 정한다고 알린다 */
export const diameterText = (it: { diameterMm: string; diameterRequired?: boolean }) =>
  it.diameterMm ? `Ø${it.diameterMm}` : it.diameterRequired ? '관경 확인 필요' : 'LATS가 가져올 때 자동 선정';

/** itemId → 화면 이름. 저장 알림처럼 itemId만 있을 때 쓴다 */
export function nameOfId(a: Analysis, itemId: string): string {
  const it = a.reviewItems.find((i) => i.itemId === itemId) ?? a.valueItems?.find((v) => v.itemId === itemId);
  return it ? itemName(it) : elementName(null, itemId);
}

const modelOf = (v: ValueItem) => {
  const val = (v.adopted ?? v.original) as { model?: string | null };
  return val.model?.trim() || null;
};

/** 장비 모델: EQUIPMENT 항목의 모델(adopted가 있으면 그것, 없으면 original), 없으면 '모델 확인 필요' */
export function equipmentModel(a: Analysis, n: PlanNode): string {
  const v = a.valueItems?.find((x) => x.valueType === 'EQUIPMENT' && x.elementId === n.id);
  return (v && modelOf(v)) || n.model || '모델 확인 필요';
}

/** 지금 불러온 분석에서 확정한 항목 수(구간 · 값 항목). 새 분석을 만들면 이어지지 않는다 */
export const confirmedCount = (a: Analysis | null | undefined) =>
  (a?.reviewItems.filter((i) => i.status === 'CONFIRMED').length ?? 0) + (a?.valueItems?.filter((v) => v.status === 'CONFIRMED').length ?? 0);

const VALUE_SUFFIX: Record<string, string> = { length: '길이', height: '고저차', diameter: '관경', model: '모델' };

/**
 * 서버 오류(422 items)의 targetKey를 화면 이름으로 바꾼다. 긴 itemId 대신 쓴다.
 *  OAC-5-1:idu-1 → 실내기 1, ODU-1:odu → 실외기(서버의 실외기 키에는 번호가 없다), ODU-1:unit → 도면 단위,
 *  OAC-5-1:seg-12:length → 구간 12 길이
 */
export function targetName(targetKey: string | null | undefined): string | null {
  if (!targetKey) return null;
  const [, el = targetKey, suffix] = targetKey.split(':');
  const unit = /^(idu|odu)(?:-(\d+))?$/i.exec(el);
  const name = unit ? `${unit[1].toLowerCase() === 'idu' ? '실내기' : '실외기'}${unit[2] ? ` ${unit[2]}` : ''}`
    : el.toLowerCase() === 'unit' ? '도면 단위'
    : elementName(el, el);
  return suffix && VALUE_SUFFIX[suffix] ? `${name} ${VALUE_SUFFIX[suffix]}` : name;
}
