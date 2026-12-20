import type { Analysis, HoldCode, ReviewItem, WorkSummary } from '../api/contracts';

export function installationHeightWarnings(items: (ReviewItem | undefined)[]): string[] {
  const missing = items.filter(i => i?.estimated?.includes('installationHeightMissing')).length;
  const unverified = items.filter(i => i?.estimated?.includes('installationHeightUnverified')).length;
  return [
    ...(missing ? [`높이 정보가 빠진 구간 ${missing}개가 있습니다. 설치 높이가 반영되지 않은 값을 확인해 주세요.`] : []),
    ...(unverified ? [`이전 분석에서 높이 출처를 확인할 수 없는 구간 ${unverified}개가 있습니다. 값을 확인하거나 레이어 역할에서 다시 분석해 주세요.`] : []),
  ];
}

export function installationHeightNote(it: ReviewItem | undefined, forHeight = false): string | undefined {
  if (it?.estimated?.includes('floorHeightProfileUnresolved')) return '지나는 층의 높이 또는 연결 방향 확인 필요';
  if (it?.estimated?.includes('floorHeightProfile')) {
    if (it.estimated.includes('installationHeightHeld') || it.status === 'HELD' && it.originalLengthMissing) return '층별 층고 계산 근거 확인 필요';
    if (it.estimated.includes('recordedLengthUnchanged')) return '층별 층고로 고저차 계산. 도면 기록 길이 유지';
    if (it.estimated.includes('installationHeightMissing')) return '층별 층고로 계산. 설치 높이 확인 필요';
    return '확정한 층별 층고의 합으로 계산';
  }
  if (it?.estimated?.includes('installationHeightUnverified')) {
    return '이전 분석의 설치 높이 출처 확인 필요';
  }
  if (it?.estimated?.includes('installationHeightHeld')) {
    if (it.estimated.includes('riserDirectionUnknown')) return '입상 방향을 확인할 수 없어 설치 높이 계산 보류';
    if (it.estimated.includes('mixedRiserHeightHeld')) return '오르내림이 섞인 입상에 적용할 높이 근거가 없어 계산 보류';
    return '입력한 설치 높이 계산 보류';
  }
  if (it?.estimated?.includes('installationHeightMissing')) {
    return it.crossesFloors
      ? (it.status === 'HELD' && it.planLengthM === 0 ? '설치 높이 정보 없음, 수직 길이 보류' : '설치 높이 정보 없음, 층고로만 보정')
      : '높이 정보 없음, 평면 길이만 반영';
  }
  if (it?.estimated?.includes('installationHeightInput')) {
    if (forHeight) return '입력한 설치 높이로 계산';
    if (it.estimated.includes('installationLengthHeld')) return '설치 높이로 고저차 계산. 길이 보류';
    return it.estimated.includes('recordedLengthUnchanged')
      ? '입력한 설치 높이로 계산. 기록 길이에 수직 길이가 포함됐을 수 있어 길이 유지'
      : '입력한 설치 높이로 계산';
  }
}
export const hasInstallationHeight = (it: ReviewItem) => !!it.estimated?.includes('installationHeightInput')
  && !it.estimated.includes('recordedLengthUnchanged') && !it.estimated.includes('installationLengthHeld');

