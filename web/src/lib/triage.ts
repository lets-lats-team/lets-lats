import type { Analysis, HoldCode, ReviewItem, WorkSummary } from '../api/contracts';

/**
 * 검토 항목 분류 — "위험한 것부터" 보여 주고, 문제없는 항목은 샘플 근거만 보고 한 번에 확정한다.
 *
 *  missing   필수 누락: SHD에 꼭 들어가야 하는데(shdRequired) 값이나 근거가 없어 보류된 항목. 이게 남으면 SHD가 막힌다(A06 422)
 *  review    검토 필요: AI 추천, 허용 오차를 넘은 값, SHD 필수가 아닌 보류처럼 사람이 한 번 봐야 하는 항목
 *  candidate 정상 후보: 도면 선 · 글자에서 바로 읽었고(CAD) 검사에 걸린 게 없는 미확인 항목. 확정은 여전히 사람이 누른다
 *  confirmed 확정
 *
 * 계약 필드 대응: status, shdRequired, holdCode, sourceRefs[].kind(CAD · AI) — 화면 전용 계산이며 서버 값을 바꾸지 않는다.
 */
export type Tier = 'missing' | 'review' | 'candidate' | 'confirmed';

export function tierOf(it: ReviewItem): Tier {
  if (it.status === 'CONFIRMED') return 'confirmed';
  if (it.status === 'HELD') return it.shdRequired ? 'missing' : 'review';
  if (it.source === 'AI' || it.check) return 'review';
  return 'candidate';
}

export interface Triage { missing: ReviewItem[]; review: ReviewItem[]; candidate: ReviewItem[]; confirmed: ReviewItem[] }

export function triage(items: ReviewItem[]): Triage {
  const t: Triage = { missing: [], review: [], candidate: [], confirmed: [] };
  for (const it of items) t[tierOf(it)].push(it);
  return t;
}

export const TIER_LABEL: Record<Tier, string> = { missing: '필수 누락', review: '검토 필요', candidate: '정상 후보', confirmed: '확정' };
export const TIER_ICON: Record<Tier, string> = { missing: 'i-xc', review: 'i-alert', candidate: 'i-ok', confirmed: 'i-check' };

/** 보류 코드별: 목록 한 줄 문구 · 상세 안내 · 입력할 값 종류 */
const HOLD: Partial<Record<HoldCode, { short: string; guide: string; input: InputKind }>> = {
  NO_VERTICAL_EVIDENCE: { short: '수직 길이 근거 없음', guide: '수직 길이 근거가 없어 SHD를 만들 수 없어요. 층고 × 층 수나 현장 실측값을 넣어 주세요.', input: 'VERTICAL' },
  NO_SCALE_EVIDENCE: { short: '축척 근거 없음', guide: '도면 축척 표기를 찾지 못해 길이를 확정할 수 없어요. 도면의 치수 표기나 현장 실측값으로 길이를 넣어 주세요.', input: 'LENGTH' },
  DIAMETER_UNCLEAR: { short: '관경 표기 불명확', guide: '관경 지시선이 어느 배관을 가리키는지 확실하지 않아요. 원본 위치를 보고 관경을 골라 주세요.', input: 'DIAMETER' },
  AI_DISAGREE: { short: 'AI 두 결과가 다름', guide: '두 모델의 결과가 달라요. 원본을 보고 고르거나 직접 입력하세요.', input: 'LENGTH' },
  AI_UNREADABLE: { short: '표기 판독 불가', guide: '표기를 읽지 못했어요. 원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
  AI_NO_RESPONSE: { short: 'AI 응답 없음', guide: '원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
  AI_DISABLED: { short: 'AI 꺼짐 · 직접 입력', guide: 'AI 외부 전송이 꺼진 작업이에요. 원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
};
export type InputKind = 'VERTICAL' | 'LENGTH' | 'DIAMETER';

export function inputKindOf(it: ReviewItem): InputKind {
  return (it.holdCode && HOLD[it.holdCode]?.input) || 'LENGTH';
}

/** 목록 한 줄: 왜 봐야 하는지 */
export function whyShort(it: ReviewItem): string {
  const t = tierOf(it);
  if (t === 'missing') return `${(it.holdCode && HOLD[it.holdCode]?.short) || it.holdReason || '근거 없음'} · SHD 필수`;
  if (it.status === 'HELD') return it.holdReason || '보류';
  if (it.check) return it.check;
  if (it.source === 'AI') return `AI 추천 관경 Ø${it.diameterMm.split('/')[0]} · 확인 필요`;
  if (t === 'candidate') return '도면 선에서 바로 읽음';
  return '확정';
}

/** 상세 안내 문단 */
export function whyLong(it: ReviewItem): string {
  if (it.status === 'HELD') return (it.holdCode && HOLD[it.holdCode]?.guide) || it.holdNote || it.holdReason;
  if (it.check) return `${it.check}. 원본 위치를 보고 값이 맞으면 확정, 다르면 수정하세요.`;
  if (it.source === 'AI') return `AI 추천 값이에요${it.aiModel ? ` (주담당 ${it.aiModel})` : ''}. 확정값이 아니며, 원본 표기와 같을 때만 확정하세요.`;
  return '도면 선 · 글자에서 바로 읽은 값이고 보류 · AI 추천 · 오차 검사에 걸린 게 없어요.';
}

/** 정상 후보 중 근거 확인용 샘플: 목록 전체에 고르게 흩어서 고른다 */
export function pickSamples<T>(list: T[], n = 5): T[] {
  if (list.length <= n) return list;
  return Array.from({ length: n }, (_, k) => list[Math.round((k * (list.length - 1)) / (n - 1))]);
}

export const lengthOf = (it: ReviewItem) => it.adoptedLengthM ?? it.planLengthM;

/** 작업 목록 카드용 요약을 분석 결과에서 만든다 */
export function summarizeAnalysis(a: Analysis, shdSaved: boolean): WorkSummary {
  const t = triage(a.reviewItems);
  return {
    total: a.reviewItems.length, missing: t.missing.length, review: t.review.length, candidate: t.candidate.length, confirmed: t.confirmed.length,
    outdoor: a.nodes.filter((n) => n.kind === 'OU').length, indoor: a.nodes.filter((n) => n.kind === 'IDU').length,
    planTotalM: +a.reviewItems.reduce((s, i) => s + i.planLengthM, 0).toFixed(2), shdSaved,
  };
}
