"""어댑터 공통."""
from __future__ import annotations


class ProviderError(Exception):
    """공급사가 응답하지 못했다(실패 상태, 거절). 다시 물어도 같아 실행 틀이 AI_NO_RESPONSE로 둔다."""


class ProviderRefused(ProviderError):
    """모델이 응답을 거절했다."""

# shortcut: SDK 내부 재시도(max_retries=1, 429, 5xx, 시간 초과)는 예산 호출 수에 잡히지 않는다. 실패한 요청은 토큰 비용이 없고
# L1은 분석당 호출이 1~2회다. 호출이 많아지는 M3A에서 재시도를 게이트웨이로 옮겨 요청마다 센다(PR 11A 버그 검토 4번)


def text_of(parts: list) -> str:
    """보낼 글 조각을 잇는다. 그림 조각은 Vision 역할을 붙일 때 다룬다(L1, L2, L3는 글만 보낸다)."""
    if any(p.kind != "text" for p in parts):
        raise ValueError("이 어댑터는 아직 글 조각만 보낸다")
    return "\n\n".join(p.text or "" for p in parts)
