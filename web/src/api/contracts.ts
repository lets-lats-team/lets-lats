/**
 * LET'S LATS 프론트엔드 API 계약 (설계서_v3 · 기능 명세 v0.5 · DB 설계 v0.4 기준)
 *
 * - 이름이 정해진 API(A01~A09)와 상태값은 설계서 그대로 씁니다.
 * - 설계서에 상세 스키마가 없는 부분은 `Assumption:` 주석을 단 임시 타입입니다.
 *   백엔드와 확정되면 이 파일만 고치면 됩니다 (docs/API.md의 '협의 필요' 목록과 같음).
 */

import type { components } from './generated/openapi';

/* ---------- 상태 ---------- */
export type AnalysisState = 'DRAFT' | 'QUEUED' | 'RUNNING' | 'REVIEW' | 'FAILED'; // DRAFT = 화면 전용
/** Assumption: stage 코드 목록은 설계서에 LAYER_ROLES만 명시. 나머지는 화면 표시용 임시값 */
export type AnalysisStage = 'UPLOADED' | 'CONVERTING' | 'EXTRACTING' | 'LAYER_ROLES' | 'SYSTEM_REVIEW' | 'OPTIONAL_DOC_FAILED';
/**
 * A04 errorCode. 서버가 새 값을 더할 수 있어 모르는 문자열도 받는다(안내는 lib/analysisFailure.ts).
 * WORKER_ERROR는 RUNNING인 동안에도 붙는다(서버가 다시 판독하는 중)
 */
export type KnownAnalysisErrorCode =
  | 'DWG_CONVERSION_FAILED' | 'DXF_READ_FAILED' | 'UNSUPPORTED_DRAWING' | 'SOURCE_CHANGED' | 'WORKER_ERROR'
  | 'RETRY_EXHAUSTED' | 'OPTIONAL_DOC_FAILED' | 'USER_FILE_REQUIRED';
export type AnalysisErrorCode = KnownAnalysisErrorCode | (string & {});
export type ReviewStatus = 'PENDING' | 'CONFIRMED' | 'HELD';
export type ExportState = 'QUEUED' | 'RUNNING' | 'READY' | 'FAILED';
export type ExportFormat = 'SHD' | 'CSV' | 'PDF';
export type LatsCheckStatus = 'UNVERIFIED' | 'PASS' | 'FAIL';
export type CompareJudgement = 'MATCH' | 'DIFFERENT' | 'CONDITION_UNMET' | 'NOT_COMPARABLE';
export type UserRole = 'USER' | 'VERIFIER';

/** 계약의 레이어 역할 12종 */
export type LayerRole =
  | 'REFRIGERANT_PIPE' | 'DRAIN_PIPE' | 'BRANCH_FITTING' | 'UNIT_LABEL' | 'PIPE_TAG' | 'LEGEND_TABLE' | 'DEMOLITION' | 'ROOM_NAME'
  | 'ARCH_BACKGROUND' | 'ANNOTATION' | 'TITLE_BLOCK' | 'UNKNOWN';

export const LAYER_ROLE_LABEL: Record<LayerRole, string> = {
  REFRIGERANT_PIPE: '냉매 배관', DRAIN_PIPE: '드레인 배관', BRANCH_FITTING: '분기 이음', UNIT_LABEL: '장비 라벨', PIPE_TAG: '배관 태그',
  LEGEND_TABLE: '기호표', DEMOLITION: '철거', ROOM_NAME: '실명', ARCH_BACKGROUND: '건축 배경', ANNOTATION: '주석', TITLE_BLOCK: '도곽', UNKNOWN: '해당 없음',
};

export type HoldCode =
  | 'AI_DISABLED' | 'AI_BUDGET' | 'AI_NO_RESPONSE' | 'AI_UNREADABLE' | 'AI_NO_EVIDENCE'
  | 'AI_OUT_OF_DOMAIN' | 'AI_NOT_ATTACHED' | 'AI_DISAGREE' | 'AI_CONFLICT'
  /** Assumption: 벡터 판독 단계의 보류 사유 코드(설계서 문구 기반) */
  | 'NO_VERTICAL_EVIDENCE' | 'NO_SCALE_EVIDENCE' | 'DIAMETER_UNCLEAR'
  /** 서버(PR 13) 보류 코드. 새 값이 더해질 수 있다 */
  | 'NEEDS_FLOOR_HEIGHT' | 'NEEDS_UNIT' | 'CAD_UNREADABLE' | 'CAD_NO_RISER_FLOORS' | 'CAD_CONFLICT' | 'CAD_DISCONNECTED' | 'CAD_NO_OUTDOOR'
  | 'CAD_UNKNOWN_UNIT_KIND' | 'CAD_MULTIPLE_OUTDOOR' | 'CAD_NOT_BINARY' | 'CAD_CYCLE' | 'CAD_TOO_DEEP' | 'USER_HELD' | (string & {});

