"""워커의 RoleContext (계약 1.2). 엔진이 만들어 역할 모듈에 넘긴다. DB를 바꾸지 않는다."""
from __future__ import annotations

from pathlib import Path
from uuid import UUID

from worker.roles.contract import RoleLimits


class WorkerContext:
    def __init__(self, analysis_id: UUID, layers: list[dict], limits: RoleLimits):
        self.analysis_id = analysis_id
        self._layers, self._limits = layers, limits

    def layer_summary(self) -> list[dict]:
        return self._layers

    def limits(self) -> RoleLimits:
        return self._limits

    def count_tokens(self, text: str) -> int:
        # shortcut: 글자 1개를 토큰 1개로 넉넉히 센다(한글은 글자당 1토큰 안팎이라 적게 세지 않는다). 긴 문서를 나누는 L3 연결에서 공급사 기준으로 바꾼다
        return len(text)

    def document_path(self, document_id: UUID) -> Path:
        raise NotImplementedError("L1은 원본 파일을 읽지 않는다. 문서 역할을 붙일 때 만든다")

    def put_image(self, png: bytes, name: str) -> str:
        raise NotImplementedError("Vision 역할을 붙일 때 만든다")

    def sheet_decisions(self, document_id: UUID) -> dict[int, str]:
        return {}      # E1 시트 결정은 doc_pipeline이 문서 컨텍스트로 넘긴다
