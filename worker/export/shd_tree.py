"""확정 스냅샷 → `.shdx` 모양 중간 트리 (역설계 가이드 9장 3번, 기능 명세 F-07, 멀티에이전트 8.1 S8).

스냅샷    {"project_name", "system_name", "outdoor": {"model"}, "root": 노드}
노드      {"type": "BRANCH" | "INDOOR", "model"(INDOOR만), "pipe": {"real_m", "elbows", "liquid_mm", "gas_mm"},
           "height_diff_m", "children"(BRANCH만, 정확히 2개)}. pipe는 부모에서 이 노드까지의 구간이다.
          liquid_mm, gas_mm, height_diff_m은 없어도 된다. 관경은 LATS가 자동 선정으로 다시 정하는 자리값이다.
만드는 것 캐스케이드와 균형형 Y 분기 트리만. 헤더 분기관은 빈 포트 때문에 System Check가 실패해 만들지 않는다.
고정값    부속 0개, 프로젝트 경로 C:\\LATS\\HVAC, sVer 1.9.14.0, 분기관 모델 PBL-1601H2(자리값),
          실외기 m_dChildCount 2(LATS 내보내기 관찰값). 실외기 m_sCOMBINATION, m_strUnitID, System m_iODUType과
          장비 노드 m_iCheckCode는 카탈로그 값을 받고 안 받으면 템플릿 값(MULTI V i)이고 조합은 실외기 모델이다.
템플릿    shd_template.json. LATS 1.9.13.23이 내보낸 test_A.shdx의 노드 값에서 개인 경로와 로그를 지웠다.
"""
from __future__ import annotations

import copy
import itertools
import json
import math
from pathlib import Path
from typing import Any

from .shd_archive import MAX_DEPTH

TEMPLATE = json.loads((Path(__file__).with_name("shd_template.json")).read_text(encoding="utf-8"))

NEUTRAL_PATH = "C:\\LATS\\HVAC"
PROGRAM_VERSION = "1.9.14.0"
BRANCH_MODEL = "PBL-1601H2"
OUTDOOR_CHILD_COUNT = 2            # 가이드 9장: 실외기는 자식 1개여도 LATS 내보내기에서 2. 원인 미확인이라 관찰값을 쓴다
BRANCH_FITTING_M = 0.5             # 분기관으로 들어가는 구간의 상당장 가산
ELBOW_EQ_M = {6.35: 0.16, 9.52: 0.18}
ELBOW_EQ_DEFAULT_M = 0.18          # 관경 미확정이거나 9.52 mm보다 큰 액관 (LATS 값 관찰 전)
UNIT_TYPE = {"OUTDOOR": 0, "BRANCH": 2, "INDOOR": 3, "ROOM": 4}
F32_MAX = 3.4028234663852886e38
I32_MAX = 2**31 - 1


class SnapshotError(ValueError):
    """스냅샷이 생성 조건(연결, 길이, 엘보 수, 트리 모양)에 어긋남. 파일을 만들지 않는다."""


def equivalent_length(real_m: float, elbows: int, liquid_mm: float | None, into_branch: bool) -> float:
    """상당장 = 실제 길이 + 엘보 수 × 액관별 등가길이 + 분기관 0.5 m (test_A: 13.7 + 3 × 0.18 + 0.5 = 14.74)."""
    eq = ELBOW_EQ_M.get(liquid_mm, ELBOW_EQ_DEFAULT_M) if liquid_mm is not None else ELBOW_EQ_DEFAULT_M
    return real_m + elbows * eq + (BRANCH_FITTING_M if into_branch else 0.0)


