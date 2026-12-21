import type { ApiAdapter } from '../adapter';
import {
  ApiError, type Analysis, type AppEvent, type CreateExportBody, type CreateProjectBody,
  type ExportJob, type LatsCheckBody, type Project, type RegisterDocumentBody, type ReviewPatchBody,
  type StartAnalysisBody, type Topology, type CatalogModel, type PreviewBackground, type ReviewSaved, type UploadRequestBody, type UploadTicket,
} from '../contracts';
import type { components } from '../generated/openapi';
import { loadAnalysis, shdExportBody } from './loadAnalysis';
import { fromExportView } from './exportMapping';
import { fromBackground } from './analysisMapping';
import { problemError, type Problem } from './problem';
import { a03Body } from '../../lib/reanalysis';
import { toReviewChanges } from '../../lib/reviewChanges';
import { drawingApi } from '../drawing';
import { fromDetail, fromSummary } from './projectMapping';
import { PUBLIC_AUTH_PATHS, readCookie, setAccount, useSession } from '../session';

const BASE = import.meta.env.VITE_API_MODE === 'real' ? (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '') : '';

async function request(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  const generation = useSession.getState().generation;
  const publicAuth = PUBLIC_AUTH_PATHS.includes(path);
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (!publicAuth && ['POST', 'PATCH', 'PUT', 'DELETE'].includes(method) && new URL(BASE + path, location.href).origin === location.origin) {
    const token = readCookie('XSRF-TOKEN');
    if (token) headers['X-XSRF-TOKEN'] = token;
  }
  let res: Response;
  try {
    res = await fetch(BASE + path, {
      method,
      signal,
      credentials: 'same-origin',
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e;
    throw new ApiError(0, 'NETWORK', '네트워크에 연결할 수 없습니다.');
  }
  if (!res.ok) {
    let payload: Partial<Problem> = {};
    try {
      payload = await res.json();
    } catch {
      /* 본문 없음 또는 JSON이 아님 (예: Nginx 502 HTML) */
    }
    if (res.status === 401 && !publicAuth && path !== '/api/auth/me' && useSession.getState().generation === generation) setAccount(null);
    if (res.status === 429) throw new ApiError(429, 'RATE_LIMITED', '요청이 많습니다. 잠시 뒤 다시 시도해 주세요.');
    throw problemError(res.status, res.statusText, payload);
  }
  return res;
}

export async function http<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await request(method, path, body, signal);
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** 계약에 없거나(시연 뒤) 서버가 아직 501인 호출은 실제 API 모드에서 네트워크로 보내지 않는다 */
function notInContract(what: string): never {
  throw new ApiError(501, 'NOT_IN_CONTRACT', `${what}은(는) 아직 서버에서 제공하지 않습니다.`);
}

/** A10 한 번에 가져올 최대 쪽 수 (쪽당 100개) */
const MAX_PAGES = 10;

export class RealApiAdapter implements ApiAdapter {
  readonly mode = 'real' as const;

  /** A10 — 서버에 있는 내 작업 전체(웹과 앱이 같은 목록을 본다). 최근에 만든 순서 */
  async listProjects(): Promise<Project[]> {
    const out: Project[] = [];
    let cursor: string | null | undefined;
    for (let page = 0; page < MAX_PAGES; page++) {
      const q = new URLSearchParams({ limit: '100' });
      if (cursor) q.set('cursor', cursor);
      const res = await http<components['schemas']['ProjectPage']>('GET', `/api/projects?${q}`);
      out.push(...res.items.map(fromSummary));
      cursor = res.nextCursor;
      if (!cursor) break;
    }
    return out;
  }
  /** A11 */
  async getProject(projectId: string) {
    return fromDetail(await http<components['schemas']['ProjectDetail']>('GET', `/api/projects/${projectId}`));
  }
  deleteProject(projectId: string) {
    return http<void>('DELETE', `/api/projects/${encodeURIComponent(projectId)}`);
  }
  createProject(body: CreateProjectBody) {
    return http<Project>('POST', '/api/projects', body);
  }
  /** 계약에 없음. 입력값은 화면 상태에 두고 A02 · A03에 넘긴다 */
  async updateProject(_projectId: string, _patch: Partial<Project>): Promise<Project> {
    return notInContract('작업 정보 수정');
  }
  // A02A · 서명 PUT · A02는 도면 등록과 같은 drawingApi(생성 타입)를 그대로 쓴다
  requestUpload(projectId: string, body: UploadRequestBody) {
    return drawingApi.requestUpload(projectId, body);
  }
  putFile(ticket: UploadTicket, file: File, onProgress: (pct: number) => void, signal?: AbortSignal) {
    return drawingApi.putFile(ticket, file, onProgress, signal);
  }
  registerDocument(projectId: string, body: RegisterDocumentBody) {
    return drawingApi.registerDocument(projectId, body);
  }
  deleteDocument(projectId: string, documentId: string) {
    return drawingApi.deleteDocument(projectId, documentId);
  }
  startAnalysis(projectId: string, body: StartAnalysisBody) {
    return http<{ analysisId: string }>('POST', `/api/projects/${projectId}/analyses`, a03Body(body));
  }
  /** A04B 배관 잇기. 서버가 주지 못하면(404 · 405 · 501) null로 보고 화면은 안내를 숨긴다 */
  async getTopology(analysisId: string, signal?: AbortSignal): Promise<Topology | null> {
    try {
      return await http<Topology>('GET', `/api/analyses/${analysisId}/topology`, undefined, signal);
    } catch (e) {
      if (e instanceof ApiError && [404, 405, 501].includes(e.status)) return null;
      throw e;
    }
  }
  /** A04 응답은 화면 타입과 모양이 달라(레이어 entityCounts · textSamples 등) 바꿔서 넘긴다 */
  /**
   * A04. systemKey가 없으면 서버는 계통의 검토 항목을 주지 않으므로, 계통이 있으면 첫 계통(또는 고른 계통)으로 다시 부르고
   * nextCursor가 있으면 끝까지 이어 받는다(쪽당 200개). 미리보기 · 계통 · 레이어는 첫 쪽 값을 쓴다
   */
  async getAnalysis(analysisId: string, signal?: AbortSignal, systemKey?: string | null): Promise<Analysis> {
    return loadAnalysis((path) => http<components['schemas']['AnalysisView']>('GET', path, undefined, signal), analysisId, systemKey);
  }
  /** A05. 화면 동작을 계약의 변경(값 전체 · reason 필수)으로 바꿔 보낸다. 응답은 새 reviewVersion뿐 */
  saveReviews(analysisId: string, body: ReviewPatchBody, current?: Analysis) {
    return http<ReviewSaved>('PATCH', `/api/analyses/${analysisId}/reviews`, { reviewVersion: body.reviewVersion, items: toReviewChanges(body.items, current) });
  }
  /** A06. 계약은 systemKey로 받고, 시연에서는 SHD만 보낸다 */
  createExport(analysisId: string, body: CreateExportBody) {
    return http<{ exportId: string }>('POST', `/api/analyses/${analysisId}/exports`, shdExportBody(body));
  }
  /** A04A. 404(배경 레이어 없음) · 409(분석 미완료)는 배경 없이 그리도록 null */
  async getBackground(analysisId: string, signal?: AbortSignal): Promise<PreviewBackground | null> {
    try {
      return fromBackground(await http<components['schemas']['PreviewBackground']>('GET', `/api/analyses/${analysisId}/background`, undefined, signal));
    } catch (e) {
      if (e instanceof ApiError && (e.status === 404 || e.status === 409)) return null;
      throw e;
    }
  }
  /** A17 전체 장비 모델. 배열이나 { items } 모두 받는다 */
  async listModels(): Promise<CatalogModel[]> {
    const r = await http<CatalogModel[] | { items?: CatalogModel[]; models?: CatalogModel[] }>('GET', '/api/catalog/models');
    return (Array.isArray(r) ? r : r.items ?? r.models ?? []).filter((m) => m && m.model);
  }
  /** A07. 계약의 ExportView(latsChecks 목록)를 화면용 ExportJob으로 바꾼다 */
  async getExport(exportId: string, signal?: AbortSignal): Promise<ExportJob> {
    return fromExportView(await http<components['schemas']['ExportView']>('GET', `/api/exports/${exportId}`, undefined, signal));
  }
  async getExportFile(exportId: string) {
    const response = await request('GET', `/api/exports/${encodeURIComponent(exportId)}/file`);
    const receipt = response.headers.get('X-Download-Receipt');
    if (!receipt) throw new ApiError(0, 'DOWNLOAD_RECEIPT_MISSING', '파일 수신을 확인할 수 없습니다. 다시 내려받아 주세요.');
    return { bytes: await response.arrayBuffer(), receipt };
  }
  confirmExportDownload(exportId: string, sha256: string, receipt: string) {
    return http<void>('POST', `/api/exports/${encodeURIComponent(exportId)}/download-confirmation`, { sha256, receipt });
  }
  /** A08. 응답은 latsCheckId뿐 */
  getExportComparison(exportId: string, signal: AbortSignal) {
    return http<components['schemas']['ExportComparison']>('GET', `/api/exports/${encodeURIComponent(exportId)}/comparison`, undefined, signal);
  }

  submitLatsCheck(exportId: string, body: LatsCheckBody) {
    return http<components['schemas']['LatsCheckCreated']>('POST', `/api/exports/${exportId}/lats-checks`, body);
  }
  /** A09: 시연 뒤. 실제 API 모드에서는 아무것도 보내지 않는다 */
  async sendEvent(_event: AppEvent) {
    /* 시연 뒤 연결 */
  }
}
