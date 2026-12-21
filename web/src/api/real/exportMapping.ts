import type { components } from '../generated/openapi';
import { LATS_STEPS, type ExportJob } from '../contracts';

type ExportView = components['schemas']['ExportView'];
type CheckStep = components['schemas']['CheckStep'];

const step = (s: CheckStep | null | undefined) => (s ? { result: s.result, note: s.note ?? null } : undefined);

/**
 * A07 응답(계약의 ExportView)을 화면용 ExportJob으로 바꾼다.
 * - 검증 상태는 latsChecks[0](가장 최근 기록)의 result. 기록이 없으면 UNVERIFIED
 * - 단계: shdImport(SHD 파일 열기) · valueMatch(값 대조) · hvcReopen(저장 후 다시 열기) · systemCheck. 없는 단계는 빠진다
 */
export function fromExportView(v: ExportView): ExportJob {
  const last = v.latsChecks?.[0];
  return {
    exportId: v.exportId,
    draft: v.draft ?? false,
    current: v.current,
    downloadedAt: v.downloadedAt ?? null,
    fileName: v.fileName ?? null,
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
          steps: Object.fromEntries(LATS_STEPS.flatMap((k) => { const s = step(last.checks?.[k]); return s ? [[k, s]] : []; })),
          evidenceKey: last.evidenceKey ?? undefined,
          checkedAt: last.checkedAt,
        }
      : { status: 'UNVERIFIED' },
    isDemo: false,
    createdAt: v.createdAt,
  };
}
