import { newRequestId } from '../../lib/util';
import { http, HttpResponse } from 'msw';
import { setupWorker } from 'msw/browser';
import { authHandlers, authProblem, ownsProject, projectOwner } from './authHandlers';
import type { components } from '../generated/openapi';
import { contentTypeFor, extOf, MAX_UPLOAD_BYTES, ROLE_EXTENSIONS } from '../uploadRules';

type S = components['schemas'];
type Upload = { projectId: string; file: S['CreateUploadRequest']; contentType: string; uploaded: boolean };
const projects = new Map<string, string>();
/** A01 aiEnabled로 만든 작업. 첫 판독의 레이어에 L1 후보(aiCandidate)를 붙인다 */
const aiProjects = new Set<string>();
const uploads = new Map<string, Upload>();
const documents = new Map<string, string>();
/** A02 requestId → 보낸 본문 (같은 requestId에 다른 본문이면 409) */
const documentBodies = new Map<string, string>();
type MockAnalysis = { projectId: string; drawingId: string; documentIds: string[]; body: string; started: number; failed: boolean };
const analyses = new Map<string, MockAnalysis>();
const exports = new Map<string, S['ExportView']>();
const systemKey = 'SKELETON-1';
const sample = '/mock/sample-export.txt';

function problem(request: Request, status = 404, detail = '요청한 항목을 찾을 수 없습니다.'): Response {
  return HttpResponse.json<S['Problem']>({
    type: 'about:blank', title: detail, detail, instance: new URL(request.url).pathname,
    status, code: status === 404 ? 'NOT_FOUND' : 'VALIDATION_FAILED',
  }, { status });
}

/** 실제 API의 400 VALIDATION_FAILED · 415 · 409와 같은 모양 */
function fieldProblem(request: Request, field: string, message: string): Response {
  return HttpResponse.json<S['Problem']>({
    type: 'about:blank', title: '입력한 내용을 확인해 주세요.', detail: message, instance: new URL(request.url).pathname,
    status: 400, code: 'VALIDATION_FAILED', errors: [{ field, message }],
  }, { status: 400 });
}
function codeProblem(request: Request, status: number, code: string, detail: string): Response {
  return HttpResponse.json<S['Problem']>({ type: 'about:blank', title: detail, detail, instance: new URL(request.url).pathname, status, code }, { status });
}

