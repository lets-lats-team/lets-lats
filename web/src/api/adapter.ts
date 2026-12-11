import type {
  Analysis, AppEvent, CatalogModel, PreviewBackground, ReviewSaved, Topology, CreateExportBody, CreateProjectBody, ExportJob, LatsCheckBody, Project,
  DocumentCreated, RegisterDocumentBody, ReviewPatchBody, StartAnalysisBody, UploadRequestBody, UploadTicket,
} from './contracts';
import { MockApiAdapter } from './mock/mockAdapter';
import { RealApiAdapter } from './real/realAdapter';

/**
 * 화면은 이 인터페이스만 사용합니다. VITE_API_MODE로 Mock/Real을 바꿉니다.
 * 메서드 이름 옆 Axx는 설계서 API ID입니다.
 */
export interface ApiAdapter {
  readonly mode: 'mock' | 'real';

  /** UI-00. Assumption: 목록 API는 설계서에 없음 → real 모드에서도 브라우저 저장 목록 사용 */
  listProjects(): Promise<Project[]>;
  getProject(projectId: string): Promise<Project>;
  /** A01 */
  createProject(body: CreateProjectBody): Promise<Project>;
  /** Assumption: 작업 정보 수정 API는 미정 → 화면 저장용. 서버 계약 확정 시 교체 */
  updateProject(projectId: string, patch: Partial<Project>): Promise<Project>;
  /**
   * A16 — 작업과 그 도면 · 문서 · 분석 · 검토 · 출력 데이터를 즉시 지운다. 되돌릴 수 없다.
   * 분석이나 출력이 진행 중이면 ApiError(409, PROJECT_BUSY), 파일 삭제 실패는 ApiError(503, STORAGE_DELETE_FAILED)
   */
  deleteProject(projectId: string): Promise<void>;
  /** A02A. 50 MiB 넘으면 400(fileSize), 역할에 맞지 않는 확장자는 415 */
  requestUpload(projectId: string, body: UploadRequestBody): Promise<UploadTicket>;
  /** 서명 URL로 S3 직접 PUT. ticket.headers를 그대로 붙인다 */
  putFile(ticket: UploadTicket, file: File, onProgress: (pct: number) => void, signal?: AbortSignal): Promise<void>;
  /** A02. 올리지 않은 파일은 400(objectKey), 같은 requestId에 다른 본문은 409 IDEMPOTENCY_CONFLICT. 목록은 A11로 다시 읽는다 */
  registerDocument(projectId: string, body: RegisterDocumentBody): Promise<DocumentCreated>;
  /** A03 */
  startAnalysis(projectId: string, body: StartAnalysisBody): Promise<{ analysisId: string }>;
  /** A04 */
  /**
   * A04. systemKey를 주면 그 계통의 검토 항목과 미리보기를 모든 쪽(cursor)까지 불러온다.
   * 없으면 첫 계통을 고른다. 고른 계통은 Analysis.systemKey로 돌려준다
   */
  getAnalysis(analysisId: string, signal?: AbortSignal, systemKey?: string | null): Promise<Analysis>;
  /**
   * A04A 건축 배경(건물 선 · 방 이름). A04 preview.hasBackground가 true일 때만, 분석 하나에 한 번 부른다(계통이 바뀌어도 같다).
   * 배경이 없거나(404 BACKGROUND_NOT_FOUND) 분석이 아직 끝나지 않았으면(409 ANALYSIS_NOT_READY) null
   */
  getBackground(analysisId: string, signal?: AbortSignal): Promise<PreviewBackground | null>;
  /** 전체 장비 모델 목록(GET /api/catalog/models, 초안 계약) */
  listModels(): Promise<CatalogModel[]>;
  /** 배관 잇기용 배관 묶음과 열린 끝(GET /api/analyses/{id}/topology, 초안). 서버가 아직 주지 않으면 null */
  getTopology(analysisId: string, signal?: AbortSignal): Promise<Topology | null>;
  /** A05 — 버전 충돌이면 ApiError(409, details.latest) */
  /** A05. 응답은 새 reviewVersion뿐이라 저장 뒤 A04를 다시 불러온다. current는 계약 모양으로 바꿀 때 쓰는 지금 분석 */
  saveReviews(analysisId: string, body: ReviewPatchBody, current?: Analysis): Promise<ReviewSaved>;
  /** A06 — 422 SHD_REQUIRED_UNCONFIRMED(필수 항목 미확정) · SHD_MODEL_UNSUPPORTED(목록에 없는 모델). 둘 다 details.missing */
  createExport(analysisId: string, body: CreateExportBody): Promise<{ exportId: string }>;
  /** A07 */
  getExport(exportId: string, signal?: AbortSignal): Promise<ExportJob>;
  /**
   * A08 (VERIFIER). 응답은 latsCheckId뿐이라 등록한 뒤 A07을 다시 불러온다.
   * 검증 대상 목록(A07A)과 근거 파일 올리기(A08A)는 서버에 없다: 검증 담당자는 출력 ID로 A07을 연다
   */
  submitLatsCheck(exportId: string, body: LatsCheckBody): Promise<{ latsCheckId: string }>;
  /** A09 — 실패해도 업무는 계속 */
  sendEvent(event: AppEvent): Promise<void>;
}

const mode = (import.meta.env.VITE_API_MODE ?? 'mock') === 'real' ? 'real' : 'mock';
/** 배관 잇기 지정(topologyHints)을 A03에 보낼 수 있는지. Mock은 늘, 실제 서버는 VITE_TOPOLOGY_HINTS=true일 때만 */
export const TOPOLOGY_HINTS_READY = mode === 'mock' || import.meta.env.VITE_TOPOLOGY_HINTS === 'true';
export const api: ApiAdapter = mode === 'real' ? new RealApiAdapter() : new MockApiAdapter();
