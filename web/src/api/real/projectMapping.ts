import type { components } from '../generated/openapi';
import type { AnalysisState, DocumentMeta, Project } from '../contracts';
import { failureShort } from '../../lib/analysisFailure';

/**
 * A10 · A11 계약 응답(ProjectSummary · ProjectDetail)을 화면이 쓰는 Project로 바꿉니다.
 * 화면 전체를 생성 타입으로 바꾸는 작업(W2~W4)이 끝나면 이 파일은 지웁니다.
 */
type Schemas = components['schemas'];
type LatestAnalysis = Pick<Schemas['LatestAnalysis'], 'analysisId' | 'createdAt' | 'state' | 'stage' | 'errorCode'>;

export function stageLabel(a: LatestAnalysis | null | undefined, hasDrawing: boolean): string {
  if (!a) return hasDrawing ? '도면 등록 · 판독 전' : '작성 중';
  switch (a.state) {
    case 'QUEUED': return '대기열';
    case 'RUNNING': return '판독 중';
    case 'FAILED': return failureShort(a.errorCode);
    case 'REVIEW':
      if (a.stage === 'LAYER_ROLES') return '역할 지정 대기';
      if (a.errorCode === 'OPTIONAL_DOC_FAILED') return '검토 대기 · 선택 문서 실패';
      return '검토 대기';
    default: return '';
  }
}

function toDocument(d: Schemas['DocumentSummary']): DocumentMeta {
  return {
    documentId: d.documentId,
    scope: d.scope,
    fileName: d.fileName,
    sizeBytes: d.fileSize,
    role: d.role,
    objectKey: '',
  };
}

function base(p: { projectId: string; name: string; externalRef?: string | null; createdAt: string }): Omit<Project, 'state' | 'stageLabel' | 'updatedAt' | 'latestAnalysisId'> {
  return {
    projectId: p.projectId,
    name: p.name,
    siteKey: p.externalRef ?? '',
    revision: '',
    floor: '',
    scope: '설치',
    unit: '',
    aiEnabled: false,
    drawing: null,
    documents: [],
    isDemo: false,
  };
}

/** A10 목록 한 줄 */
export function fromSummary(s: Schemas['ProjectSummary']): Project {
  const a = s.latestAnalysis ?? null;
  const d = s.latestDrawing ?? null;
  return {
    ...base(s),
    revision: d?.revisionLabel ?? '',
    drawing: d ? { documentId: d.documentId, fileName: d.fileName, sizeBytes: d.fileSize, role: 'DRAWING', objectKey: '' } : null,
    latestAnalysisId: a?.analysisId ?? null,
    errorCode: a?.errorCode ?? null,
    state: (a?.state ?? 'DRAFT') as AnalysisState,
    stageLabel: stageLabel(a, !!d),
    updatedAt: a?.createdAt ?? s.createdAt,
    shdProgress: s.shdProgress ?? null,
  };
}

/** A11 상세. 분석은 최근 것이 앞에 오지 않을 수 있어 createdAt으로 고른다 */
export function fromDetail(d: Schemas['ProjectDetail']): Project {
  const docs = d.documents.map(toDocument);
  // A11은 등록 시각과 ID 오름차순으로 문서를 반환한다.
  const drawingSummary = d.documents.filter((x) => x.role === 'DRAWING').pop();
  const latest = [...d.analyses].sort((x, y) => y.createdAt.localeCompare(x.createdAt))[0] ?? null;
  const floors = drawingSummary?.scope?.floors ?? [];
  return {
    ...base(d),
    aiEnabled: d.aiEnabled,
    revision: drawingSummary?.revisionLabel ?? '',
    floor: floors.join(', '),
    drawing: drawingSummary ? toDocument(drawingSummary) : null,
    documents: docs.filter((x) => x.role !== 'DRAWING'),
    latestAnalysisId: latest?.analysisId ?? null,
    analysisMatchesDrawing: latest && drawingSummary ? latest.drawingId === drawingSummary.documentId : undefined,
    errorCode: latest?.errorCode ?? null,
    state: (latest?.state ?? 'DRAFT') as AnalysisState,
    stageLabel: stageLabel(latest, !!drawingSummary),
    updatedAt: latest?.createdAt ?? d.createdAt,
    latestExports: (latest?.exports ?? []).map(e => ({
      exportId: e.exportId, systemId: e.systemKey, state: e.state, format: e.format,
      reviewVersion: e.reviewVersion, current: e.current, downloadedAt: e.downloadedAt,
    })),
  };
}
