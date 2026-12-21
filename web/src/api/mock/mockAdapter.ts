import { readCookie, setAccount, useSession } from '../session';
import { mockSessionCookie } from './config';
import type { ApiAdapter } from '../adapter';
import {
  ApiError, LAYER_ROLE_LABEL, type Analysis, type AnalysisErrorCode, type AppEvent, type CreateExportBody, type CreateProjectBody,
  type DocumentCreated, type DocumentMeta, type ExportJob, type LatsCheckBody, type LayerAiCandidate, type LayerRole, type MissingRequiredItem, type Project,
  type RegisterDocumentBody, type ReviewItem, type ReviewPatchBody, type StartAnalysisBody, type UploadRequestBody,
  type UploadTicket, type AnalysisScope, type Topology, type TopologyHints, type ValueItem, type CatalogModel, type PreviewBackground, type ReviewSaved,
} from '../contracts';
import { fromExportView } from '../real/exportMapping';
import type { components } from '../generated/openapi';
import { BIG_DRAWING, buildPlan, SAMPLE_DRAWING } from './data';
import { brokenTopology, completeTopology } from './topology';
import { mockBackground, MOCK_VIEW_FIT } from './background';
import { comparisonItems, defaultValues, MOCK_MODELS, secondSystem, unitItem } from './reviewValues';

/** 배관 잇기 Mock: 이 도면들은 계통이 이미 다 이어져 있고, 그 밖의 도면(A동 등)은 끊긴 배관 묶음이 나온다 */
const COMPLETE_DRAWINGS = [SAMPLE_DRAWING, 'SAMPLE_3F_C.dwg'];
import { contentTypeFor, extOf, MAX_UPLOAD_BYTES, ROLE_EXTENSIONS } from '../uploadRules';
import { summarizeAnalysis } from '../../lib/triage';
import { failureShort } from '../../lib/analysisFailure';
import { newId, nowLabel, safeStorage, seeded, sleep } from '../../lib/util';

/**
 * MockApiAdapter — 서버 없이 화면 흐름을 확인하기 위한 어댑터.
 * - 데이터는 localStorage에 저장되어 새로고침 후에도 남습니다.
 * - 분석 · 출력 진행 상태는 시작 시각 기준으로 계산하므로 폴링 중 새로고침해도 이어집니다.
 * - 모든 결과에 isDemo: true. 파일은 서버로 전송되지 않습니다.
 */

interface StoredAnalysis {
  analysisId: string;
  projectId: string;
  requestId: string;
  drawingName: string;
  drawingSize: number;
  layerRoles: Record<string, LayerRole> | null;
  fail: AnalysisErrorCode | null;
  /** 판독을 요청할 때 작업의 AI 동의. 켜져 있으면 첫 분석에 L1 역할 후보를 붙인다 */
  aiEnabled?: boolean;
  /** A03으로 받은 층 수 · 층고 (A04 input으로 돌려준다) */
  floorCount?: number | null;
  floorHeightM?: number | null;
  floorHeights?: StartAnalysisBody['floorHeights'];
  branchHeightM?: number | null;
  indoorHeightM?: number | null;
  /** A03으로 받은 나머지 입력(A04 input으로 그대로 돌려준다) */
  drawingId?: string;
  documentIds?: string[];
  scope?: AnalysisScope | null;
  unit?: string | null;
  scale?: number | null;
  pipingMode?: string | null;
  /** 배관 잇기 지정(초안). 받은 그대로 돌려주고 Mock 배관 묶음을 맞춰 본다 */
  topologyHints?: TopologyHints | null;
  startedAt: number;
  /** REVIEW 이후 검토 결과 (A05로 갱신) */
  items: ReviewItem[] | null;
  /** 두 번째 계통(SYS-2)의 검토 결과. A동 도면만 */
  items2?: ReviewItem[] | null;
  /** 길이 말고 다른 값 항목(장비 · 고저차 · 관경 · 도면 단위). 처음 검토 때 만들고 A05로 갱신 */
  values?: ValueItem[] | null;
  /** 예시 "완료" 작업: 값 항목도 확정된 채로 시작 */
  valuesConfirmed?: boolean;
  reviewVersion: number;
}
interface StoredExport extends Omit<ExportJob, 'state' | 'sha256'> { startedAt: number; sha: string; checks?: components['schemas']['LatsCheckView'][] }
interface DB {
  v: 3;
  projects: Record<string, Project>;
  analyses: Record<string, StoredAnalysis>;
  /** A02A로 받은 objectKey → 올릴 파일. uploaded는 서명 PUT이 끝났는지 */
  files: Record<string, { fileName: string; sizeBytes: number; projectId?: string; uploaded?: boolean }>;
  /** A02 requestId → 본문과 결과 (같은 requestId에 다른 본문이면 409) */
  documentRequests?: Record<string, { body: string; documentId: string }>;
  exports: Record<string, StoredExport>;
  requests: Record<string, string>; // requestId → 결과 id (중복 요청 방지)
}

function mockAccount() {
  const { account } = useSession.getState();
  if (!account || !readCookie(mockSessionCookie)) {
    setAccount(null);
    throw new ApiError(401, 'UNAUTHENTICATED', '다시 로그인해 주세요.');
  }
  return account;
}
/** 실제 API의 400 VALIDATION_FAILED와 같은 모양 (errors[0].field) */
function fieldError(field: string, message: string) {
  return new ApiError(400, 'VALIDATION_FAILED', '입력한 내용을 확인해 주세요.', { errors: [{ field, message }] });
}
/** 서버 422 items의 targetKey 모양. 실내기는 번호가 붙고(OAC-5-1:idu-1) 실외기는 계통에 하나라 번호가 없다(ODU-1:odu) */
function unitKey(v: ValueItem) {
  if ((v.original as { elementKind?: string }).elementKind === 'OUTDOOR_UNIT') return `${v.systemKey ?? ''}:odu`;
  return `${v.systemKey ?? ''}:idu-${/\d+/.exec(v.elementId ?? '')?.[0] ?? '1'}`;
}
function requireVerifier() {
  if (mockAccount().role !== 'VERIFIER') throw new ApiError(403, 'FORBIDDEN', '검증 담당자만 사용할 수 있습니다.');
}
const store = () => safeStorage<DB | null>('letslats-mock-db-v3:' + mockAccount().userId, null);
const T = { queued: 1100, convert: 2400, extract: 3600 };
/** Mock 출력은 이 시간(ms)이 지나면 READY */
const EXPORT_READY_MS = 2300;

