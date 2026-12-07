import { ApiError, type Analysis, type ReviewAction, type ReviewValue } from '../api/contracts';
import type { components } from '../api/generated/openapi';

type ReviewChange = components['schemas']['ReviewChange'];

/** reason은 비울 수 없다. 입력이 없으면 동작마다 기본 문구로 채운다 */
const DEFAULT_REASON = { CONFIRM: '확인', HOLD: '현장 확인 필요', EDIT: '값 수정' } as const;

/** '15.88/9.52' → 가스관 · 액관(mm) */
function parseDiameter(s: string): { gasMm: number | null; liquidMm: number | null } {
  const [g, l] = s.replace(/[Øø\s]/g, '').split('/').map((x) => (x ? Number(x) : NaN));
  return { gasMm: Number.isFinite(g) ? g : null, liquidMm: Number.isFinite(l) ? l : null };
}

/**
 * 화면의 검토 동작(ReviewAction)을 계약의 A05 변경(ReviewChange)으로 바꾼다.
 * - value는 숫자가 아니라 값 전체이고 valueType은 원래 항목과 같아야 한다
 * - 구간 행의 관경 · 수직 값 수정은 같은 구간(elementId)의 관경 · 고저차 항목으로 보낸다
 * - actor는 보내지 않는다(서버가 로그인한 사람으로 남긴다)
 */
export function toReviewChanges(actions: ReviewAction[], a: Analysis | undefined): ReviewChange[] {
  const rows = new Map((a?.reviewItems ?? []).map((r) => [r.itemId, r]));
  const values = a?.valueItems ?? [];
  const sibling = (itemId: string, type: ReviewValue['valueType']) => {
    const el = rows.get(itemId)?.elementId;
    return el ? values.find((v) => v.elementId === el && v.valueType === type) : undefined;
  };
  return actions.map((o): ReviewChange => {
    const reason = [o.reason?.trim(), o.evidence?.trim()].filter(Boolean).join(' · ') || DEFAULT_REASON[o.action];
    if (o.action === 'HOLD') return { action: 'HOLD', itemId: o.itemId, reason };
    if (o.action === 'CONFIRM') return { action: 'CONFIRM', itemId: o.itemId, reason, ...(o.full ? { value: o.full } : {}) };
    // EDIT
    if (o.full) return { action: 'EDIT', itemId: o.itemId, reason, value: o.full };
    if (o.diameter) {
      const d = sibling(o.itemId, 'SEGMENT_DIAMETER');
      if (!d) throw new ApiError(400, 'NO_DIAMETER_ITEM', '이 구간에는 서버의 관경 항목이 없어 관경을 고칠 수 없습니다.');
      return { action: 'EDIT', itemId: d.itemId, reason, value: { valueType: 'SEGMENT_DIAMETER', ...parseDiameter(o.diameter) } };
    }
    if (o.valueKind === 'VERTICAL') {
      const h = sibling(o.itemId, 'SEGMENT_HEIGHT');
      if (!h) throw new ApiError(400, 'NO_HEIGHT_ITEM', '이 구간에는 서버의 고저차 항목이 없어 수직 값을 고칠 수 없습니다.');
      return { action: 'EDIT', itemId: h.itemId, reason, value: { valueType: 'SEGMENT_HEIGHT', heightDiffM: o.value ?? null } };
    }
    const row = rows.get(o.itemId);
    return {
      action: 'EDIT', itemId: o.itemId, reason,
      value: { valueType: 'SEGMENT_LENGTH', lengthKind: 'FIELD_INPUT', lengthM: o.value ?? null, elbowCount: row?.elbowCount ?? null },
    };
  });
}