export function originalLengthLabel(it: ReviewItem): string {
  if (it.originalLengthMissing) return '원본 길이';
  if (it.estimated?.includes('recordedLengthUnchanged')) return '도면 기록값';
  if (it.estimated?.includes('floorHeightProfile') && !hasInstallationHeight(it)) return '층고 반영 길이';
  return hasInstallationHeight(it) ? '계산된 전체 길이' : '평면 계산값';
}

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
const HOLD: Partial<Record<HoldCode | string, { short: string; guide: string; input: InputKind }>> = {
  // 서버(PR 13) 보류 코드
  NEEDS_FLOOR_HEIGHT: { short: '층고가 없어 수직 길이를 계산하지 못했습니다', guide: '층고가 없어 수직 길이를 계산하지 못했습니다. 레이어 역할 화면에서 층고를 넣고 다시 분석하면 구간 길이와 고저차를 함께 계산합니다.', input: 'FLOOR_HEIGHT' },
  NEEDS_UNIT: { short: '도면의 단위를 알 수 없습니다', guide: '도면의 단위를 알 수 없습니다. 레이어 역할에서 단위(mm · m)를 정해 다시 분석하거나 값을 직접 넣어 주세요.', input: 'LENGTH' },
  CAD_UNREADABLE: { short: '도면에서 값을 찾지 못했습니다', guide: '도면에서 값을 찾지 못했습니다. 원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
  CAD_NO_RISER_FLOORS: { short: '층 이동 정보가 없습니다', guide: '도면에서 지나는 층 수와 방향을 확인하지 못했습니다. 원본에서 확인해 길이와 고저차를 직접 입력하세요.', input: 'LENGTH' },
  CAD_CONFLICT: { short: '도면의 값이 서로 다릅니다', guide: '도면의 값이 서로 다릅니다. 원본 위치를 보고 맞는 값을 고르세요.', input: 'LENGTH' },
  // 이어지지 않은 계통: 서버가 확정을 받지 않는다. 값을 넣지 않고 배관 잇기로 보낸다(input: LINK)
  CAD_DISCONNECTED: { short: '배관이 중간에 끊겨 있습니다', guide: '배관이 중간에 끊겨 있습니다. 배관 잇기로 이어 주세요.', input: 'LINK' },
  CAD_NO_OUTDOOR: { short: '실외기에 이어지지 않은 배관입니다', guide: '실외기에 이어지지 않은 배관입니다. 배관 잇기로 실외기와 이어 주세요.', input: 'LINK' },
  CAD_UNKNOWN_UNIT_KIND: { short: '실내기인지 실외기인지 알 수 없습니다', guide: '실내기인지 실외기인지 알 수 없습니다. 배관 잇기에서 장비 종류를 정해 주세요.', input: 'LINK' },
  CAD_MULTIPLE_OUTDOOR: { short: '실외기가 여러 대 이어져 있습니다', guide: '실외기가 여러 대 이어져 있습니다. 원본을 보고 배관 잇기에서 계통을 정리해 주세요.', input: 'LINK' },
  CAD_NOT_BINARY: { short: '헤더 또는 분기 연결 문제로 SHD를 만들 수 없습니다', guide: '헤더처럼 세 갈래 이상으로 나뉘거나 분기관 연결이 빠진 계통은 SHD로 만들 수 없습니다. 원본에서 분기 형식과 이음을 확인해 주세요.', input: 'LINK' },
  CAD_CYCLE: { short: '배관이 고리 모양으로 이어져 있습니다', guide: '배관이 고리 모양으로 이어져 있습니다. 원본을 보고 배관 잇기에서 이음을 확인해 주세요.', input: 'LINK' },
  CAD_TOO_DEEP: { short: '분기 단계가 너무 많습니다', guide: '분기 단계가 너무 많습니다. 원본을 보고 배관 잇기에서 이음을 확인해 주세요.', input: 'LINK' },
  USER_HELD: { short: '담당자가 보류했습니다', guide: '담당자가 보류했습니다.', input: 'LENGTH' },
  NO_VERTICAL_EVIDENCE: { short: '수직 길이 근거 없음', guide: '수직 길이 근거가 없어 SHD를 만들 수 없어요. 층별 층고를 입력하거나 확인한 구간 고저차와 근거를 넣어 주세요.', input: 'VERTICAL' },
  NO_SCALE_EVIDENCE: { short: '축척 근거 없음', guide: '도면 축척 표기를 찾지 못해 길이를 확정할 수 없어요. 도면의 치수 표기나 현장 실측값으로 길이를 넣어 주세요.', input: 'LENGTH' },
  DIAMETER_UNCLEAR: { short: '관경 표기 불명확', guide: '관경 지시선이 어느 배관을 가리키는지 확실하지 않아요. 원본 위치를 보고 관경을 골라 주세요.', input: 'DIAMETER' },
  AI_DISAGREE: { short: 'AI 두 결과가 다름', guide: '두 모델의 결과가 달라요. 원본을 보고 고르거나 직접 입력하세요.', input: 'LENGTH' },
  AI_UNREADABLE: { short: '표기 판독 불가', guide: '표기를 읽지 못했어요. 원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
  AI_NO_RESPONSE: { short: 'AI 응답 없음', guide: '원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
  AI_DISABLED: { short: 'AI 꺼짐 · 직접 입력', guide: 'AI 외부 전송이 꺼진 작업이에요. 원본 위치를 보고 직접 입력하세요.', input: 'LENGTH' },
};
/** LINK: 배관 잇기로 보낸다(확정 불가) · FLOOR_HEIGHT: 레이어 역할 화면에서 층고를 넣고 다시 분석한다 */
export type InputKind = 'VERTICAL' | 'LENGTH' | 'DIAMETER' | 'LINK' | 'FLOOR_HEIGHT';

/** 이어지지 않은 계통의 보류 코드. 서버가 확정을 받지 않으니 [확정] 대신 [배관 잇기]로 안내한다 */
export const LINK_CODES = ['CAD_DISCONNECTED', 'CAD_NO_OUTDOOR', 'CAD_CYCLE', 'CAD_MULTIPLE_OUTDOOR', 'CAD_UNKNOWN_UNIT_KIND', 'CAD_NOT_BINARY', 'CAD_TOO_DEEP'];
export const needsLink = (code: string | null | undefined) => !!code && LINK_CODES.includes(code);
/** 층고가 없어 보류(길이 · 고저차 둘 다 비어 있음). 직접 입력 대신 층고를 넣고 다시 분석한다 */
export const needsFloorHeight = (code: string | null | undefined) => code === 'NEEDS_FLOOR_HEIGHT';

/** 보류 이유 한 줄. 담당자 보류(USER_HELD)는 담당자가 쓴 이유를 함께, 모르는 코드는 "확인이 필요합니다" */
export function holdText(code: string | null | undefined, reason?: string | null): string {
  const base = (code && HOLD[code]?.short) || (code ? '확인이 필요합니다' : '');
  if (code === 'USER_HELD') return reason ? `${base} · ${reason}` : base;
  return base || reason || '확인이 필요합니다';
}

export function inputKindOf(it: ReviewItem): InputKind {
  return (it.holdCode && HOLD[it.holdCode]?.input) || 'LENGTH';
}

/** 목록 한 줄: 왜 봐야 하는지 */
export function whyShort(it: ReviewItem): string {
  const t = tierOf(it);
  if (t === 'missing') return `${holdText(it.holdCode, it.holdReason)} · SHD 필수`;
  if (it.status === 'HELD') return it.holdCode ? holdText(it.holdCode, it.holdReason) : it.holdReason || '보류';
  if (it.check) return it.check;
  if (it.source === 'AI') return `AI 추천 관경 Ø${it.diameterMm.split('/')[0]} · 확인 필요`;
  if (t === 'candidate') return '도면 선에서 바로 읽음';
  return '확정';
}

/** 상세 안내 문단 */
export function whyLong(it: ReviewItem): string {
  if (it.status === 'HELD') {
    const g = it.holdCode && HOLD[it.holdCode]?.guide;
    if (it.holdCode === 'USER_HELD') return `${g}${it.holdReason ? ` 이유: ${it.holdReason}` : ''}`;
    return g || it.holdNote || it.holdReason || '확인이 필요합니다.';
  }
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
