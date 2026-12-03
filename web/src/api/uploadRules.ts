import type { DocumentRole } from './contracts';

/**
 * 업로드 규칙 (백엔드 PR 9 A02A · A02 계약). 화면은 A02A를 부르기 전에 이 규칙으로 막고, Mock은 같은 규칙으로 서버처럼 답한다.
 */
export const MAX_UPLOAD_BYTES = 52_428_800; // 50 MiB

/** 역할별로 받는 확장자. .xls는 받지 않는다 */
export const ROLE_EXTENSIONS: Record<DocumentRole, readonly string[]> = {
  DRAWING: ['dwg', 'dxf'],
  BOQ: ['xlsx', 'pdf'],
  SPEC: ['pdf', 'hwp', 'hwpx'],
  NOTICE: ['pdf', 'hwp', 'hwpx'],
};

export const ROLE_LABEL: Record<DocumentRole, string> = { DRAWING: '설비 도면', BOQ: '내역서', SPEC: '시방서', NOTICE: '공고문' };

export const extOf = (fileName: string) => (fileName.includes('.') ? fileName.split('.').pop()!.toLowerCase() : '');

/** <input accept>에 넣을 값 (예: .xlsx,.pdf) */
export const acceptFor = (role: DocumentRole) => ROLE_EXTENSIONS[role].map((e) => '.' + e).join(',');

/** 서버가 확장자로 정하는 서명 PUT의 Content-Type (Mock용) */
export function contentTypeFor(fileName: string) {
  const ext = extOf(fileName);
  if (ext === 'pdf') return 'application/pdf';
  if (ext === 'xlsx') return 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';
  return 'application/octet-stream';
}

/** 올릴 수 없으면 사용자 안내 문구, 올릴 수 있으면 null */
export function uploadProblem(fileName: string, size: number, role: DocumentRole): string | null {
  const allowed = ROLE_EXTENSIONS[role];
  if (!allowed.includes(extOf(fileName))) {
    const hint = extOf(fileName) === 'xls' ? ' XLS는 XLSX로 저장해서 올려 주세요.' : '';
    return `${ROLE_LABEL[role]}는 ${allowed.map((e) => e.toUpperCase()).join(', ')} 파일만 올릴 수 있습니다.${hint}`;
  }
  if (size <= 0) return '내용이 없는 파일입니다. 다른 파일을 골라 주세요.';
  if (size > MAX_UPLOAD_BYTES) return '50 MB 이하 파일만 올릴 수 있습니다.';
  return null;
}