function seedDb(): DB {
  const now = Date.now();
  const iso = (msAgo: number) => new Date(now - msAgo).toISOString();
  const db: DB = { v: 3, projects: {}, analyses: {}, files: {}, exports: {}, requests: {} };
  const mk = (id: string, name: string, site: string, rev: string, floor: string, scope: Project['scope'], drawing: string, size: number, ago: number, roles: boolean, fail: AnalysisErrorCode | null, startedAgo: number) => {
    const docId = `doc_${id}`;
    const anId = `an_${id}`;
    db.projects[id] = {
      projectId: id, name, siteKey: site, revision: rev, floor, scope, unit: 'mm · 1:100', aiEnabled: true,
      drawing: { documentId: docId, fileName: drawing, sizeBytes: size, role: 'DRAWING', objectKey: `mock/${id}/${drawing}` },
      documents: [], latestAnalysisId: anId, state: 'REVIEW', stageLabel: '', updatedAt: iso(ago), isDemo: true,
    };
    db.analyses[anId] = {
      analysisId: anId, projectId: id, requestId: `req_seed_${id}`, drawingName: drawing, drawingSize: size,
      layerRoles: roles ? {} : null, fail, startedAt: now - startedAgo, items: null, reviewVersion: 1,
    };
  };
  mk('p_a', 'A동 냉매배관 평면도', 'SAMPLE-A', 'A', '3F', '설치', BIG_DRAWING, 2.1e6, 6e5, true, null, 6e5);
  mk('p_sample_b', 'B동 공조 교체 (OAC-5-1)', 'SAMPLE-002', 'B', '5F', '설치', SAMPLE_DRAWING, 4.8e6, 3 * 36e5, true, null, 3 * 36e5);
  mk('p_done', 'C동 3층 냉난방 신설', 'SAMPLE-003', 'C', '3F', '설치', 'SAMPLE_3F_C.dwg', 3.9e6, 2 * 864e5, true, null, 2 * 864e5);
  mk('p_b', 'B동 설비도면 재등록', 'SAMPLE-B', 'C', '', '설치', 'B동_설비도면_C.dwg', 5.2e6, 3 * 864e5, false, 'DWG_CONVERSION_FAILED', 3 * 864e5);
  mk('p_c', 'C동 교체 공사 (철거)', 'SAMPLE-C', 'A', '2F', '철거', 'C동_교체_A.dwg', 3.3e6, 5 * 864e5, false, null, 5 * 864e5);
  // 완료된 작업: 모든 항목 확정 + SHD 저장
  const done = db.analyses.an_p_done;
  const plan = buildPlan(done.drawingName, done.drawingSize, {});
  done.items = plan.items.map((i) => ({
    ...i, status: 'CONFIRMED', holdCode: null, holdReason: '', source: 'CAD', check: undefined, adoptedLengthM: i.planLengthM,
    history: [...i.history, { who: '현장 담당', what: '확정 · v4', at: '2일 전' }],
  }));
  done.reviewVersion = 4;
  done.valuesConfirmed = true;
  db.exports.ex_p_done = {
    exportId: 'ex_p_done', analysisId: done.analysisId, systemId: 'SYS-1', format: 'SHD', reviewVersion: 4, targetVersion: '1.9.14.0',
    downloadUrl: null, downloadedAt: iso(2 * 864e5), latsCheck: { status: 'UNVERIFIED' }, isDemo: true, createdAt: iso(2 * 864e5), startedAt: now - 2 * 864e5, sha: hex('ex_p_done'),
  };
  return db;
}

function load(): DB {
  const db = store().get();
  if (db && db.v === 3) {
    const example = db.exports.ex_p_done;
    if (example && example.downloadedAt === undefined) {
      example.downloadedAt = example.createdAt;
      store().set(db);
    }
    return db;
  }
  const fresh = seedDb();
  store().set(fresh);
  return fresh;
}
const save = (db: DB) => store().set(db);
const latency = () => sleep(120 + Math.random() * 180);

/** 계통별 구간 행 · 노드. A동 도면은 계통이 둘(SYS-1, SYS-2), 그 밖은 하나 */
function systemsOf(sa: StoredAnalysis, plan: ReturnType<typeof buildPlan>) {
  const one = { key: 'SYS-1', name: plan.systemName, nodes: plan.nodes, items: sa.items ?? plan.items };
  if (sa.drawingName !== BIG_DRAWING) return [one];
  const b = secondSystem();
  return [one, { key: 'SYS-2', name: b.name, nodes: b.nodes, items: sa.items2 ?? b.items }];
}
/** 값 항목 전부(계통 모두 + 도면 단위). 저장한 것이 있으면 그것 */
function valuesOf(sa: StoredAnalysis, systems: ReturnType<typeof systemsOf>): ValueItem[] {
  if (sa.values) return sa.values;
  const confirmed = !!sa.valuesConfirmed;
  return [unitItem(sa.unit, confirmed), ...systems.flatMap((s) => defaultValues(s.key, s.nodes, s.items, confirmed)), ...comparisonItems()];
}
const unconfirmed = (rows: ReviewItem[], values: ValueItem[], key: string) =>
  rows.filter((i) => i.shdRequired && i.status !== 'CONFIRMED').length
  + values.filter((v) => (v.systemKey === key || v.systemKey === null) && v.shdRequired && v.status !== 'CONFIRMED').length;