def build_tree(snap: dict, *, outdoor_combination: str | None = None, outdoor_unit_id: str | None = None,
               type_code: int | None = None, ratings: dict[tuple[str, str], dict] | None = None) -> dict:
    """스냅샷 → 중간 트리. 어긋나면 SnapshotError. 실외기 값은 카탈로그에서 받는다(시리즈마다 다르다)."""
    if not isinstance(snap, dict) or not isinstance(snap.get("outdoor"), dict):
        raise SnapshotError("스냅샷과 outdoor는 객체여야 함")
    model = _text(snap["outdoor"].get("model"), "outdoor.model")
    system_name = _text(snap.get("system_name"), "system_name")
    project = copy.deepcopy(TEMPLATE["ProjectInfo"])
    project.update(m_strPJTPath=NEUTRAL_PATH, m_strPJTName=str(snap.get("project_name") or ""),
                   sVer=PROGRAM_VERSION)
    system = copy.deepcopy(TEMPLATE["System"])
    system["m_sSystemName"] = system_name

    odu = _node("OUTDOOR", model)
    ratings = ratings or {}
    odu.update(ratings.get((model, "OUTDOOR_UNIT"), {}))
    odu.update(m_sCOMBINATION=outdoor_combination or model, m_sSystemName=system_name, m_dDepth=0, m_dChildNum=0,
               m_dChildCount=OUTDOOR_CHILD_COUNT)
    tags = itertools.count(1)                         # 실내기 태그 "1", "2", ... (트리 순서)
    powers = []
    first = _build(snap.get("root"), depth=1, child_num=0, tags=tags, branches=itertools.count(1), path="root",
                   level=1, ratings=ratings, powers=powers)
    # 템플릿의 전력값이 섞이지 않도록 모든 실내기의 정격 전력을 알 때만 합계를 갱신한다.
    if None not in powers:
        system["m_fTotalIndoorPower"] = _number(math.fsum(powers), "m_fTotalIndoorPower")
    odu["Child"] = {f"0_{first['m_strUnitID']}": first}
    if outdoor_unit_id is not None:
        odu["m_strUnitID"] = outdoor_unit_id
    if type_code is not None:
        system["m_iODUType"] = type_code
        _set_check_code(odu, type_code)
    system["UnitObject"] = odu
    return {"ProjectInfo": project, f"000_{system_name}": system}