/* ---------- 원본 근거 ---------- */
/** source_ref (DB 설계 v0.4). Assumption: 내부 구조는 미정 → 핸들 · 레이어 · 좌표만 사용 */
export interface SourceRef { handle: string; layer: string; x: number; y: number }

/* ---------- 문서 · 프로젝트 ---------- */
/** DRAWING 설비 도면, BOQ 공내역서, SPEC 시방서, NOTICE 공고문 */
export type DocumentRole = components['schemas']['DocumentRole'];
export interface DocumentMeta {
  scope?: AnalysisScope | null;
  documentId: string;
  fileName: string;
  sizeBytes: number;
  role: DocumentRole;
  objectKey: string;
  /** 변환이 필요한 형식(XLS, 암호화 HWP 등)일 때 안내 문구 */
  conversionHint?: string;
}

export interface Project {
  projectId: string;
  name: string;
  siteKey: string;
  revision: string;
  floor: string;
  scope: '설치' | '철거' | '설치 + 철거';
  unit: string;
  aiEnabled: boolean;
  drawing: DocumentMeta | null;
  documents: DocumentMeta[];
  latestAnalysisId: string | null;
  analysisMatchesDrawing?: boolean;
  /** 최근 분석의 실패 코드(A10 · A11 latestAnalysis.errorCode). 없으면 null */
  errorCode?: AnalysisErrorCode | null;
  /** 목록 표시용 요약. 서버가 내려준 값만 표시 */
  state: AnalysisState;
  stageLabel: string;
  updatedAt: string; // ISO
  isDemo: boolean;
  /** 목록 카드 요약. 서버가 주지 않으면 없다 */
  summary?: WorkSummary;
  shdProgress?: {
    targetSystems: number;
    readySystems: number;
    downloadedSystems: number;
    draftDownloadedSystems: number;
    unconnectedSystems: number;
    excludedFragments: number;
  } | null;
  latestExports?: { exportId: string; systemId: string; state: ExportState; format: ExportFormat;
    reviewVersion: number; current?: boolean; downloadedAt?: string | null }[];
}

/* ---------- 분석 결과 (A04) ---------- */
/**
 * L1 레이어 역할 후보. 담당자가 고르기 전까지는 확정이 아니다(G7).
 * SURE: 근거가 역할을 뒷받침함. UNSURE: AI가 판단할 재료가 없던 레이어(대부분 실제로 해당 없음).
 * HELD: 검사에 걸린 후보라 role은 항상 UNKNOWN이고 holdCode가 있다
 */
export type AiCandidateStatus = 'SURE' | 'UNSURE' | 'HELD';
export interface LayerAiCandidate {
  role: LayerRole;
  evidenceSamples: string[];
  /** 서버가 null로 주면(이 필드가 생기기 전 분석) SURE로 둔다 */
  status: AiCandidateStatus;
  /** 신뢰도 기록이 없어 이전 화면과 같은 기본값을 쓴 경우 */
  statusInferred?: boolean;
  /** AI가 쓴 판단 이유 한 문장. 없으면 null */
  reason: string | null;
  /** HELD일 때 보류 코드(AI_NO_EVIDENCE, AI_OUT_OF_DOMAIN, CAD_NO_INDOOR_LINK, CAD_NO_OUTDOOR_LINK, CAD_MIXED_LAYER). 그 밖에는 null */
  holdCode: string | null;
  /**
   * AI_DISAGREE일 때 두 AI가 각각 낸 역할(앞이 주 AI). 보통 둘, 하나일 수도 있다. 그 밖에는 null
   */
  disagreedRoles?: string[] | null;
}