function materialize(sa: StoredAnalysis, systemKey?: string | null): Analysis {
  const el = Date.now() - sa.startedAt;
  const plan = buildPlan(sa.drawingName, sa.drawingSize, sa.layerRoles ?? undefined);
  const base: Analysis = {
    analysisId: sa.analysisId, projectId: sa.projectId, requestId: sa.requestId, state: 'QUEUED', stage: 'UPLOADED', errorCode: null, attemptNo: 1, maxAttempts: 3,
    layers: [], layerRolesApplied: !!sa.layerRoles, systems: [], nodes: [], reviewItems: [], reviewVersion: sa.reviewVersion,
    compareVersion: sa.reviewVersion, reference: null, isDemo: true,
    input: {
      floorCount: sa.floorCount ?? null, floorHeightM: sa.floorHeightM ?? null,
      floorHeights: sa.floorHeights ?? null,
      branchHeightM: sa.branchHeightM ?? null, indoorHeightM: sa.indoorHeightM ?? null,
      drawingId: sa.drawingId, documentIds: sa.documentIds ?? [], scope: sa.scope ?? { building: null, floors: [] }, unit: sa.unit ?? null, scale: sa.scale ?? 100,
      pipingMode: sa.pipingMode ?? 'NEW_ROUTE', layerRoles: sa.layerRoles && Object.keys(sa.layerRoles).length ? sa.layerRoles : null, topologyHints: sa.topologyHints ?? null,
    },
    // Mock 제안: 서버처럼 도면 글자에서 찾은 층 표기를 지하 · 지상 · 옥상 순서로 잇고 지상 층만 센다
    suggestedInputs: { floorCount: { value: 3, evidenceText: '1층, 2층, 3층, 지붕층', sourceRefId: null } }, createdAt: new Date(sa.startedAt).toISOString(),
  };
  if (el < T.queued) return base;
  if (el < T.convert) return { ...base, state: 'RUNNING', stage: 'CONVERTING' };
  if (sa.fail) return { ...base, state: 'FAILED', stage: 'CONVERTING', errorCode: sa.fail };
  if (el < T.extract) return { ...base, state: 'RUNNING', stage: 'EXTRACTING' };
  if (!sa.layerRoles) return { ...base, state: 'REVIEW', stage: 'LAYER_ROLES', layers: sa.aiEnabled ? withAiCandidates(plan.layers) : plan.layers };
  // 표기 방식이 다른 도면처럼: 계통이 그려진 레이어(M-REF-PIPE)를 냉매 배관으로 두지 않으면 계통을 찾지 못한다
  if (!plan.layers.some((l) => l.name === 'M-REF-PIPE' && l.role === 'REFRIGERANT_PIPE')) {
    return { ...base, state: 'REVIEW', stage: 'SYSTEM_REVIEW', layers: plan.layers };
  }
  // 실제 서버처럼 고른 계통(없거나 모르는 값이면 첫 계통)의 행 · 노드 · 값 항목만 준다. 계통 요약은 모두
  const all = systemsOf(sa, plan);
  const values = valuesOf(sa, all);
  const cur = all.find((s) => s.key === systemKey) ?? all[0];
  return {
    ...base, state: 'REVIEW', stage: 'SYSTEM_REVIEW', layers: plan.layers, nodes: cur.nodes, reference: cur.key === 'SYS-1' ? plan.reference : null,
    hasBackground: true, viewFit: MOCK_VIEW_FIT,
    reviewItems: cur.items.map((r) => ({ ...r, elementId: r.elementId ?? r.itemId })),
    systemKey: cur.key,
    valueItems: values.filter((v) => v.systemKey === cur.key || v.systemKey === null),
    systems: all.map((s) => ({
      systemId: s.key, name: s.name, segmentCount: s.items.length, indoorCount: s.nodes.filter((n) => n.kind === 'IDU').length,
      shdRequiredUnconfirmedCount: unconfirmed(s.items, values, s.key),
    })),
  };
}

/** AI 후보가 샘플 레이어의 기본 역할과 다른 경우: 검사에 걸린 후보(HELD), 판단 재료가 없던 레이어(UNSURE) */
const MOCK_AI_OVERRIDE: Record<string, Pick<LayerAiCandidate, 'role' | 'status' | 'reason' | 'holdCode' | 'disagreedRoles'>> = {
  // 두 AI가 서로 확인한다(2026-12-07 요청 초안): 답이 다르면 HELD · AI_DISAGREE와 두 답, 한 AI만 답하면 AI_NO_RESPONSE
  'M-PIPE-TXT': { role: 'UNKNOWN', status: 'HELD', holdCode: 'AI_DISAGREE', disagreedRoles: ['PIPE_TAG', 'ANNOTATION'], reason: '관경을 가리키는 번호로 봄' },
  'E-TAG2': { role: 'UNKNOWN', status: 'HELD', holdCode: 'AI_DISAGREE', disagreedRoles: ['UNIT_LABEL'], reason: '장비 태그 모양의 글자' },
  'C-NOTE': { role: 'UNKNOWN', status: 'HELD', holdCode: 'AI_NO_RESPONSE', disagreedRoles: null, reason: null },
  // 화면이 모르는 새 보류 코드도 "확인 필요"로 보여야 한다
  'Q-NEW': { role: 'UNKNOWN', status: 'HELD', holdCode: 'AI_SOMETHING_NEW', disagreedRoles: null, reason: '검사 기준이 새로 생김' },
  '0': { role: 'UNKNOWN', status: 'UNSURE', holdCode: null, reason: '이름이 숫자이고 뜻을 알 만한 글자가 없음' },
};

/**
 * 실제 서버처럼 AI를 켠 작업의 첫 분석은 role이 null이고, 개체가 있는 레이어에는 모두 L1 후보(aiCandidate)가 붙는다.
 * 해당 없음(UNKNOWN) 후보와 개체가 없는 레이어(후보 없음)도 하나씩 더한다
 */
