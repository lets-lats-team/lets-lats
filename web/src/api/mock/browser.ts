import { newRequestId } from '../../lib/util';
import { http, HttpResponse } from 'msw';
import { setupWorker } from 'msw/browser';
import { authHandlers, authProblem, ownsProject, projectOwner } from './authHandlers';
import type { components } from '../generated/openapi';

type S = components['schemas'];
type Upload = { projectId: string; file: S['CreateUploadRequest']; uploaded: boolean };
const projects = new Map<string, string>();
const uploads = new Map<string, Upload>();
const documents = new Map<string, string>();
const analyses = new Map<string, { projectId: string; drawingId: string; started: number }>();
const exports = new Map<string, S['ExportView']>();
const systemKey = 'SKELETON-1';
const sample = '/mock/sample-export.txt';

function problem(request: Request, status = 404, detail = '요청한 항목을 찾을 수 없습니다.'): Response {
  return HttpResponse.json<S['Problem']>({
    type: 'about:blank', title: detail, detail, instance: new URL(request.url).pathname,
    status, code: status === 404 ? 'NOT_FOUND' : 'VALIDATION_FAILED',
  }, { status });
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
    if (file.role !== 'DRAWING' || !/\.(dwg|dxf)$/i.test(file.fileName) || !(file.fileSize > 0))
      return problem(request, 415, 'DWG 또는 DXF 도면이 필요합니다.');
    const objectKey = newRequestId();
    uploads.set(objectKey, { projectId, file, uploaded: false });
    return HttpResponse.json<S['UploadTicket']>({
      objectKey, method: 'PUT', uploadUrl: new URL('/mock/uploads/' + objectKey, request.url).href,
      headers: { 'Content-Type': file.contentType }, expiresAt: new Date(Date.now() + 600_000).toISOString(),
    });
  }),
  http.put('/mock/uploads/:key', async ({ params, request }) => {
    const upload = uploads.get(String(params.key));
    if (!upload) return problem(request);
    if (request.headers.get('Content-Type') !== upload.file.contentType ||
        (await request.arrayBuffer()).byteLength !== upload.file.fileSize)
      return problem(request, 400, '파일 또는 업로드 헤더를 확인해 주세요.');
    upload.uploaded = true;
    return new HttpResponse(null, { status: 200 });
  }),
  http.post('/api/projects/:project/documents', async ({ params, request }) => {
    const body = await request.json() as S['CreateDocumentRequest'];
    const upload = uploads.get(body.objectKey);
    if (!upload?.uploaded || upload.projectId !== params.project) return problem(request);
    if (!await ownsProject(projects, upload.projectId)) return authProblem(403, 'FORBIDDEN');
    const documentId = body.requestId;
    documents.set(documentId, upload.projectId);
    return HttpResponse.json<S['DocumentCreated']>({ documentId }, { status: 201 });
  }),
  http.post('/api/projects/:project/analyses', async ({ params, request }) => {
    const body = await request.json() as S['CreateAnalysisRequest'];
    if (documents.get(body.drawingId) !== params.project) return problem(request);
    if (!await ownsProject(projects, String(params.project))) return authProblem(403, 'FORBIDDEN');
    const analysisId = body.requestId;
    if (!analyses.has(analysisId))
      analyses.set(analysisId, { projectId: String(params.project), drawingId: body.drawingId, started: Date.now() });
    return HttpResponse.json<S['AnalysisAccepted']>({ analysisId, state: 'QUEUED' }, { status: 202 });
  }),
  http.get('/api/analyses/:id', async ({ params, request }) => {
    const analysisId = String(params.id);
    const job = analyses.get(analysisId);
    if (!job) return problem(request);
    if (!await ownsProject(projects, job.projectId)) return authProblem(403, 'FORBIDDEN');
    const review = Date.now() - job.started >= 700;
    return HttpResponse.json<S['AnalysisView']>({
      analysisId, projectId: job.projectId, state: review ? 'REVIEW' : 'RUNNING',
      stage: review ? 'LAYER_ROLES' : 'EXTRACTING', reviewVersion: 0, compareVersion: 0,
      attemptNo: 1, maxAttempts: 3, reviewItems: [],
      input: { drawingId: job.drawingId, documentIds: [], scope: {}, pipingMode: 'NEW_ROUTE' },
      layers: review ? [{ name: 'REFRIGERANT', entityCounts: { LINE: 1 }, textSamples: [] }] : [],
      systems: review ? [{ systemKey, segmentCount: 5, indoorUnitCount: 3, lengthSummaries: [],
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
      targetVersion: body.targetVersion, state: 'QUEUED', createdAt: new Date().toISOString(), latsChecks: [],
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