/** 계통 구성에 쓰는 역할. 레이어 역할 화면에서 위쪽에 모아 담당자가 확인한다 */
export const SYSTEM_ROLES: readonly LayerRole[] = ['REFRIGERANT_PIPE', 'DRAIN_PIPE', 'DEMOLITION', 'LEGEND_TABLE', 'UNIT_LABEL', 'BRANCH_FITTING', 'PIPE_TAG'];
export interface Layer {
  name: string;
  entityCount: number;
  entityCounts?: Record<string, number>;
  textSample: string;
  textSamples?: string[];
  /** 담당자가 정한 역할. 첫 분석처럼 아직 정하지 않았으면 null(선택 칸 기본값은 UNKNOWN) */
  role: LayerRole | null;
  previewColor: string;
  /** AI를 켠 작업의 L1 후보. AI를 껐거나 개체가 없거나 작업 전체가 막히면 null */
  aiCandidate: LayerAiCandidate | null;
}
export interface PlainPipe { elementId: string; points: [number, number][] }
/**
 * 미리보기 좌표(mm, y 위쪽)를 도면 뷰어 좌표(1000 × 700, y 아래쪽)로 바꾸는 값.
 * 뷰어 x = ox + (x - minX) × k, 뷰어 y = oy + (maxY - y) × k. 건축 배경(A04A)을 배관과 같은 자리에 그릴 때 쓴다
 */
export interface ViewFit { minX: number; maxY: number; k: number; ox: number; oy: number }
/**
 * A04A 건축 배경. 좌표는 A04 미리보기와 같은 mm, y 위쪽. rooms는 서버에 새로 더하는 필드라 없으면 빈 목록으로 둔다
 */
export interface PreviewBackground {
  polylines: [number, number][][];
  rooms: { text: string; x: number; y: number }[];
}
export interface PlanNode { id: string; label: string; kind: 'OU' | 'BRANCH' | 'IDU'; x: number; y: number; model?: string }
export interface SystemSummary {
  systemId: string;
  name: string;
  segmentCount: number;
  indoorCount: number;
  comparisonKey?: string | null;
  floorNames?: string[];
  /** 확정하지 않은 SHD 필수 항목 수(A04). 0이어야 SHD를 요청할 수 있다. 모르면 undefined */
  shdRequiredUnconfirmedCount?: number;
}

/* ---------- 검토 값 항목(A04 reviewItems 전부) ----------
   계약은 값 종류마다 항목이 따로 있다. 화면의 구간 행(ReviewItem)은 길이(SEGMENT_LENGTH)이고,
   그 밖의 값(고저차 · 관경 · 장비 · 도면 단위)은 ValueItem으로 따로 둔다. 같은 구간은 elementId가 같다 */
export type ReviewValue = components['schemas']['ReviewValue'];
export type ValueType = ReviewValue['valueType'];
/** 장비 모델 후보(A04 reviewItems[].modelCandidates). reason 예: SAME_CAPACITY */
export interface ModelCandidate { model: string; name?: string | null; coolingKw?: number | null; reason?: string | null }
/** 전체 모델 목록(A17 GET /api/catalog/models) */
export interface CatalogModel {
  typeName?: string | null;
  model: string; name?: string | null; coolingKw?: number | null; kind?: string | null;
  heatingKw?: number | null;
  powerSupply?: string | null;
  refrigerant?: string | null;
  maxIndoor?: number | null;
  minRatio?: number | null;
  maxRatio?: number | null;
  /** 실외기 시리즈 이름(예: SUPER 5). 실내기는 null */
  series?: string | null;
  shdDraft?: boolean | null;
  shdVerified: boolean;
}
/** 실외기 시리즈를 보일 순서. 여기 없는 시리즈는 뒤에 이름 순으로 붙인다 */
export const OUTDOOR_SERIES: readonly string[] = ['MULTI V i (프리미엄)', 'SUPER 5', 'MULTI V S', 'GHP', 'GHP HYBRID', 'SUPER IV GEO', 'SUPER II GEO'];
export interface ValueItem {
  itemId: string;
  systemKey: string | null;
  elementId: string | null;
  valueType: ValueType;
  original: ReviewValue;
  adopted: ReviewValue | null;
  status: ReviewStatus;
  holdCode: string | null;
  holdReason: string;
  shdRequired: boolean;
  modelCandidates: ModelCandidate[];
  typeText?: string | null;
  requirements?: {
    heatingKw?: number | null; powerSupply?: string | null; refrigerant?: string | null; ambiguous: boolean;
    modelConflict?: boolean | null;
    documentModel?: string | null; documentNotes?: string[] | null;
  } | null;
  /** 마지막으로 고친 사람 · 시각 · 이유 */
  lastBy?: string;
  lastAt?: string;
  lastReason?: string;
  /** 문서 대조 판정(COMPARISON 항목만). 그 밖에는 null */
  verdict?: Verdict | null;
  /** 원본 위치(도면 객체, 내역서 시트 · 셀, 시방서 · 공고문 쪽 · 조항 …) */
  sourceRefs?: DocSourceRef[];
}
/** 문서 대조 판정: MATCH 일치 · DIFFERENT 차이 · CONDITION_UNMET 조건 미충족 후보 · NOT_COMPARABLE 비교 보류 */
export type Verdict = components['schemas']['Verdict'];
export type DocSourceRef = components['schemas']['SourceRef'];