export const worker = setupWorker(
  ...authHandlers,
  http.post('/api/projects', async ({ request }) => {
    const body = await request.json() as S['CreateProjectRequest'];
    if (!body.name?.trim()) return problem(request, 400, '작업명을 입력해 주세요.');
    const projectId = newRequestId();
    const owner = await projectOwner();
    if (!owner) return authProblem(401, 'UNAUTHENTICATED');
    projects.set(projectId, owner);
    if (body.aiEnabled) aiProjects.add(projectId);
    return HttpResponse.json<S['ProjectCreated']>({ projectId }, { status: 201 });
  }),
  // A16. 분석이나 출력이 진행 중이면 409 PROJECT_BUSY
  http.delete('/api/projects/:project', async ({ params, request }) => {
    const projectId = String(params.project);
    if (!projects.has(projectId)) return problem(request);
    if (!await ownsProject(projects, projectId)) return authProblem(403, 'FORBIDDEN');
    const owned = [...analyses].filter(([, job]) => job.projectId === projectId).map(([id]) => id);
    const busy = owned.some((id) => Date.now() - analyses.get(id)!.started < 700)
      || [...exports.values()].some((e) => owned.includes(e.analysisId) && Date.now() - Date.parse(e.createdAt) < 700);
    if (busy) return authProblem(409, 'PROJECT_BUSY');
    for (const [id, e] of exports) if (owned.includes(e.analysisId)) exports.delete(id);
    for (const id of owned) analyses.delete(id);
    for (const [id, owner] of documents) if (owner === projectId) documents.delete(id);
    for (const [key, u] of uploads) if (u.projectId === projectId) uploads.delete(key);
    projects.delete(projectId);
    return new HttpResponse(null, { status: 204 });
  }),
  http.post('/api/projects/:project/uploads', async ({ params, request }) => {
    const projectId = String(params.project);
    if (!await ownsProject(projects, projectId)) return authProblem(403, 'FORBIDDEN');
    const file = await request.json() as S['CreateUploadRequest'];
    // PR 9: fileSize 1~50 MiB, 역할별 확장자(BOQ xlsx · pdf, SPEC · NOTICE pdf · hwp · hwpx), Content-Type은 서버가 확장자로 정한다
    if (!Number.isInteger(file.fileSize) || file.fileSize < 1 || file.fileSize > MAX_UPLOAD_BYTES)
      return fieldProblem(request, 'fileSize', '파일 크기는 1바이트 이상 50 MiB 이하여야 합니다.');
    if (!ROLE_EXTENSIONS[file.role]?.includes(extOf(file.fileName)))
      return codeProblem(request, 415, 'UNSUPPORTED_MEDIA_TYPE', '이 문서 종류에 쓸 수 없는 파일 형식입니다.');
    const objectKey = `projects/${projectId}/uploads/${newRequestId()}.${extOf(file.fileName)}`;
    const contentType = contentTypeFor(file.fileName);
    uploads.set(objectKey, { projectId, file, contentType, uploaded: false });
    return HttpResponse.json<S['UploadTicket']>({
      objectKey, method: 'PUT', uploadUrl: new URL('/mock/uploads/' + encodeURIComponent(objectKey), request.url).href,
      headers: { 'Content-Type': contentType }, expiresAt: new Date(Date.now() + 15 * 60_000).toISOString(),
    });
  }),
  http.put('/mock/uploads/:key', async ({ params, request }) => {
    const upload = uploads.get(decodeURIComponent(String(params.key)));
    if (!upload) return problem(request);
    // S3처럼 서명한 헤더가 다르거나 크기가 1바이트라도 다르면 403.
    // 시험용: sessionStorage에 letslats-mock-fail-upload가 있으면 한 번 실패한다(다시 올리기 흐름 확인)
    // 시험용: letslats-mock-hold-upload가 있는 동안 PUT을 붙잡아 둔다(문서가 올라가는 중에 판독을 막는지 확인)
    while (sessionStorage.getItem('letslats-mock-hold-upload') === '1') await new Promise((resolve) => setTimeout(resolve, 100));
    const failOnce = sessionStorage.getItem('letslats-mock-fail-upload') === '1';
    if (failOnce) sessionStorage.removeItem('letslats-mock-fail-upload');
    if (failOnce || request.headers.get('Content-Type') !== upload.contentType ||
        (await request.arrayBuffer()).byteLength !== upload.file.fileSize)
      return new HttpResponse('SignatureDoesNotMatch', { status: 403 });
    upload.uploaded = true;
    return new HttpResponse(null, { status: 200 });
  }),
  http.post('/api/projects/:project/documents', async ({ params, request }) => {
    const body = await request.json() as S['CreateDocumentRequest'];
    const projectId = String(params.project);
    if (!projects.has(projectId)) return problem(request);
    if (!await ownsProject(projects, projectId)) return authProblem(403, 'FORBIDDEN');
    const sent = JSON.stringify({ ...body, requestId: undefined });
    const before = documentBodies.get(body.requestId);
    if (before !== undefined) {
      if (before !== sent) return codeProblem(request, 409, 'IDEMPOTENCY_CONFLICT', '같은 요청 ID로 다른 내용을 보냈습니다.');
      return HttpResponse.json<S['DocumentCreated']>({ documentId: body.requestId }, { status: 201 });
    }
    // 서버와 같은 순서: 415 → 키 모양과 확장자 → 업로드 확인. 키 문제는 모두 objectKey 필드로 답한다
    if (!ROLE_EXTENSIONS[body.role]?.includes(extOf(body.fileName)))
      return codeProblem(request, 415, 'UNSUPPORTED_MEDIA_TYPE', '이 문서 종류에 쓸 수 없는 파일 형식입니다.');
    if (!body.objectKey.startsWith(`projects/${projectId}/uploads/`) || extOf(body.objectKey) !== extOf(body.fileName))
      return fieldProblem(request, 'objectKey', '올린 파일의 키가 이 문서와 맞지 않습니다.');
    const upload = uploads.get(body.objectKey);
    if (!upload?.uploaded || upload.projectId !== projectId) return fieldProblem(request, 'objectKey', '올린 파일을 찾을 수 없습니다.');
    const documentId = body.requestId;
    documents.set(documentId, projectId);
    documentBodies.set(body.requestId, sent);
    // 시험용: letslats-mock-lose-register가 있으면 등록은 하고 응답만 한 번 잃어버린다(503)
    if (sessionStorage.getItem('letslats-mock-lose-register') === '1') {
      sessionStorage.removeItem('letslats-mock-lose-register');
      return codeProblem(request, 503, 'SERVICE_UNAVAILABLE', '잠시 후 다시 시도해 주세요.');
    }
    return HttpResponse.json<S['DocumentCreated']>({ documentId }, { status: 201 });
  }),
  // A02B. 서버처럼 분석에 쓴 도면과, 실패하지 않은 분석에 넣은 문서는 409
  http.delete('/api/projects/:project/documents/:id', async ({ params, request }) => {
    const projectId = String(params.project);
    const id = String(params.id);
    if (!projects.has(projectId)) return problem(request);
    if (!await ownsProject(projects, projectId)) return authProblem(403, 'FORBIDDEN');
    if (documents.get(id) !== projectId) return problem(request);
    if ([...analyses.values()].some((a) => a.drawingId === id || (a.documentIds.includes(id) && !a.failed)))
      return codeProblem(request, 409, 'DOCUMENT_IN_USE', '이미 판독에 쓴 파일이라 지울 수 없습니다.');
    documents.delete(id);
    documentBodies.delete(id);
    return new HttpResponse(null, { status: 204 });
  }),
  http.post('/api/projects/:project/analyses', async ({ params, request }) => {
    const body = await request.json() as S['CreateAnalysisRequest'];
    if (documents.get(body.drawingId) !== params.project) return problem(request);
    if (!await ownsProject(projects, String(params.project))) return authProblem(403, 'FORBIDDEN');
    // 서버와 같게: 다른 작업의 문서 ID는 404, 같은 requestId에 다른 본문은 409 IDEMPOTENCY_CONFLICT
    const documentIds = body.documentIds ?? [];
    if (documentIds.some((id) => documents.get(id) !== params.project)) return problem(request);
    const analysisId = body.requestId;
    const sent = JSON.stringify({ ...body, documentIds, requestId: undefined });
    const before = analyses.get(analysisId);
    if (before && before.body !== sent) return codeProblem(request, 409, 'IDEMPOTENCY_CONFLICT', '같은 요청 ID로 다른 내용을 보냈습니다.');
    // 시험용: letslats-mock-fail-analysis가 있으면 이 판독은 한 번 실패한다(다시 요청 흐름 확인)
    const failed = sessionStorage.getItem('letslats-mock-fail-analysis') === '1';
    if (failed) sessionStorage.removeItem('letslats-mock-fail-analysis');
    if (!before)
      analyses.set(analysisId, { projectId: String(params.project), drawingId: body.drawingId, documentIds, body: sent, started: Date.now(), failed });
    return HttpResponse.json<S['AnalysisAccepted']>({ analysisId, state: 'QUEUED' }, { status: 202 });
  }),
  http.get('/api/analyses/:id', async ({ params, request }) => {
    const analysisId = String(params.id);
    const job = analyses.get(analysisId);
    if (!job) return problem(request);
    if (!await ownsProject(projects, job.projectId)) return authProblem(403, 'FORBIDDEN');
    const done = Date.now() - job.started >= 700;
    const review = done && !job.failed;
    return HttpResponse.json<S['AnalysisView']>({
      analysisId, projectId: job.projectId, state: review ? 'REVIEW' : done ? 'FAILED' : 'RUNNING',
      stage: review ? 'LAYER_ROLES' : 'EXTRACTING', reviewVersion: 0, compareVersion: 0,
      attemptNo: 1, maxAttempts: 3, reviewItems: [], ...(done && job.failed ? { errorCode: 'DRAWING_PARSE_FAILED' } : {}),
      input: { drawingId: job.drawingId, documentIds: job.documentIds, scope: {}, pipingMode: 'NEW_ROUTE' },
      layers: review ? [{ name: 'REFRIGERANT', entityCounts: { LINE: 1 }, textSamples: [], role: null,
        aiCandidate: aiProjects.has(job.projectId) ? { role: 'REFRIGERANT_PIPE', evidenceSamples: [] } : null }] : [],
      systems: review ? [{ systemKey, segmentCount: 5, indoorUnitCount: 3, lengthSummaries: [], floorNames: [],
        pendingCount: 0, heldCount: 0, shdRequiredUnconfirmedCount: 0 }] : [],
    });
  }),
  http.post('/api/analyses/:id/exports', async ({ params, request }) => {
    const analysisId = String(params.id);
    const job = analyses.get(analysisId);
    if (!job) return problem(request);
    if (!await ownsProject(projects, job.projectId)) return authProblem(403, 'FORBIDDEN');
    const body = await request.json() as S['ShdExportRequest'];
    if (body.format !== 'SHD' || body.systemKey !== systemKey || body.reviewVersion !== 0)
      return problem(request, 422, '계통과 검토 버전을 확인해 주세요.');
    const exportId = body.requestId;
    if (!exports.has(exportId)) exports.set(exportId, {
      exportId, analysisId, format: body.format, reviewVersion: body.reviewVersion, systemKey,
      targetVersion: body.targetVersion, draft: false, current: true, state: 'QUEUED', createdAt: new Date().toISOString(), latsChecks: [],
    });
    return HttpResponse.json<S['ExportAccepted']>({ exportId, state: 'QUEUED' }, { status: 202 });
  }),
  http.get('/api/exports/:id', async ({ params, request }) => {
    const job = exports.get(String(params.id));
    if (!job) return problem(request);
    if (!await ownsProject(projects, analyses.get(job.analysisId)?.projectId ?? '')) return authProblem(403, 'FORBIDDEN');
    const ready = Date.now() - Date.parse(job.createdAt) >= 700;
    return HttpResponse.json<S['ExportView']>({ ...job, state: ready ? 'READY' : 'RUNNING',
      fileName: ready ? 'mock-export.txt' : null, downloadUrl: ready ? new URL(sample, request.url).href : null });
  }),
);
