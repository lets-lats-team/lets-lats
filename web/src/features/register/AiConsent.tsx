/** 실제로 보내는 것(L1 레이어 · L4 장비 형식 이름 · 문서 글)에 맞춘 설명. 도면 파일은 보내지 않는다 */
export const AI_CONSENT_NOTE =
  '켜면 레이어 이름, 개체 수, 도면의 글자 일부(장비 형식 이름 포함)를 외부 AI로 보냅니다. 내역서, 시방서, 공고문을 올리면 그 안의 글도 보냅니다. 도면 파일은 보내지 않습니다. 꺼도 판독과 직접 입력은 모두 쓸 수 있습니다.';

/**
 * AI 외부 전송 동의 스위치 (A01 aiEnabled).
 * - locked: 작업이 생긴 뒤. 바꾸는 API가 없어 읽기 전용으로 보인다
 * - checked가 null이면 값을 읽는 중(A11)이라 값을 보이지 않는다
 */
export function AiConsent({ checked, locked = false, disabled = false, hint = '기본은 꺼짐입니다. 작업을 만든 뒤에는 바꿀 수 없습니다.', onChange }: {
  checked: boolean | null;
  /** 아직 바꿀 수 있을 때 설명 앞에 붙는 문장 */
  hint?: string;
  locked?: boolean;
  disabled?: boolean;
  onChange?: (next: boolean) => void;
}) {
  return (
    <div className="aibox">
      <div style={{ flex: 1 }}>
        <b>AI 외부 전송 동의</b>
        <div className="mut12">
          {locked
            ? checked === null ? '작업의 AI 동의 값을 불러오는 중입니다.'
              : `${checked ? '켜짐' : '꺼짐'} · 작업을 만들 때 정한 값이라 바꿀 수 없습니다.`
            : hint}
          {' '}{AI_CONSENT_NOTE}
        </div>
      </div>
      {checked !== null && (
        <button type="button" className="switch" role="switch" aria-checked={checked} aria-label="AI 외부 전송 동의"
          aria-readonly={locked || undefined} disabled={locked || disabled} onClick={() => onChange?.(!checked)} />
      )}
    </div>
  );
}