function withAiCandidates(layers: Analysis['layers']): Analysis['layers'] {
  const extra: Analysis['layers'] = [
    { name: 'X-OLD-REF', entityCount: 12, textSample: '', role: 'UNKNOWN', previewColor: '#9ca3af', aiCandidate: null },
    { name: 'E-TAG2', entityCount: 9, textSample: 'OAC', role: 'UNKNOWN', previewColor: '#9ca3af', aiCandidate: null },
    { name: 'C-NOTE', entityCount: 5, textSample: '', role: 'UNKNOWN', previewColor: '#9ca3af', aiCandidate: null },
    { name: 'Q-NEW', entityCount: 4, textSample: '', role: 'UNKNOWN', previewColor: '#9ca3af', aiCandidate: null },
    { name: 'DEFPOINTS', entityCount: 0, textSample: '', role: null, previewColor: '#9ca3af', aiCandidate: null },
  ];
  return [...layers, ...extra].map((l) => {
    if (l.entityCount === 0) return { ...l, role: null, aiCandidate: null };
    const role = l.role ?? 'UNKNOWN';
    const evidence = l.textSample && l.textSample !== '—' ? [l.textSample] : [];
    const reason = role === 'UNKNOWN' ? '계통과 관계없는 외부 참조 흔적으로 봄' : `이름 ${l.name}와 개체 ${l.entityCount}개로 ${LAYER_ROLE_LABEL[role]}(으)로 봄`;
    const ai: LayerAiCandidate = { evidenceSamples: evidence, ...(MOCK_AI_OVERRIDE[l.name] ?? { role, status: 'SURE', reason, holdCode: null }) };
    if (ai.status === 'HELD') ai.evidenceSamples = [];
    return { ...l, role: null, aiCandidate: ai };
  });
}

function summarize(db: DB, p: Project): Project {
  const sa = p.latestAnalysisId ? db.analyses[p.latestAnalysisId] : null;
  if (!sa) return { ...p, state: 'DRAFT', stageLabel: p.drawing ? '도면 등록 · 판독 전' : '작성 중' };
  const a = materialize(sa);
  const label = a.state === 'QUEUED' ? '대기열' : a.state === 'RUNNING' ? (a.stage === 'CONVERTING' ? '판독 중 · DWG 변환' : '판독 중 · 레이어 추출')
    : a.state === 'FAILED' ? failureShort(a.errorCode) : a.stage === 'LAYER_ROLES' ? '역할 지정 대기' : '검토 대기';
  const shdSaved = Object.values(db.exports).some((e) => e.analysisId === sa.analysisId && e.format === 'SHD');
  const summary = a.stage === 'SYSTEM_REVIEW' ? summarizeAnalysis(a, shdSaved) : undefined;
  const latestExports = Object.values(db.exports).filter(e => e.analysisId === sa.analysisId)
    .sort((x, y) => y.startedAt - x.startedAt)
    .map(e => ({ ...e, current: e.reviewVersion === a.reviewVersion,
      state: (Date.now() - e.startedAt >= EXPORT_READY_MS ? 'READY' : 'RUNNING') as ExportJob['state'] }));
  const outputs = latestExports.filter(e => e.format === 'SHD' && e.current && e.state === 'READY');
  const ready = new Set(outputs.map(e => e.systemId));
  const downloaded = new Set(outputs.filter(e => e.downloadedAt).map(e => e.systemId));
  const shdProgress = summary ? {
    targetSystems: a.systems.length, readySystems: ready.size, downloadedSystems: downloaded.size,
    draftDownloadedSystems: 0, unconnectedSystems: 0, excludedFragments: 0,
  } : null;
  return { ...p, state: a.state, errorCode: a.errorCode, stageLabel: label, summary, shdProgress, latestExports };
}

const hex = (seedText: string) => {
  const r = seeded(seedText);
  return Array.from({ length: 64 }, () => Math.floor(r() * 16).toString(16)).join('');
};

export class MockApiAdapter implements ApiAdapter {
  readonly mode = 'mock' as const;
  /** 시연 옵션: 다음 판독을 DWG 변환 실패로 */
  failNext = false;
  /** 시연 옵션: 다음 A05 저장에서 409 */
  conflictNext = false;