def _build(n: Any, depth: int, child_num: int, tags, branches, path: str, level: int, ratings: dict, powers: list) -> dict:
    """level은 실외기 아래 몇 번째 단인지다. 방 노드가 level + 1이므로 역읽기 깊이 한도 안에 들어야 한다."""
    if not isinstance(n, dict):
        raise SnapshotError(f"{path}: 노드가 없음 (모든 실내기는 배관으로 실외기에 이어져야 함)")
    if level + 1 > MAX_DEPTH:
        raise SnapshotError(f"{path}: 트리가 너무 깊음 (역읽기 한도 {MAX_DEPTH}단)")
    kind = n.get("type")
    children = n.get("children", [])
    if not isinstance(children, list):
        raise SnapshotError(f"{path}.children: 목록이어야 함 ({children!r})")
    if kind == "BRANCH":
        if len(children) != 2:
            raise SnapshotError(f"{path}: Y 분기관의 자식은 2개여야 함 ({len(children)}개). 헤더는 만들지 않음")
        node = _node("BRANCH", BRANCH_MODEL)
        node["m_strUnitID"] = f"BRANCH-{next(branches)}"   # 템플릿 ID를 그대로 두면 모든 분기관이 같은 ID가 된다
    elif kind == "INDOOR":
        if children:
            raise SnapshotError(f"{path}: 실내기 아래에 다른 장비를 둘 수 없음")
        model = _text(n.get("model"), f"{path}.model")
        node = _node("INDOOR", model)
        specs = ratings.get((model, "INDOOR_UNIT"), {})
        node.update(specs)
        powers.append(_number(specs["m_fRatedPower"], f"{path}.m_fRatedPower") if "m_fRatedPower" in specs else None)
        tag = str(next(tags))
        node.update(m_sUserTag=tag, m_strSubstitute=tag, m_strUnitID=f"MIDU_{tag}")
    else:
        raise SnapshotError(f"{path}: type은 BRANCH나 INDOOR여야 함 ({kind!r})")

    pipe = n.get("pipe")
    if not isinstance(pipe, dict):
        raise SnapshotError(f"{path}.pipe: 객체여야 함 ({pipe!r})")
    real = _number(pipe.get("real_m"), f"{path}.pipe.real_m")
    elbows = pipe.get("elbows")
    if not isinstance(elbows, int) or isinstance(elbows, bool) or not 0 <= elbows <= I32_MAX:
        raise SnapshotError(f"{path}.pipe.elbows: 0 이상 int32 정수여야 함 ({elbows!r})")
    for k in ("liquid_mm", "gas_mm"):
        if pipe.get(k) is not None and round(_number(pipe[k], f"{path}.pipe.{k}"), 2) <= 0:
            raise SnapshotError(f"{path}.pipe.{k}: 소수 둘째 자리까지 양수여야 함 ({pipe[k]})")
    liquid = pipe.get("liquid_mm")
    node["Pipe"].update(m_fRealPipeLength=real, m_dElbowCount=elbows,
                        m_fPipeLength=equivalent_length(real, elbows, liquid, into_branch=kind == "BRANCH"))
    if liquid is not None:
        node["m_strLiquidDiameter"] = f"{liquid:.2f}"
    if pipe.get("gas_mm") is not None:
        node["m_strGasDiameter"] = f"{pipe['gas_mm']:.2f}"
    if n.get("height_diff_m") is not None:
        node["m_fHeightDiff"] = _number(n["height_diff_m"], f"{path}.height_diff_m", allow_negative=True)
    node.update(m_dDepth=depth, m_dChildNum=child_num, m_dChildCount=2 if kind == "BRANCH" else 1)

    if kind == "BRANCH":
        # 가이드 9장: 분기관의 k번째 자식 깊이 = 분기관 깊이 + 1 + k
        kids = [_build(c, depth + 1 + k, k, tags, branches, f"{path}.children[{k}]", level + 1, ratings, powers)
                for k, c in enumerate(children)]
        node["Child"] = {f"{k}_{c['m_strUnitID']}": c for k, c in enumerate(kids)}
    else:
        room = _node("ROOM", "Room")
        room.update(m_dDepth=depth, m_dChildNum=0, m_dChildCount=0, m_fHeightDiff=node["m_fHeightDiff"])
        # 실내기만 실외기 기준 거리를 방향과 나눠 쓴다. 방은 기존 높이를 유지한다.
        if n.get("height_diff_m") is not None:
            height = node["m_fHeightDiff"]
            node.update(m_fHeightDiff=abs(height), m_iHeightDiv=int(height > 0))
        node["Child"] = {"0_": room}                    # 실내기마다 방 노드 정확히 1개
    return node


def _set_check_code(node: dict, code: int) -> None:
    node["m_iCheckCode"] = code
    for child in node.get("Child", {}).values():
        _set_check_code(child, code)


def _node(kind: str, model: str) -> dict:
    node = copy.deepcopy(TEMPLATE[kind])
    node["m_strUnitModelName"] = model
    node["m_dUnitType"] = UNIT_TYPE[kind]
    if kind in ("OUTDOOR", "INDOOR"):
        node["Accessories"] = []                        # 부속 수량 저장 위치를 몰라 0개로 쓴다 (가이드 A.6)
    return node


def _text(v: Any, name: str) -> str:
    if not isinstance(v, str) or not v.strip():
        raise SnapshotError(f"{name}: 비어 있음")
    return v.strip()


def _number(v: Any, name: str, allow_negative: bool = False) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise SnapshotError(f"{name}: 숫자가 아님 ({v!r})")
    try:
        finite = math.isfinite(v)
    except OverflowError:                               # float보다 큰 정수
        finite = False
    if not finite:
        raise SnapshotError(f"{name}: 숫자가 아님 또는 너무 큼 ({v!r})")
    if v < 0 and not allow_negative:
        raise SnapshotError(f"{name}: 음수 ({v})")
    if abs(v) > F32_MAX / 2:                           # 상당장 가산 뒤에도 float32에 들어가게 여유를 둔다
        raise SnapshotError(f"{name}: float32로 저장할 수 없는 크기 ({v})")
    return float(v)
