import { ApiError, HTTP_GUIDE } from '../contracts';
import type { components } from '../generated/openapi';
import { holdText } from '../../lib/triage';

export type Problem = components['schemas']['Problem'];

/**
 * 계약의 Problem(detail, code, errors, items, currentReviewVersion …)을 ApiError로 바꾼다.
 * 필드 오류가 있으면 첫 오류의 문구(message)만 보이고, 422의 미확정 항목은 details.missing으로도 넘긴다.
 */
export function problemError(status: number, statusText: string, p: Partial<Problem>): ApiError {
  const field = p.errors?.[0];
  const base = p.detail || p.title || HTTP_GUIDE[status] || statusText || `요청이 실패했습니다 (HTTP ${status}).`;
  // 필드 경로(items[0].itemId 등)는 사용자에게 어려워 보이지 않는다. 필드 오류가 있으면 그 문구만 보인다
  const message = field?.message?.trim() || base;
  return new ApiError(status, p.code ?? `HTTP_${status}`, message, {
    ...p,
    missing: p.items?.map((i) => ({ itemId: i.itemId, status: i.status, reason: holdText(i.holdCode), targetKey: i.targetKey })) as never,
  });
}