export type LengthType = '평면 계산값' | '수직 보정값' | '설계 실장' | '상당장' | '현장 입력값' | '설치 높이 반영값' | '도면 기록값';
export interface ReviewHistory { who: string; what: string; at: string }

export interface ReviewItem {
  itemId: string;
  systemId: string;
  from: string; // PlanNode.id
  to: string;
  diameterMm: string; // 예: '15.88/9.52'. 비어 있을 수 있다
  /** 그 구간의 관경 항목이 SHD 필수인지(비어 있을 때 확인 요청과 자동 선정을 가른다) */
  diameterRequired?: boolean;
  /** 원본값(판독) — 절대 덮어쓰지 않음 */
  planLengthM: number;
  originalLengthMissing?: boolean;
  verticalLengthM: number | null;
  /** 채택값(담당자) */
  adoptedLengthM: number | null;
  lengthType: LengthType;
  status: ReviewStatus;
  holdCode: HoldCode | null;
  holdReason: string;
  holdNote: string;
  shdRequired: boolean;
  sourceRef: SourceRef;
  /** 꺾인 배관일 때 좌표 목록(도면 좌표) */
  points?: [number, number][];
  /** 계약 미리보기 요소 ID(같은 구간의 고저차 · 관경 항목과 같다). Mock은 없을 수 있다 */
  elementId?: string;
  /** 원본 엘보 수(길이를 고쳐 보낼 때 그대로 싣는다) */
  elbowCount?: number | null;
  riserElbowsEstimated?: boolean;
  estimated?: string[];
  /** 층을 건너는 구간(원본 길이 종류가 현장 입력값). 도면에서 점선과 "층 이동"으로 그린다 */
  crossesFloors?: boolean;
  floorPath?: string[];
  floorTransitions?: FloorTransition[];
  history: ReviewHistory[];
  updatedBy?: string;
  updatedAt?: string;
  /** 값의 출처. 계약의 sourceRefs[].kind (CAD = 도면 선 · 글자에서 바로 읽음, AI = AI 추천, MANUAL = 사람이 입력) */
  source?: 'CAD' | 'AI' | 'MANUAL';
  /** AI 추천일 때 주담당 모델 이름 (신뢰도 점수는 보여주지 않는다) */
  aiModel?: string;
  /** 사람이 한 번 봐야 하는 이유 (예: 현장 입력 +7.0% · 허용 ±5% 초과). 없으면 검사 통과 */
  check?: string;
}

/** 작업 목록 카드용 요약 (분석이 계통 검토 단계일 때만) */
export interface WorkSummary {
  total: number;
  missing: number;
  review: number;
  candidate: number;
  confirmed: number;
  outdoor: number;
  indoor: number;
  /** 평면 계산값 합계 (m). 길이 종류를 섞지 않는다 */
  planTotalM: number;
  shdSaved: boolean;
}

/** T03 검증 기준값 (종류별로 분리 표시, 합산 금지) */
export interface ReferenceTotals { planCount: number; planTotalM: number; treeSegments: number; treeTotalM: number; longestM: number; label: string }

