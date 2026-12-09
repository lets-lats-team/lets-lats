import { LATS_STEPS, type CheckStep, type LatsCheckBody, type LatsStep } from '../api/contracts';

/**
 * A08 result: 네 단계가 모두 PASS면 PASS, FAIL인 단계가 하나라도 있으면 FAIL.
 * 실패 없이 하지 않은(SKIPPED) 단계만 있으면 서버가 PASS도 FAIL도 받지 않으므로(400) null이다
 */
export const overallResult = (checks: Record<LatsStep, CheckStep>): 'PASS' | 'FAIL' | null =>
  LATS_STEPS.every((k) => checks[k].result === 'PASS') ? 'PASS'
  : LATS_STEPS.some((k) => checks[k].result === 'FAIL') ? 'FAIL'
  : null;

/** overallResult가 null일 때 [등록]을 막으며 보이는 안내 */
export const RESULT_UNDECIDED = '네 단계를 모두 통과하거나 실패한 단계가 있어야 등록할 수 있습니다';

/** A08 본문. 네 단계를 모두 보내고, 원인(note)은 실패한 단계에만 붙인다 */
export function latsCheckBody(appVersion: string, sha256: string, checks: Record<LatsStep, CheckStep>): LatsCheckBody {
  const out = Object.fromEntries(LATS_STEPS.map((k) => {
    const note = checks[k].result === 'FAIL' ? checks[k].note?.trim() : '';
    return [k, note ? { result: checks[k].result, note } : { result: checks[k].result }];
  })) as Record<LatsStep, CheckStep>;
  const result = overallResult(checks);
  if (!result) throw new Error(RESULT_UNDECIDED);
  return { appVersion: appVersion.trim(), sha256, result, checks: out };
}
