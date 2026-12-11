import type { DocSourceRef, DocumentMeta, Verdict } from '../api/contracts';

/** 문서 대조 판정 이름. 판정은 검토 상태(미확인 · 확정 · 보류)와 따로 보인다 */
export const VERDICT_LABEL: Record<Verdict, string> = {
  MATCH: '일치', DIFFERENT: '차이', CONDITION_UNMET: '조건 미충족 후보', NOT_COMPARABLE: '비교 보류',
};
/** 판정 표시 색(기존 .jd 클래스) */
export const VERDICT_CLASS: Record<Verdict, string> = { MATCH: 'j-m', DIFFERENT: 'j-d', CONDITION_UNMET: 'j-c', NOT_COMPARABLE: 'j-n' };
/** 담당자가 먼저 봐야 하는 순서: 차이 → 조건 미충족 → 비교 보류 → 일치 */
export const VERDICT_ORDER: Verdict[] = ['DIFFERENT', 'CONDITION_UNMET', 'NOT_COMPARABLE', 'MATCH'];

/**
 * 원본 위치 한 줄. 문서는 작업에 등록된 파일 이름을 앞에 붙인다(모르면 문서 종류).
 * 예: "공내역서.xlsx · 내역 시트 F27", "시방서.pdf · 12쪽 · 3.2.1", "도면 · M-REF-PIPE · 핸들 6FFD"
 */
export function sourceText(ref: DocSourceRef, docs: Pick<DocumentMeta, 'documentId' | 'fileName'>[] = []): string {
  const file = (id: string | null | undefined, fallback: string) => docs.find((d) => d.documentId === id)?.fileName ?? fallback;
  const join = (...parts: (string | number | null | undefined)[]) => parts.filter((p) => p != null && String(p).trim() !== '').join(' · ');
  switch (ref.kind) {
    case 'XLSX': return join(file(ref.documentId, '내역서'), [ref.sheet, ref.cell].filter(Boolean).join(' '));
    case 'PDF': return join(file(ref.documentId, 'PDF 문서'), ref.page != null ? `${ref.page}쪽` : null, ref.clauseNo, ref.area);
    case 'HWP': return join(file(ref.documentId, 'HWP 문서'), ref.clauseNo, ref.section);
    case 'CAD': return join('도면', ref.layer, ref.handle ? `핸들 ${ref.handle}` : null);
    case 'AI': return join(`AI ${ref.role ?? ''}`.trim(), ref.page != null ? `${ref.page}쪽` : null);
    case 'MANUAL': return join('직접 입력', ref.note);
    default: return '';
  }
}
