"""MS 골격의 고정 계통. 첫 분석이 이 계통을 `system_graph`에 저장하고 출력은 이것으로 `.shd`를 만든다.

shortcut: 도면과 무관한 고정 계통이다. PR 12(S3, S4 계통 추출)가 실제 계통으로 바꾼다.
모양은 shd_tree.build_tree의 스냅샷이다: 실외기 1대, 분기관 2개, 실내기 3대(캐스케이드).
"""
SYSTEM_KEY = "SKELETON-1"


def _idu(model: str, real: float, elbows: int, liquid: float = 6.35) -> dict:
    return {"type": "INDOOR", "model": model, "pipe": {"real_m": real, "elbows": elbows, "liquid_mm": liquid}}


def _br(real: float, elbows: int, a: dict, b: dict) -> dict:
    return {"type": "BRANCH", "pipe": {"real_m": real, "elbows": elbows, "liquid_mm": 9.52}, "children": [a, b]}


SNAPSHOT = {
    "project_name": "합성 캐스케이드", "system_name": "Multi V 1", "outdoor": {"model": "RPUW082X9V"},
    "root": _br(13.7, 3, _idu("RNW100PA2S", 6.7, 2, 9.52),
                _br(4.0, 1, _idu("RNW0721C2S", 3.5, 0), _idu("RNW0721C2S", 2.25, 4))),
}
