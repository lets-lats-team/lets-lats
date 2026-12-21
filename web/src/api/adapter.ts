import type {
  Analysis, AppEvent, CatalogModel, PreviewBackground, ReviewSaved, Topology, CreateExportBody, CreateProjectBody, ExportJob, LatsCheckBody, Project,
  DocumentCreated, RegisterDocumentBody, ReviewPatchBody, StartAnalysisBody, UploadRequestBody, UploadTicket,
} from './contracts';
import { MockApiAdapter } from './mock/mockAdapter';
import { RealApiAdapter } from './real/realAdapter';
import type { Comparison } from '../lib/shdx';

/**
 * 화면은 이 인터페이스만 사용합니다. VITE_API_MODE로 Mock/Real을 바꿉니다.
 * 메서드 이름 옆 Axx는 설계서 API ID입니다.
 */
export interface ApiAdapter {
  readonly mode: 'mock' | 'real';

  /** A10. 실제 서버는 쪽(cursor)을 끝까지 이어 받는다 */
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
  /** A02B. 잘못 올린 파일 하나를 지운다. 이미 판독에 썼으면 409 DOCUMENT_IN_USE */
  deleteDocument(projectId: string, documentId: string): Promise<void>;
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
  /** A17 전체 LG 장비 모델 목록. 실외기는 시리즈(series)가 있다 */
  listModels(): Promise<CatalogModel[]>;
  /** A04B 배관 잇기용 배관 묶음과 열린 끝. 서버가 주지 못하면 null */
  getTopology(analysisId: string, signal?: AbortSignal): Promise<Topology | null>;
  /** A05 — 버전 충돌이면 ApiError(409, details.latest) */
  /** A05. 응답은 새 reviewVersion뿐이라 저장 뒤 A04를 다시 불러온다. current는 계약 모양으로 바꿀 때 쓰는 지금 분석 */
  saveReviews(analysisId: string, body: ReviewPatchBody, current?: Analysis): Promise<ReviewSaved>;
  /** A06의 422 응답은 필수값 미확정과 출력 불가 및 초안 동의 필요를 구분한다. */
  createExport(analysisId: string, body: CreateExportBody): Promise<{ exportId: string }>;
  /** A07 */
  getExport(exportId: string, signal?: AbortSignal): Promise<ExportJob>;
  getExportFile(exportId: string): Promise<{ bytes: ArrayBuffer; receipt: string }>;
  confirmExportDownload(exportId: string, sha256: string, receipt: string): Promise<void>;
  getExportComparison?(exportId: string, signal: AbortSignal): Promise<Comparison>;
  /**
   * A08 (VERIFIER). 응답은 latsCheckId뿐이라 등록한 뒤 A07을 다시 불러온다.
   * 검증 대상 목록(A07A)과 근거 파일 올리기(A08A)는 서버에 없다: 검증 담당자는 출력 ID로 A07을 연다
   */
  submitLatsCheck(exportId: string, body: LatsCheckBody): Promise<{ latsCheckId: string }>;
  /** A09 — 실패해도 업무는 계속 */
  sendEvent(event: AppEvent): Promise<void>;
}

const mode = (import.meta.env.VITE_API_MODE ?? 'mock') === 'real' ? 'real' : 'mock';
export const api: ApiAdapter = mode === 'real' ? new RealApiAdapter() : new MockApiAdapter();
