import type { components } from '../generated/openapi';
import type { ExportJob } from '../contracts';

type ExportView = components['schemas']['ExportView'];
type CheckStep = components['schemas']['CheckStep'];

/** PASS → 통과, FAIL → 실패, SKIPPED · 없음 → 미실행 */
const step = (s: CheckStep | null | undefined): boolean | null =>
  s?.result === 'PASS' ? true : s?.result === 'FAIL' ? false : null;

/**
 * A07 응답(계약의 ExportView)을 화면용 ExportJob으로 바꾼다.
 * - 검증 상태는 latsChecks[0](가장 최근 기록)의 result. 기록이 없으면 UNVERIFIED
 * - 단계: shdImport → Import CAD, hvcReopen → 저장 · 재열기, systemCheck → System Check
 */
export function fromExportView(v: ExportView): ExportJob {
  const last = v.latsChecks?.[0];
  return {
    exportId: v.exportId,
    analysisId: v.analysisId,
    systemId: v.systemKey,
    format: v.format,
    reviewVersion: v.reviewVersion,
    targetVersion: v.targetVersion ?? '',
    state: v.state,
    sha256: v.sha256 ?? null,
    downloadUrl: v.downloadUrl ?? null,
    latsCheck: last
      ? {
          status: last.result,
          appVersion: last.appVersion,
          sha256: last.sha256,
          steps: { importCad: step(last.checks?.shdImport), saveReopen: step(last.checks?.hvcReopen), systemCheck: step(last.checks?.systemCheck) },
          evidenceKey: last.evidenceKey ?? undefined,
          checkedAt: last.checkedAt,
        }
      : { status: 'UNVERIFIED' },
    isDemo: false,
    createdAt: v.createdAt,
  };
}