export interface Analysis {
  analysisId: string;
  projectId: string;
  requestId: string;
  state: AnalysisState;
  stage: AnalysisStage;
  errorCode: AnalysisErrorCode | null;
  /** 현재 시도 번호와 최대 시도 횟수(A04). WORKER_ERROR로 다시 판독할 때 화면에 보인다 */
  attemptNo: number;
  maxAttempts: number;
  layers: Layer[];
  layerRolesApplied: boolean;
  systems: SystemSummary[];
  /** 이 응답을 불러온 계통(A04 ?systemKey=). 계통이 없거나 아직 고르지 않았으면 null */
  systemKey?: string | null;
  /** 길이 말고 다른 검토 값 항목(고저차 · 관경 · 장비 · 도면 단위). 불러온 계통과 계통에 속하지 않은 항목 */
  valueItems?: ValueItem[];
  nodes: PlanNode[];
  reviewItems: ReviewItem[];
  /**
   * 검토 항목이 없는 배관 구간(A04 preview의 PIPE_SEGMENT). 이어지지 않은 계통 · 모듈형 실외기 연결관(seg-1-feed-1) 등.
   * 누를 수 없는 선으로 그리기만 한다. 좌표는 nodes와 같은 뷰어 좌표
   */
  pipes?: PlainPipe[];
  floorRegions?: FloorRegion[];
  /** A04 preview.hasBackground. true일 때만 건축 배경(A04A)을 부른다 */
  hasBackground?: boolean;
  /** nodes · reviewItems · pipes를 뷰어 좌표로 옮긴 값. 건축 배경도 같은 값으로 옮긴다. 없으면 배경을 그리지 않는다 */
  viewFit?: ViewFit | null;
  reviewVersion: number;
  compareVersion: number;
  reference: ReferenceTotals | null;
  /** 이 분석을 요청할 때 보낸 입력 중 화면이 다시 채우는 값(A04 input). 다시 분석할 때 칸에 미리 채운다 */
  input: AnalysisInputValues;
  /** 서버가 도면에서 찾은 입력 제안(A04 suggestedInputs). 없으면 null이고 안의 floorCount도 null일 수 있다 */
  suggestedInputs: SuggestedInputs | null;
  /** 이 결과가 Mock(시연) 데이터인지. 화면에 반드시 구분 표시 */
  isDemo: boolean;
  createdAt: string;
}

/** 수직 구간 계산 입력. 층별 값이 없는 층은 공통 층고를 사용한다 */
/**
 * A04 input. 다시 분석(A03)할 때 이 값을 그대로 다시 보낸다. 하나라도 빠지면 그 값 없이 분석된다.
 * 층 수 · 층고 말고는 서버가 주지 않으면 비어 있을 수 있다(Mock의 옛 분석 등)
 */
export interface AnalysisInputValues {
  floorCount: number | null;
  floorHeightM: number | null;
  floorHeights?: FloorHeightInput[] | null;
  branchHeightM?: number | null;
  indoorHeightM?: number | null;
  drawingId?: string;
  documentIds?: string[];
  comparisonSystemKeys?: string[] | null;
  scope?: AnalysisScope | null;
  unit?: string | null;
  scale?: number | null;
  pipingMode?: string | null;
  layerRoles?: Record<string, LayerRole> | null;
  /** 배관 잇기로 지금까지 지정한 것 전부(서버가 돌려준다) */
  topologyHints?: TopologyHints | null;
}

/** A03 · A04의 범위(건물, 층) */
export interface AnalysisScope { building?: string | null; floors?: string[] | null }

/* ---------- 배관 잇기 (A04B GET /api/analyses/{id}/topology, A03 topologyHints) ----------
   좌표는 mm, y가 위쪽(A04 preview와 같다) */