  async listProjects() {
    await latency();
    const db = load();
    return Object.values(db.projects).map((p) => summarize(db, p)).sort((a, b) => b.updatedAt.localeCompare(a.updatedAt));
  }
  async getProject(projectId: string) {
    await latency();
    const db = load();
    const p = db.projects[projectId];
    if (!p) throw new ApiError(404, 'NOT_FOUND', '작업을 찾을 수 없습니다.');
    return summarize(db, p);
  }
  /** Mock 전용: 지운 예시 작업(처음 넣어 둔 작업) 목록. 실제 서버에는 없는 기능이다 */
  missingSeedProjects(): { projectId: string; name: string }[] {
    const db = load();
    return Object.values(seedDb().projects).filter((p) => !db.projects[p.projectId]).map((p) => ({ projectId: p.projectId, name: p.name }));
  }
  /** Mock 전용: 지운 예시 작업을 처음 상태(분석 · 출력 포함)로 다시 넣는다 */
  async restoreSeedProjects(ids: string[]) {
    await latency();
    const db = load();
    const seed = seedDb();
    for (const id of ids) {
      if (db.projects[id] || !seed.projects[id]) continue;
      db.projects[id] = seed.projects[id];
      for (const an of Object.values(seed.analyses).filter((x) => x.projectId === id)) {
        db.analyses[an.analysisId] = an;
        for (const ex of Object.values(seed.exports).filter((x) => x.analysisId === an.analysisId)) db.exports[ex.exportId] = ex;
      }
    }
    save(db);
  }
  /** A16. 실제 API처럼 분석이나 출력이 진행 중이면 409, 없으면 404 */
  async deleteProject(projectId: string) {
    await latency();
    const db = load();
    const p = db.projects[projectId];
    if (!p) throw new ApiError(404, 'NOT_FOUND', '작업을 찾을 수 없습니다.');
    const analysisIds = new Set(Object.values(db.analyses).filter((a) => a.projectId === projectId).map((a) => a.analysisId));
    const exportIds = new Set(Object.values(db.exports).filter((e) => analysisIds.has(e.analysisId)).map((e) => e.exportId));
    const busy = [...analysisIds].some((id) => ['QUEUED', 'RUNNING'].includes(materialize(db.analyses[id]).state))
      || [...exportIds].some((id) => Date.now() - db.exports[id].startedAt < EXPORT_READY_MS);
    if (busy) throw new ApiError(409, 'PROJECT_BUSY', '분석이나 출력이 진행 중입니다.');
    const objectKeys = new Set([p.drawing, ...p.documents].flatMap((d) => (d ? [d.objectKey] : [])));
    delete db.projects[projectId];
    for (const id of analysisIds) delete db.analyses[id];
    for (const id of exportIds) delete db.exports[id];
    for (const key of objectKeys) delete db.files[key];
    for (const [requestId, id] of Object.entries(db.requests)) if (analysisIds.has(id) || exportIds.has(id) || id === projectId) delete db.requests[requestId];
    save(db);
  }
  async createProject(body: CreateProjectBody) {
    await latency();
    if (!body.name.trim()) throw new ApiError(400, 'NAME_REQUIRED', '작업명을 입력해 주세요.');
    const db = load();
    const id = newId('p');
    db.projects[id] = {
      projectId: id, name: body.name.trim(), siteKey: body.siteKey ?? '', revision: '', floor: '', scope: '설치', unit: 'mm · 1:100',
      aiEnabled: body.aiEnabled, drawing: null, documents: [], latestAnalysisId: null, state: 'DRAFT', stageLabel: '작성 중',
      updatedAt: new Date().toISOString(), isDemo: true,
    };
    save(db);
    return db.projects[id];
  }
  async updateProject(projectId: string, patch: Partial<Project>) {
    await latency();
    const db = load();
    const p = db.projects[projectId];
    if (!p) throw new ApiError(404, 'NOT_FOUND', '작업을 찾을 수 없습니다.');
    db.projects[projectId] = { ...p, ...patch, projectId, updatedAt: new Date().toISOString() };
    save(db);
    return summarize(db, db.projects[projectId]);
  }
  /** A02A. 실제 API(PR 9)처럼 fileSize 1~50 MiB, 역할별 확장자, Content-Type 하나짜리 headers */
  async requestUpload(projectId: string, body: UploadRequestBody): Promise<UploadTicket> {
    await latency();
    const db = load();
    if (!db.projects[projectId]) throw new ApiError(404, 'NOT_FOUND', '작업을 찾을 수 없습니다.');
    if (!Number.isInteger(body.fileSize) || body.fileSize < 1 || body.fileSize > MAX_UPLOAD_BYTES)
      throw fieldError('fileSize', '파일 크기는 1바이트 이상 50 MiB 이하여야 합니다.');
    const ext = extOf(body.fileName);
    if (!ROLE_EXTENSIONS[body.role]?.includes(ext))
      throw new ApiError(415, 'UNSUPPORTED_MEDIA_TYPE', '이 문서 종류에 쓸 수 없는 파일 형식입니다.');
    const objectKey = `projects/${projectId}/uploads/${newId('up')}.${ext}`;
    db.files[objectKey] = { fileName: body.fileName, sizeBytes: body.fileSize, projectId, uploaded: false };
    save(db);
    return {
      objectKey, method: 'PUT', uploadUrl: `mock://s3/${objectKey}`,
      headers: { 'Content-Type': contentTypeFor(body.fileName) }, expiresAt: new Date(Date.now() + 15 * 60_000).toISOString(),
    };
  }
  /** 서명 PUT. 크기가 fileSize와 1바이트라도 다르거나 Content-Type이 빠지면 S3처럼 403 */
  async putFile(ticket: UploadTicket, file: File, onProgress: (pct: number) => void, signal?: AbortSignal) {
    for (let p = 0; p < 100; ) {
      await sleep(160, signal);
      p = Math.min(100, p + 18 + Math.round(Math.random() * 14));
      onProgress(p);
    }
    const db = load();
    const pending = db.files[ticket.objectKey];
    if (!pending || pending.sizeBytes !== file.size || !ticket.headers?.['Content-Type'])
      throw new ApiError(403, 'UPLOAD_FAILED', '파일이 올라가지 않았습니다. 다시 올려 주세요.');
    pending.uploaded = true;
    save(db);
  }
  /** A02. 올렸는지 확인하고, 같은 requestId는 같은 본문이면 같은 문서 · 다른 본문이면 409 */
  async registerDocument(projectId: string, body: RegisterDocumentBody): Promise<DocumentCreated> {
    await latency();
    const db = load();
    const p = db.projects[projectId];
    if (!p) throw new ApiError(404, 'NOT_FOUND', '작업을 찾을 수 없습니다.');
    const requests = (db.documentRequests ??= {});
    const sent = JSON.stringify({ ...body, requestId: undefined });
    const dupe = requests[body.requestId];
    if (dupe) {
      if (dupe.body !== sent) throw new ApiError(409, 'IDEMPOTENCY_CONFLICT', '같은 요청 ID로 다른 내용을 보냈습니다.');
      return { documentId: dupe.documentId };
    }
    // 서버와 같은 순서: 415 → 키 확장자 → 업로드 확인. 키 문제는 모두 objectKey 필드로 답한다
    if (!ROLE_EXTENSIONS[body.role]?.includes(extOf(body.fileName)))
      throw new ApiError(415, 'UNSUPPORTED_MEDIA_TYPE', '이 문서 종류에 쓸 수 없는 파일 형식입니다.');
    if (extOf(body.objectKey) !== extOf(body.fileName)) throw fieldError('objectKey', '올린 파일의 키가 이 문서와 맞지 않습니다.');
    const file = db.files[body.objectKey];
    if (!file?.uploaded || file.projectId !== projectId || file.sizeBytes < 1 || file.sizeBytes > MAX_UPLOAD_BYTES)
      throw fieldError('objectKey', '올린 파일을 찾을 수 없습니다.');
    const doc: DocumentMeta = { documentId: newId('doc'), fileName: body.fileName, sizeBytes: file.sizeBytes, role: body.role, objectKey: body.objectKey, scope: body.scope };
    if (body.role === 'DRAWING') p.drawing = doc;
    else p.documents = [...p.documents, doc];
    p.updatedAt = new Date().toISOString();
    requests[body.requestId] = { body: sent, documentId: doc.documentId };
    save(db);
    return { documentId: doc.documentId };
  }
  /** A02B. 서버처럼 분석에 쓴 도면과, 실패하지 않은 분석에 넣은 문서는 409 */
  async deleteDocument(projectId: string, documentId: string) {
    await latency();
    const db = load();
    const p = db.projects[projectId];
    const doc = p && [p.drawing, ...p.documents].find((d) => d?.documentId === documentId);
    if (!doc) throw new ApiError(404, 'NOT_FOUND', '문서를 찾을 수 없습니다.');
    const used = Object.values(db.analyses).some((a) => a.projectId === projectId
      && ((a.drawingId ?? `doc_${projectId}`) === documentId || (a.documentIds?.includes(documentId) && materialize(a).state !== 'FAILED')));
    if (used) throw new ApiError(409, 'DOCUMENT_IN_USE', '이미 판독에 쓴 파일이라 지울 수 없습니다.');
    if (p.drawing?.documentId === documentId) p.drawing = null;
    p.documents = p.documents.filter((d) => d.documentId !== documentId);
    delete db.files[doc.objectKey];
    p.updatedAt = new Date().toISOString();
    save(db);
  }
  async startAnalysis(projectId: string, body: StartAnalysisBody) {
    await latency();
    const db = load();
    const p = db.projects[projectId];
    if (!p) throw new ApiError(404, 'NOT_FOUND', '작업을 찾을 수 없습니다.');
    if (!p.drawing || p.drawing.documentId !== body.drawingId) throw new ApiError(400, 'USER_FILE_REQUIRED', '설비 도면(DWG/DXF)을 먼저 등록해 주세요.');
    const dupe = db.requests[body.requestId];
    if (dupe) return { analysisId: dupe };
    const id = newId('an');
    const fail: AnalysisErrorCode | null = this.failNext || /fail|실패/i.test(p.drawing.fileName) ? 'DWG_CONVERSION_FAILED' : null;
    this.failNext = false;
    db.analyses[id] = {
      analysisId: id, projectId, requestId: body.requestId, drawingName: p.drawing.fileName, drawingSize: p.drawing.sizeBytes,
      layerRoles: body.layerRoles ?? null, fail, aiEnabled: p.aiEnabled,
      floorCount: body.floorCount ?? null, floorHeightM: body.floorHeightM ?? null,
      floorHeights: body.floorHeights ?? null,
      branchHeightM: body.branchHeightM ?? null, indoorHeightM: body.indoorHeightM ?? null,
      drawingId: body.drawingId, documentIds: body.documentIds, scope: body.scope ?? null, unit: body.unit ?? null, scale: body.scale ?? null, pipingMode: body.pipingMode ?? null,
      topologyHints: body.topologyHints ?? null,
      // 배관 잇기를 적용하면 서버처럼 DWG 변환부터 다시 하므로 처음부터 시작한다
      startedAt: Date.now() - (body.layerRoles && !body.topologyHints ? T.extract - 1500 : 0), items: null, reviewVersion: 1,
    };
    p.latestAnalysisId = id;
    p.updatedAt = new Date().toISOString();
    db.requests[body.requestId] = id;
    save(db);
    return { analysisId: id };
  }
  /** 배관 잇기(초안 API). 역할을 확정한 분석만. 예시 도면은 완성된 계통 하나, 그 밖의 도면은 끊긴 배관 묶음 */
  async getTopology(analysisId: string): Promise<Topology | null> {
    await latency();
    const sa = load().analyses[analysisId];
    if (!sa) throw new ApiError(404, 'NOT_FOUND', '분석을 찾을 수 없습니다.');
    const a = materialize(sa);
    if (a.state !== 'REVIEW' || a.stage === 'LAYER_ROLES') throw new ApiError(409, 'NOT_READY', '레이어 역할을 확정한 분석이 끝난 뒤에 볼 수 있습니다.');
    return COMPLETE_DRAWINGS.includes(sa.drawingName) ? completeTopology() : brokenTopology(sa.topologyHints);
  }
  async getAnalysis(analysisId: string, signal?: AbortSignal, systemKey?: string | null) {
    await sleep(100 + Math.random() * 120, signal);
    const sa = load().analyses[analysisId];
    if (!sa) throw new ApiError(404, 'NOT_FOUND', '분석을 찾을 수 없습니다.');
    return materialize(sa, systemKey);
  }
  /** A04A. 실제 서버처럼 계통 검토 단계가 아니면 409 대신 null(배경 없이 그린다) */
  async getBackground(analysisId: string, signal?: AbortSignal): Promise<PreviewBackground | null> {
    await sleep(150 + Math.random() * 200, signal);
    const sa = load().analyses[analysisId];
    if (!sa) return null;
    const a = materialize(sa);
    if (a.state !== 'REVIEW' || !a.hasBackground) return null;
    return mockBackground(sa.drawingName === SAMPLE_DRAWING);
  }
  async listModels(): Promise<CatalogModel[]> {
    await latency();
    return MOCK_MODELS;
  }
  /** A05. 실제 서버처럼 응답은 새 reviewVersion뿐이다. 두 계통의 행과 값 항목 어디에 있든 itemId로 찾아 바꾼다 */
  async saveReviews(analysisId: string, body: ReviewPatchBody): Promise<ReviewSaved> {
    await latency();
    const db = load();
    const sa = db.analyses[analysisId];
    if (!sa) throw new ApiError(404, 'NOT_FOUND', '분석을 찾을 수 없습니다.');
    const current = materialize(sa);
    if (current.stage !== 'SYSTEM_REVIEW') throw new ApiError(422, 'NOT_REVIEWABLE', '계통 분석이 끝난 뒤 검토할 수 있습니다.');
    if (this.conflictNext) {
      // 다른 담당자가 먼저 저장한 상황을 만듭니다.
      this.conflictNext = false;
      sa.items = current.reviewItems.map((it) => (it.itemId === body.items[0]?.itemId ? { ...it, history: [...it.history, { who: '검토 담당', what: `메모 추가 · v${sa.reviewVersion + 1}`, at: nowLabel() }] } : it));
      sa.reviewVersion += 1;
      save(db);
      throw new ApiError(409, 'REVIEW_VERSION_CONFLICT', '다른 담당자가 먼저 저장했습니다.', { latest: materialize(sa) });
    }
    if (body.reviewVersion !== sa.reviewVersion) throw new ApiError(409, 'REVIEW_VERSION_CONFLICT', '검토 버전이 최신이 아닙니다.', { latest: current });
    const next = sa.reviewVersion + 1;
    const at = nowLabel();
    const applyRows = (rows: ReviewItem[]) => rows.map((it) => {
      const ops = body.items.filter((o) => o.itemId === it.itemId);
      let n = { ...it, history: [...it.history] };
      for (const o of ops) {
        if (o.action === 'CONFIRM') {
          if (n.status === 'HELD' && n.verticalLengthM == null && n.adoptedLengthM == null) throw new ApiError(422, 'EVIDENCE_REQUIRED', `${n.itemId}: 근거 없이 확정할 수 없습니다.`);
          n = { ...n, status: 'CONFIRMED', adoptedLengthM: n.adoptedLengthM ?? n.planLengthM };
          n.history.push({ who: body.actor, what: `확정 · v${next}${o.reason ? ` · ${o.reason}` : ''}`, at });
        } else if (o.action === 'HOLD') {
          n = { ...n, status: 'HELD', holdReason: o.reason ?? n.holdReason ?? '근거 부족', holdNote: o.evidence ?? n.holdNote };
          n.history.push({ who: body.actor, what: `보류 · ${n.holdReason}`, at });
        } else if (o.action === 'EDIT') {
          const v = o.value ?? 0;
          if (!o.diameter && (o.value == null || !Number.isFinite(v) || (o.valueKind !== 'VERTICAL' && v <= 0))) {
            throw new ApiError(400, 'INVALID_VALUE', '길이 또는 고저차를 올바르게 입력해 주세요.');
          }
          if (!o.reason?.trim()) throw new ApiError(400, 'REASON_REQUIRED', '수정 근거를 입력해 주세요.');
          n = o.diameter ? { ...n, diameterMm: o.diameter }
            : o.valueKind === 'VERTICAL' ? { ...n, verticalLengthM: v, lengthType: '수직 보정값' } : { ...n, adoptedLengthM: v };
          // 사람이 값을 넣었으므로 보류 · AI 추천 · 오차 표시는 풀린다 (확정은 따로 누른다)
          if (n.status === 'HELD') n = { ...n, status: 'PENDING', holdCode: null, holdReason: '' };
          n = { ...n, source: 'MANUAL', check: undefined };
          if (o.diameter && n.verticalLengthM == null && n.adoptedLengthM == null) n = { ...n, adoptedLengthM: n.planLengthM };
          const what = o.diameter ? `관경 Ø${o.diameter}` : `${o.valueKind === 'VERTICAL' ? '수직 보정값' : '채택값'} ${v.toFixed(2)} m`;
          n.history.push({ who: body.actor, what: `수정 · ${what} · ${o.evidence ?? ''} · “${o.reason}”`, at });
        }
        n.updatedBy = body.actor;
        n.updatedAt = at;
      }
      return n;
    });
    const plan = buildPlan(sa.drawingName, sa.drawingSize, sa.layerRoles ?? undefined);
    const all = systemsOf(sa, plan);
    sa.items = applyRows(all[0].items);
    if (all[1]) sa.items2 = applyRows(all[1].items);
    // 값 항목(장비 · 고저차 · 관경 · 단위): 값 전체(full)로 바꾸고 확정 · 보류한다
    sa.values = valuesOf(sa, all).map((v) => {
      let n = { ...v };
      for (const o of body.items.filter((x) => x.itemId === v.itemId)) {
        if (o.full && o.full.valueType !== v.valueType) throw new ApiError(400, 'VALUE_TYPE_MISMATCH', '값 종류가 원래 항목과 다릅니다.');
        if (o.action === 'HOLD') n = { ...n, status: 'HELD', holdCode: 'USER_HELD', holdReason: o.reason || '현장 확인 필요' };
        else if (o.action === 'EDIT') n = { ...n, adopted: o.full ?? n.adopted, status: 'PENDING', holdCode: null, holdReason: '' };
        else n = { ...n, adopted: o.full ?? n.adopted ?? n.original, status: 'CONFIRMED', holdCode: null, holdReason: '' };
        n = { ...n, lastBy: body.actor, lastAt: at, lastReason: o.reason || '확인' };
      }
      return n;
    });
    sa.reviewVersion = next;
    db.projects[sa.projectId].updatedAt = new Date().toISOString();
    save(db);
    return { reviewVersion: next };
  }
  async createExport(analysisId: string, body: CreateExportBody) {
    await latency();
    const db = load();
    const sa = db.analyses[analysisId];
    if (!sa) throw new ApiError(404, 'NOT_FOUND', '분석을 찾을 수 없습니다.');
    if (body.format === 'CSV' || body.format === 'PDF') throw new ApiError(400, 'FORMAT_NOT_READY', `${body.format} 출력은 아직 준비 중입니다 (P1 · P2).`);
    if (!body.targetVersion.trim()) throw new ApiError(400, 'TARGET_VERSION_REQUIRED', 'targetVersion이 필요합니다.');
    const a = materialize(sa, body.systemKey);
    const missing: MissingRequiredItem[] = [...(a.valueItems ?? []).filter((v) => v.shdRequired && v.status !== 'CONFIRMED')
      .map((v) => ({ itemId: v.itemId, status: v.status, reason: v.holdReason || '확인 필요' }))];
    missing.push(...a.reviewItems
      .filter((i) => i.systemId === body.systemKey && i.shdRequired && i.status !== 'CONFIRMED')
      .map((i) => ({ itemId: i.itemId, status: i.status, reason: i.holdReason || '확인 필요' })));
    if (missing.length) throw new ApiError(422, 'SHD_REQUIRED_UNCONFIRMED', `미확정 필수 항목 ${missing.length}개`, { missing });
    // 실제 서버처럼 확정한 장비 모델이 목록(A17)에 없거나 종류가 다르면 422 SHD_MODEL_UNSUPPORTED
    const drafts: MissingRequiredItem[] = [];
    const unsupported = (a.valueItems ?? []).filter((v) => {
      if (v.valueType !== 'EQUIPMENT' || v.status !== 'CONFIRMED') return false;
      const val = (v.adopted ?? v.original) as { model?: string | null; elementKind?: string } | null;
      const hit = MOCK_MODELS.find((m) => m.model === val?.model);
      if (!hit || hit.kind !== val?.elementKind) return true;
      if (hit.shdVerified) return false;
      if (!hit.shdDraft) return true;
      drafts.push({ itemId: v.itemId, status: v.status, reason: '', targetKey: unitKey(v) });
      return false;
    });
    if (unsupported.length) throw new ApiError(422, 'SHD_MODEL_UNSUPPORTED', 'LATS에서 고를 수 없는 장비 모델이 있습니다. 모델 목록에서 다시 골라 확정하세요.', {
      missing: unsupported.map((v) => ({ itemId: v.itemId, status: v.status, reason: '', targetKey: unitKey(v) })),
    });
    if (drafts.length && body.draftAcknowledged !== true) {
      throw new ApiError(422, 'SHD_DRAFT_CONFIRMATION_REQUIRED', '실내기 전력과 전류 확인이 필요합니다.', { missing: drafts });
    }
    const dupe = db.requests[body.requestId];
    if (dupe) return { exportId: dupe };
    const id = newId('ex');
    db.exports[id] = {
      draft: drafts.length > 0, exportId: id, analysisId, systemId: body.systemKey, format: body.format, reviewVersion: body.reviewVersion, targetVersion: body.targetVersion,
      downloadUrl: null, latsCheck: { status: 'UNVERIFIED' }, isDemo: true, createdAt: new Date().toISOString(), startedAt: Date.now(), sha: hex(id),
    };
    db.requests[body.requestId] = id;
    save(db);
    return { exportId: id };
  }
  async getExport(exportId: string, signal?: AbortSignal): Promise<ExportJob> {
    await sleep(100, signal);
    const e = load().exports[exportId];
    if (!e) throw new ApiError(404, 'NOT_FOUND', '출력을 찾을 수 없습니다.');
    const el = Date.now() - e.startedAt;
    const state = el < 900 ? 'QUEUED' : el < EXPORT_READY_MS ? 'RUNNING' : 'READY';
    // 서버와 같은 모양(ExportView, 검증 기록은 latsChecks 목록 · 최근 것이 앞)으로 만들어 실제 모드와 같은 변환을 거친다
    return {
      ...fromExportView({
        exportId: e.exportId, analysisId: e.analysisId, systemKey: e.systemId, format: e.format as Parameters<typeof fromExportView>[0]['format'], reviewVersion: e.reviewVersion,
        draft: !!e.draft, current: e.reviewVersion === load().analyses[e.analysisId]?.reviewVersion, downloadedAt: e.downloadedAt,
        targetVersion: e.targetVersion, state, sha256: state === 'READY' ? e.sha : null, downloadUrl: e.downloadUrl, createdAt: e.createdAt, latsChecks: e.checks ?? [],
      }),
      isDemo: true,
    };
  }
  async getExportFile(): Promise<never> {
    throw new ApiError(501, 'NOT_IN_CONTRACT', '예시 출력은 실제 파일을 생성하지 않습니다.');
  }
  async confirmExportDownload(): Promise<never> {
    throw new ApiError(501, 'NOT_IN_CONTRACT', '예시 출력은 실제 다운로드를 기록하지 않습니다.');
  }
  /** A08. 실제 서버처럼 READY이고 같은 SHA-256인 출력에만 등록하고, 응답은 latsCheckId뿐이다. 기록은 맨 앞(가장 최근)에 쌓는다 */
  async submitLatsCheck(exportId: string, body: LatsCheckBody): Promise<{ latsCheckId: string }> {
    await latency();
    requireVerifier();
    const db = load();
    const e = db.exports[exportId];
    if (!e) throw new ApiError(404, 'NOT_FOUND', '출력을 찾을 수 없습니다.');
    if (Date.now() - e.startedAt < EXPORT_READY_MS || body.sha256 !== e.sha)
      throw new ApiError(409, 'EXPORT_NOT_CHECKABLE', '준비가 끝났고 SHA-256이 같은 출력에만 검증 기록을 등록할 수 있습니다.');
    // 서버(LatsCheckRepository)와 같은 검사: PASS는 네 단계가 모두 PASS, FAIL은 FAIL인 단계가 있을 때만
    const steps = Object.values(body.checks).map((c) => c.result);
    if (body.result === 'PASS' && !steps.every((r) => r === 'PASS')) throw fieldError('result', '네 단계가 모두 통과해야 PASS로 기록할 수 있습니다.');
    if (body.result === 'FAIL' && !steps.includes('FAIL')) throw fieldError('result', '실패한 단계가 있어야 FAIL로 기록할 수 있습니다.');
    if (body.checks.systemCheck.result === 'FAIL' && !body.checks.systemCheck.note?.trim()) throw fieldError('checks.systemCheck.note', 'System Check가 실패면 원인을 적어야 합니다.');
    const latsCheckId = newId('lc');
    const me = mockAccount();
    e.checks = [{
      latsCheckId, appVersion: body.appVersion, sha256: body.sha256, result: body.result, checks: { ...body.checks, extra: {} },
      checkedAt: new Date().toISOString(), checkedBy: { userId: me.userId, displayName: me.displayName } as never, evidenceKey: null,
    }, ...(e.checks ?? [])];
    save(db);
    return { latsCheckId };
  }
  async sendEvent(event: AppEvent) {
    const log = safeStorage<AppEvent[]>('letslats-mock-events', []);
    log.set([...log.get().slice(-199), event]);
  }
}
