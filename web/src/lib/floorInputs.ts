/**
 * 수직 구간 계산 입력(A03 floorCount · floorHeightM) 검사.
 * 둘 다 선택 입력이다. 비우면 null(요청에서 뺀다)이고, 빈 문자열 · 0 · NaN은 보내지 않는다
 */
export interface Parsed { value: number | null; error: string | null }

const blank = (text: string) => text.trim() === '';

/** 층 수: 1 이상 정수 */
export function parseFloorCount(text: string): Parsed {
  if (blank(text)) return { value: null, error: null };
  const n = Number(text.trim());
  if (!Number.isInteger(n) || n < 1) return { value: null, error: '층 수는 1 이상 정수로 입력해 주세요.' };
  return { value: n, error: null };
}

/** 층고(m): 0보다 큰 수, 소수 허용 */
export function parseFloorHeight(text: string): Parsed {
  if (blank(text)) return { value: null, error: null };
  const n = Number(text.trim());
  if (!Number.isFinite(n) || n <= 0) return { value: null, error: '층고는 0보다 큰 m 값으로 입력해 주세요.' };
  return { value: n, error: null };
}

export function parseInstallationHeight(text: string): Parsed {
  if (blank(text)) return { value: null, error: null };
  const n = Number(text.trim());
  if (!Number.isFinite(n) || n < 0) return { value: null, error: '설치 높이는 0 이상인 숫자로 입력해 주세요.' };
  return { value: n, error: null };
}

/** A03 본문에 넣을 값. 비어 있거나 잘못된 값은 키째 뺀다 */
export function floorBody(count: Parsed, height: Parsed): { floorCount?: number; floorHeightM?: number } {
  return {
    ...(count.value != null ? { floorCount: count.value } : {}),
    ...(height.value != null ? { floorHeightM: height.value } : {}),
  };
}
