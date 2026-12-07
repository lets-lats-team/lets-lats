import type { ApiAdapter } from '../adapter';
import {
  ApiError, HTTP_GUIDE, type Analysis, type AppEvent, type CreateExportBody, type CreateProjectBody,
  type ExportJob, type LatsCheckBody, type Project, type RegisterDocumentBody, type ReviewPatchBody,
  type StartAnalysisBody, type Topology, type CatalogModel, type ReviewSaved, type UploadRequestBody, type UploadTicket,
} from '../contracts';
import type { components } from '../generated/openapi';
import { loadAnalysis, shdExportBody } from './loadAnalysis';
import { a03Body } from '../../lib/reanalysis';
import { toReviewChanges } from '../../lib/reviewChanges';
import { drawingApi } from '../drawing';
import { fromDetail, fromSummary } from './projectMapping';
import { PUBLIC_AUTH_PATHS, readCookie, setAccount, useSession } from '../session';

const BASE = import.meta.env.VITE_API_MODE === 'real' ? (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '') : '';

export async function http<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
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
  return (res.status === 204 ? undefined : await res.json()) as T;
}

type Problem = components['schemas']['Problem'];

/**
 * 계약의 Problem(detail, code, errors, items, currentReviewVersion …)을 ApiError로 바꾼다.
 * 필드 오류가 있으면 첫 오류를 문구 뒤에 붙이고, 422의 미확정 항목은 details.missing으로도 넘긴다.
 */
export function problemError(status: number, statusText: string, p: Partial<Problem>): ApiError {
  const field = p.errors?.[0];
  const base = p.detail || p.title || HTTP_GUIDE[status] || statusText || `요청이 실패했습니다 (HTTP ${status}).`;
  const message = field ? `${base} (${field.field}: ${field.message})` : base;
  return new ApiError(status, p.code ?? `HTTP_${status}`, message, {
    ...p,
    missing: p.items?.map((i) => ({ itemId: i.itemId, status: i.status, reason: i.targetKey })) as never,
  });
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
  startAnalysis(projectId: string, body: StartAnalysisBody) {
    return http<{ analysisId: string }>('POST', `/api/projects/${projectId}/analyses`, a03Body(body, import.meta.env.VITE_TOPOLOGY_HINTS === 'true'));
  }
  /** 배관 잇기(초안 API). 서버에 아직 없으면(404 · 405 · 501) null로 보고 화면은 안내를 숨긴다 */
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
  /** 전체 장비 모델(초안 API, PR 13). 배열이나 { items } 모두 받는다 */
  async listModels(): Promise<CatalogModel[]> {
    const r = await http<CatalogModel[] | { items?: CatalogModel[]; models?: CatalogModel[] }>('GET', '/api/catalog/models');
    return (Array.isArray(r) ? r : r.items ?? r.models ?? []).filter((m) => m && m.model);
  }
  getExport(exportId: string, signal?: AbortSignal) {
    return http<ExportJob>('GET', `/api/exports/${exportId}`, undefined, signal);
  }
  /** A07A: 계약에 없음(시연 뒤). 검증자 화면은 W4까지 목 전용 */
  async listVerifierExports(): Promise<ExportJob[]> {
    return notInContract('검증 대상 출력 목록');
  }
  /** A08A: 시연 뒤 */
  async requestEvidenceUpload(_exportId: string, _fileName: string): Promise<UploadTicket> {
    return notInContract('검증 근거 파일 업로드');
  }
  submitLatsCheck(exportId: string, body: LatsCheckBody) {
    return http<ExportJob>('POST', `/api/exports/${exportId}/lats-checks`, body);
  }
  /** A09: 시연 뒤. 실제 API 모드에서는 아무것도 보내지 않는다 */
  async sendEvent(_event: AppEvent) {
    /* 시연 뒤 연결 */
  }
}
