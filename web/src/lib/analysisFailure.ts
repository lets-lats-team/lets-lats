import type { AnalysisErrorCode, AnalysisState, KnownAnalysisErrorCode } from '../api/contracts';

/**
 * 판독 실패 안내 (A04 errorCode 설명 기준).
 * 코드마다 다시 올리는 방법이 다르다. 모르는 코드는 일반 문구에 코드를 괄호로 붙인다(서버가 새 값을 더할 수 있다)
 */
const GUIDE: Partial<Record<KnownAnalysisErrorCode, { full: string; short: string }>> = {
  DWG_CONVERSION_FAILED: {
    full: 'DWG를 변환하지 못했습니다. 같은 개정본을 CAD에서 DXF로 저장해 다시 올려 주세요.',
    short: 'DWG 변환 실패 · DXF로 다시 올려 주세요',
  },
  DXF_READ_FAILED: {
    full: '도면을 읽지 못했습니다. CAD에서 다른 DXF 판(예: 2018)으로 저장해 다시 올려 주세요.',
    short: '도면을 읽지 못함 · 다른 DXF 판으로 다시 올려 주세요',
  },
  UNSUPPORTED_DRAWING: {
    full: 'DWG나 DXF 파일만 판독할 수 있습니다.',
    short: 'DWG · DXF 파일만 판독할 수 있음',
  },
  SOURCE_CHANGED: {
    full: '등록한 뒤 원본 파일이 바뀌었습니다. 도면을 다시 등록해 주세요.',
    short: '등록 뒤 원본이 바뀜 · 도면을 다시 등록해 주세요',
  },
  WORKER_ERROR: {
    full: '서버 처리 중 오류가 났습니다. 잠시 뒤 다시 판독해 주세요.',
    short: '서버 오류 · 잠시 뒤 다시 판독해 주세요',
  },
};

const known = (code: AnalysisErrorCode | null | undefined) => (code ? GUIDE[code as KnownAnalysisErrorCode] : undefined);

/** 화면 본문용 안내 문장 */
export function failureMessage(code: AnalysisErrorCode | null | undefined): string {
  return known(code)?.full ?? (code ? `판독에 실패했습니다 (${code}).` : '판독에 실패했습니다.');
}

/** 작업 목록 카드처럼 좁은 자리용 한 줄 */
export function failureShort(code: AnalysisErrorCode | null | undefined): string {
  return known(code)?.short ?? '판독 실패 · 작업 등록에서 원인 확인';
}

/**
 * 서버가 WORKER_ERROR로 다시 판독하는 중이면 "서버 오류로 다시 판독하는 중(2/3)". 아니면 null.
 * RUNNING이고 WORKER_ERROR이고 attemptNo가 2 이상일 때만 보인다
 */
export function retryNote(a: { state: AnalysisState | string; errorCode?: AnalysisErrorCode | null; attemptNo?: number; maxAttempts?: number } | null | undefined): string | null {
  if (!a || a.state !== 'RUNNING' || a.errorCode !== 'WORKER_ERROR' || !a.attemptNo || a.attemptNo < 2) return null;
  return `서버 오류로 다시 판독하는 중(${a.attemptNo}/${a.maxAttempts ?? '?'})`;
}
