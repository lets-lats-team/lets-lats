/**
 * AI 외부 전송 안내. 고르는 값이 아니라 작업을 만들면 동의한 것으로 보고 A01 aiEnabled를 항상 true로 보낸다.
 * 실제로 보내는 것(L1 레이어 · L4 장비 형식 이름 · 문서 글)에 맞춘 설명이다. 도면 파일은 보내지 않는다.
 * off: 선택할 수 있던 때 끄고 만든 작업. 바꾸는 API가 없어 AI를 쓰지 않는다
 */
export function AiNotice({ off = false }: { off?: boolean }) {
  return (
    <div className="aibox" role="note" aria-label="AI 외부 전송 안내">
      <div>
        <b>AI 외부 전송 안내</b>
        {off
          ? <div className="mut12">이 작업은 AI 외부 전송을 끄고 만들어 AI를 쓰지 않습니다. AI 판독을 쓰려면 새 작업을 만들어 주세요.</div>
          : <div className="mut12">
            작업을 만들면 판독을 위해 아래 내용을 외부 AI로 보내는 데 동의한 것으로 봅니다.
            <ul className="ai-sent">
              <li><b>보내는 것</b> 레이어 이름, 개체 수, 도면의 글자 일부(장비 형식 이름 포함), 올린 내역서 · 시방서 · 공고문의 글</li>
              <li><b>보내지 않는 것</b> 도면 파일</li>
            </ul>
          </div>}
      </div>
    </div>
  );
}
