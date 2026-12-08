import { LATS_STEPS, type CheckStep, type LatsCheckBody, type LatsStep } from '../api/contracts';

/** A08 result: 네 단계가 모두 PASS면 PASS, 하나라도 FAIL이면 FAIL. LatsCheckResult에는 이 둘만 있어 하지 않은 단계가 있어도 FAIL이다 */
export const overallResult = (checks: Record<LatsStep, CheckStep>): 'PASS' | 'FAIL' =>
  (LATS_STEPS.every((k) => checks[k].result === 'PASS') ? 'PASS' : 'FAIL');

/** A08 본문. 네 단계를 모두 보내고, 원인(note)은 실패한 단계에만 붙인다 */
export function latsCheckBody(appVersion: string, sha256: string, checks: Record<LatsStep, CheckStep>): LatsCheckBody {
  const out = Object.fromEntries(LATS_STEPS.map((k) => {
    const note = checks[k].result === 'FAIL' ? checks[k].note?.trim() : '';
    return [k, note ? { result: checks[k].result, note } : { result: checks[k].result }];
  })) as Record<LatsStep, CheckStep>;
  return { appVersion: appVersion.trim(), sha256, result: overallResult(checks), checks: out };
}