export type Point = [number, number];
export interface FloorRegion {
  id: string;
  floor: string;
  label: string;
  level?: number | null;
  purpose: string;
  outline: Point[];
  indoorCount?: number | null;
  outdoorCount?: number | null;
}
export interface FloorStep { point: Point; floorId?: string | null; floor?: string | null }
export interface FloorTransition { from: FloorStep; to: FloorStep; through: FloorStep[] }
/** OPEN만 이을 수 있다. PENDING_UNIT은 장비 접속이 의심되는 위치다. */
export type TerminalKind = 'OPEN' | 'INDOOR' | 'OUTDOOR' | 'UNIT' | 'PENDING_UNIT' | 'EXISTING_PIPE' | 'FUTURE_END' | (string & {});
export type UnitKind = 'INDOOR' | 'OUTDOOR' | 'UNIT' | (string & {});
export interface TopologyTerminal { x: number; y: number; kind: TerminalKind; floor?: string | null; level?: number | null }
export interface TopologyUnit { x: number; y: number; kind: UnitKind; floor?: string | null; level?: number | null }
export interface TopologyFragment {
  systemKey: string;
  /** null이면 이미 완성된 계통. NO_OUTDOOR · DISCONNECTED · CYCLE · MULTIPLE_OUTDOOR · NOT_BINARY · UNKNOWN_UNIT_KIND, 새 값이 더해질 수 있다 */
  holdReason: string | null;
  indoorUnitCount: number;
  pipes: { points: Point[] }[];
  terminals: TopologyTerminal[];
  units: TopologyUnit[];
  suggestions?: TopologySuggestion[];
  appliedLinks?: TopologyAppliedLink[] | null;
  automaticLinks?: TopologyAutomaticLink[];
  excludedAutomaticLinks?: TopologyAutomaticLink[];
  systemNames?: string[];
  rooms?: string[];
  connectionReasons?: string[];
}
export interface Topology {
  bounds: { minX: number; minY: number; maxX: number; maxY: number };
  /** 서버가 자리를 찾지 못한 지정 수 */
  unmatchedLinkHints: number;
  unmatchedUnitHints: number;
  fragments: TopologyFragment[];
  floorRegions?: FloorRegion[];
  pipeNotes?: TopologyPipeNote[];
}
export interface TopologyPipeNote {
  id: string;
  handle: string;
  text: string;
  point: Point;
  layer: string;
  floor?: string | null;
  sheet?: string | null;
  kind: string;
  medium: string;
  status: string;
  terminal?: Point | null;
  systemKey?: string | null;
  globalCondition: boolean;
  reason?: string | null;
  source: string;
  leaderHandle?: string | null;
  holdCode?: string | null;
}
/** from · to는 받은 terminals(실외기면 units) 좌표 그대로. floors: 실외기가 위면 양수, 같은 층 0, 아래면 음수 */
export interface TopologyLink { from: Point; to: Point; floors: number; candidate?: string | null; fromLabel?: string | null; toLabel?: string | null }
export interface TopologyAppliedLink extends TopologyLink { remainingReason?: string | null }
export interface TopologySuggestion extends TopologyAppliedLink { reason?: string; strong?: boolean; choiceGroup?: string | null; evidence?: Point[]; evidenceLabels?: string[]; evidenceHandles?: string[] }
export interface TopologyUnitHint { x: number; y: number; kind: 'OUTDOOR' | 'INDOOR' }
export interface TopologyAutomaticLink { id: string; from: Point; to: Point; floors: number; reason: string; handles: string[] }
export interface TopologyHints { links: TopologyLink[]; units: TopologyUnitHint[]; excludedAutoLinks?: string[] | null }
/** floorCount: 도면 글자에서 찾은 지상 층 수(value)와 근거 문구(evidenceText) */
export type SuggestedInputs = components['schemas']['SuggestedInputs'];
export type FloorHeightInput = components['schemas']['FloorHeightInput'];
export type FloorCountSuggestion = components['schemas']['FloorCountSuggestion'];
/** 공사 방식 네 값(A03 pipingMode, A04 input · suggestedInputs) */
export type PipingMode = components['schemas']['PipingMode'];
export const PIPING_MODE_LABEL: Record<PipingMode, string> = {
  NEW_ROUTE: '신규 경로', REUSE_ROUTE: '기존 경로 재사용', REUSE_PIPE: '기존 배관 재사용', REPLACE_AFTER_DEMO: '철거 후 교체',
};

/* ---------- 요청 바디 ---------- */
export interface CreateProjectBody { name: string; siteKey?: string; aiEnabled: boolean } // A01
/** A02A · A02는 Mock과 실제 API 모두 계약(생성 타입)을 그대로 쓴다 */
export type UploadRequestBody = components['schemas']['CreateUploadRequest']; // A02A
export type UploadTicket = components['schemas']['UploadTicket'];
export type RegisterDocumentBody = components['schemas']['CreateDocumentRequest']; // A02
export type DocumentCreated = components['schemas']['DocumentCreated'];
export interface StartAnalysisBody {
  drawingId: string;
  documentIds: string[];
  comparisonSystemKeys?: string[];
  floor?: string;
  unit?: string | null;
  scope?: AnalysisScope | null;
  scale?: number | null;
  pipingMode?: string | null;
  layerRoles?: Record<string, LayerRole>;
  /** 배관 잇기 지정. 비어 있으면 보내지 않는다(realAdapter) */
  topologyHints?: TopologyHints;
  /** 비우면 빼거나 null로 보낸다(빈 문자열 · 0 · NaN은 보내지 않는다) */
  floorCount?: number | null;
  floorHeightM?: number | null;
  floorHeights?: FloorHeightInput[] | null;
  branchHeightM?: number | null;
  indoorHeightM?: number | null;
  requestId: string;
} // A03

