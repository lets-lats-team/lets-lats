"""MS 골격의 고정 계통. 첫 분석이 이 계통을 `system_graph`에 저장하고 출력은 이것으로 `.shd`를 만든다.

shortcut: 도면과 무관한 고정 계통이다. PR 12(S3, S4 계통 추출)가 실제 계통으로 바꾼다.
모양은 shd_tree.build_tree의 스냅샷이다: 실외기 1대, 분기관 2개, 실내기 3대(캐스케이드).
모델은 북미판 1.9.14.0 선택 창 목록에 있는 이름만 쓴다(MULTI V i 프리미엄, 실내기는 4Way 듀얼베인).
목록에 없는 국내형 이름(예: RNW0721C2S)은 System Check에서 "이 실내기는 연결할 수 없습니다"가 된다.
"""
SYSTEM_KEY = "SKELETON-1"


def _idu(model: str, real: float, elbows: int, liquid: float = 6.35) -> dict:
    return {"type": "INDOOR", "model": model, "pipe": {"real_m": real, "elbows": elbows, "liquid_mm": liquid}}


def _br(real: float, elbows: int, a: dict, b: dict) -> dict:
    return {"type": "BRANCH", "pipe": {"real_m": real, "elbows": elbows, "liquid_mm": 9.52}, "children": [a, b]}


SNAPSHOT = {
    "project_name": "합성 캐스케이드", "system_name": "Multi V 1", "outdoor": {"model": "RPUW082X9V"},
    "root": _br(13.7, 3, _idu("RNW100PA2S", 6.7, 2, 9.52),
                _br(4.0, 1, _idu("RNW072PA2S", 3.5, 0), _idu("RNW072PA2S", 2.25, 4))),
}