export type ReviewActionKind = 'CONFIRM' | 'HOLD' | 'EDIT';
export interface ReviewAction {
  itemId: string;
  action: ReviewActionKind;
  value?: number;
  valueKind?: 'VERTICAL' | 'ADOPTED';
  /** 관경을 고칠 때 (예: '12.70/6.35'). 계약의 SEGMENT_DIAMETER 값 */
  diameter?: string;
  /** 값 항목(장비 · 고저차 · 단위 …)을 고칠 때 값 전체. valueType은 원래 항목과 같아야 한다 */
  full?: ReviewValue;
  evidence?: string;
  reason?: string;
}
export interface ReviewPatchBody { reviewVersion: number; items: ReviewAction[]; actor: string } // A05
/** A05 응답. 저장 뒤 A04를 다시 불러온다 */
export interface ReviewSaved { reviewVersion: number }

/** A06. 계약은 systemKey(화면의 SystemSummary.systemId와 같은 값)와 SHD만 받는다 */
export interface CreateExportBody { draftAcknowledged?: boolean; systemKey: string; reviewVersion: number; format: ExportFormat; targetVersion: string; requestId: string } // A06

/** A08 단계 결과. 하지 않은 단계는 SKIPPED */
export type CheckStepResult = 'PASS' | 'FAIL' | 'SKIPPED';
export interface CheckStep { result: CheckStepResult; note?: string | null }
/** 검증 단계: SHD 파일 열기 → 값 대조 → 저장 후 다시 열기 → System Check */
export const LATS_STEPS = ['shdImport', 'valueMatch', 'hvcReopen', 'systemCheck'] as const;
export type LatsStep = typeof LATS_STEPS[number];

export interface LatsCheckRecord {
  status: LatsCheckStatus;
  appVersion?: string;
  sha256?: string;
  /** 기록에 없는 단계는 빠진다(미실행으로 보인다) */
  steps?: Partial<Record<LatsStep, CheckStep>>;
  evidenceKey?: string;
  checkedAt?: string;
}

export interface ExportJob {
  draft?: boolean;
  current?: boolean;
  downloadedAt?: string | null;
  fileName?: string | null;
  exportId: string;
  analysisId: string;
  systemId: string;
  format: ExportFormat;
  reviewVersion: number;
  targetVersion: string;
  state: ExportState;
  sha256: string | null;
  downloadUrl: string | null;
  latsCheck: LatsCheckRecord;
  isDemo: boolean;
  createdAt: string;
}

/** A08 본문. 네 단계를 모두 보내고, result는 네 단계가 모두 PASS면 PASS, 아니면 FAIL */
export interface LatsCheckBody { appVersion: string; sha256: string; result: 'PASS' | 'FAIL'; checks: Record<LatsStep, CheckStep> } // A08
export interface AppEvent { name: string; projectId?: string; analysisId?: string; at: string; props?: Record<string, string | number | boolean> } // A09

/* ---------- 오류 ---------- */
/** 422 items. targetKey(OAC-5-1:idu-1)는 서버 응답에만 있다 */
export interface MissingRequiredItem { itemId: string; status: ReviewStatus; reason: string; targetKey?: string }

export class ApiError extends Error {
  constructor(
    public status: number,
    public code: string,
    message: string,
    public details?: { latest?: Analysis; missing?: MissingRequiredItem[] } & Record<string, unknown>,
  ) {
    super(message);
  }
}

/** HTTP 상태별 사용자 안내 (설계서 9.3 오류 UI) */
export const HTTP_GUIDE: Record<number, string> = {
  400: '입력값을 확인해 주세요.',
  403: '이 작업에 대한 권한이 없습니다.',
  404: '대상을 찾을 수 없습니다. 목록에서 다시 열어 주세요.',
  409: '다른 변경이 먼저 저장되었습니다. 최신값을 확인해 주세요.',
  415: '지원하지 않는 파일 형식입니다.',
  422: '처리 조건을 만족하지 않습니다.',
};
