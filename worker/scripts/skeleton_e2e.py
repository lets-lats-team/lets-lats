"""골격 경로 시험 (개발 계획 v1.0 7장 MS). HTTP만 써서 업로드부터 `.shd` 내려받기까지 한 번 돈다.

올리기 → 첫 분석 → 레이어 역할을 정해 다시 분석 → 값 확정 → 출력 → 내려받기 순서다. 확정 전에는 출력이 막히는지도 본다.
실행(저장소 루트): uv run --directory worker python scripts/skeleton_e2e.py
환경 변수: BASE_URL(기본 http://127.0.0.1:8080), LATSER_SIGNUP_CODE(API와 같은 가입 코드, 필수),
LATS_DEMO_DWG(있으면 그 도면이고 없으면 합성 DXF),
LATS_DEMO_INPUT(그 도면의 다시 분석 입력 JSON 파일. 예: {"layerRoles": {"M-PIPE": "REFRIGERANT_PIPE"}, "floorHeightM": 3.6}), WAIT_SECONDS(기본 120), SAVE_DIR(있으면 받은 .shd를 그 폴더에 저장)
로그인(PR 8): 실행마다 새 아이디로 가입하고 로그인한 뒤 세션 쿠키와 X-XSRF-TOKEN 헤더로 API를 부른다. S3 주소에는 보내지 않는다.
호스트에서 실행한다. 서명 주소가 브라우저 기준 주소(로컬 http://localhost:9000)로 나오기 때문이다.
"""
import hashlib
import http.cookiejar
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # 저장소 루트에서 worker 패키지를 찾는다

import ezdxf  # noqa: E402

from worker.export.catalog import load_export_catalog  # noqa: E402
from worker.export.shd_archive import read_shd, write_shd  # noqa: E402
from worker.export.shd_tree import UNIT_TYPE, build_tree  # noqa: E402

# Windows의 Python은 localhost를 IPv6부터 시도해 요청마다 약 2초 늦어진다. 측정이 흔들리지 않게 IPv4 주소를 기본으로 쓴다
BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8080").rstrip("/")
WAIT = float(os.environ.get("WAIT_SECONDS", "120"))


COOKIES = http.cookiejar.CookieJar()
API = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(COOKIES))   # API 요청만 쿠키를 쓴다


def call(method: str, url: str, body: dict | None = None, timeout: float = 30, refused: int | None = None) -> dict:
    """refused: 서버가 막아야 하는 요청의 상태 코드. 그 오류 본문을 돌려준다"""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json; charset=UTF-8"} if data else {}
    xsrf = next((c.value for c in COOKIES if c.name == "XSRF-TOKEN"), None)
    if method != "GET" and xsrf:
        headers["X-XSRF-TOKEN"] = xsrf
    req = urllib.request.Request(BASE + url, data=data, method=method, headers=headers)
    try:
        with API.open(req, timeout=timeout) as res:
            raw = res.read()
            require(refused is None, f"{method} {url}: {refused}로 막혀야 하는데 {res.status}")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        if e.code == refused:
            return json.loads(e.read())
        # 오류 본문의 code를 보여 준다. 가입 403(SIGNUP_CODE_INVALID)은 API와 스크립트의 가입 코드가 다르다는 뜻이다
        raise SystemExit(f"실패: {method} {url} → {e.code} {e.read().decode('utf-8', 'replace')[:300]}") from None


def log_in() -> None:
    """가입 코드로 새 아이디를 만들고 로그인한다. 같은 DB에서 여러 번 돌려도 아이디가 겹치지 않는다."""
    code = os.environ.get("LATSER_SIGNUP_CODE", "")
    require(len(code) >= 16, "LATSER_SIGNUP_CODE가 없거나 16자 미만")
    login_id = "e2e-" + uuid.uuid4().hex[:12]
    password = uuid.uuid4().hex
    call("POST", "/api/auth/signup", {"signupCode": code, "loginId": login_id, "password": password, "displayName": "골격 시험"})
    me = call("POST", "/api/auth/login", {"loginId": login_id, "password": password})
    require(me["loginId"] == login_id, "로그인 응답의 아이디가 다름")
    require(any(c.name == "SESSION" for c in COOKIES) and any(c.name == "XSRF-TOKEN" for c in COOKIES),
            "로그인 뒤 SESSION, XSRF-TOKEN 쿠키가 없음")


def require(ok: bool, message: str) -> None:
    """assert는 python -O에서 사라지므로 필수 검사는 직접 실패 종료한다"""
    if not ok:
        raise SystemExit(f"실패: {message}")


def wait_for(what: str, url: str, done: str) -> dict:
    deadline = time.monotonic() + WAIT
    while True:
        left = deadline - time.monotonic()
        require(left > 0, f"{what}: {WAIT:.0f}초 안에 끝나지 않음")
        view = call("GET", url, timeout=max(1.0, min(30.0, left)))
        require(time.monotonic() <= deadline, f"{what}: 응답이 {WAIT:.0f}초 마감 뒤에 옴")
        require(view["state"] != "FAILED", f"{what} 실패: {json.dumps(view, ensure_ascii=False)[:500]}")
        if view["state"] == done:
            return view
        time.sleep(1)


SYNTHETIC_INPUT = {"layerRoles": {"REFRIGERANT": "REFRIGERANT_PIPE", "UNIT": "UNIT_LABEL"}}


def drawing() -> tuple[Path, dict, bool]:
    """도면 파일, 다시 분석할 입력, 합성 도면인지"""
    demo = os.environ.get("LATS_DEMO_DWG")
    if demo:
        require("LATS_DEMO_INPUT" in os.environ, "LATS_DEMO_DWG에는 LATS_DEMO_INPUT이 필요함")
        return Path(demo), json.loads(Path(os.environ["LATS_DEMO_INPUT"]).read_text(encoding="utf-8")), False
    # 실외기에서 5 m 가서 3 m와 4 m로 갈라져 실내기 두 대에 닿는다
    doc = ezdxf.new(units=ezdxf.units.MM)
    doc.appids.new("DVM")
    doc.blocks.new("UNITB").add_circle((0, 0), 50)
    for layer in SYNTHETIC_INPUT["layerRoles"]:
        doc.layers.add(layer)
    msp = doc.modelspace()
    for at, kind in (((0, 0), "OUTDOOR"), ((5000, 3000), "INDOOR"), ((9000, 0), "INDOOR")):
        msp.add_blockref("UNITB", at, dxfattribs={"layer": "UNIT"}).set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, kind)])
    for line in ([(0, 0), (5000, 0)], [(5000, 0), (5000, 3000)], [(5000, 0), (9000, 0)]):
        msp.add_lwpolyline(line, dxfattribs={"layer": "REFRIGERANT"})
    msp.add_text("RNW0721C2S", dxfattribs={"layer": "REFRIGERANT"})
    path = Path(tempfile.mkdtemp()) / "합성 도면.dxf"
    doc.saveas(path)
    return path, SYNTHETIC_INPUT, True


def confirmed_values(items: list[dict], catalog: list[dict]) -> dict[str, dict]:
    """SHD 필수 항목마다 확정할 값. 장비는 후보나 목록의 모델, 나머지는 판독값이다. 못 읽은 값은 시험용 값으로 채운다.

    첫 구간은 판독값과 다른 값으로 고친다. 그대로 확정하면 출력이 확정값을 쓰지 않아도 시험이 통과한다."""
    values = {}
    for item in (i for i in items if i["shdRequired"]):
        value = dict(item["original"])
        match value["valueType"]:
            case "EQUIPMENT":
                models = [m["model"] for m in catalog if m["kind"] == value["elementKind"]]
                candidates = [m["model"] for m in item["modelCandidates"]]
                value["model"] = candidates[0] if candidates else models[len(values) % len(models)]
            case "SEGMENT_LENGTH":
                value.update(lengthM=value["lengthM"] or 1.0, elbowCount=value["elbowCount"] or 0)
            case "SEGMENT_HEIGHT":
                value["heightDiffM"] = value["heightDiffM"] or 0.0
            case "SEGMENT_DIAMETER":
                value.update(liquidMm=value["liquidMm"] or 9.52, gasMm=value["gasMm"] or 15.88)
            case "DRAWING_UNIT":
                value["unit"] = value["unit"] or "MM"
        match item["elementId"], value["valueType"]:
            case "seg-1", "SEGMENT_LENGTH":
                value.update(lengthM=value["lengthM"] + 0.5, elbowCount=value["elbowCount"] + 2)
            case "seg-1", "SEGMENT_HEIGHT":
                value["heightDiffM"] -= 3.25
        values[item["targetKey"]] = value
    return values


def check_shd(data: bytes, key: str, values: dict[str, dict], synthetic: bool, elements: list[dict]) -> None:
    """받은 파일에 확정한 값이 들어 있는지 본다"""
    tree = read_shd(data)                                    # 마지막 바이트까지 다시 읽힌다
    if synthetic:
        def node(kind, seg, **more):
            length = values[f"{key}:seg-{seg}:length"]
            # 구간 2와 3은 높이 차이가 없어 모든 노드가 구간 1만큼 내려간다
            return {"type": kind, "pipe": {"real_m": length["lengthM"], "elbows": length["elbowCount"]}, "height_diff_m": -3.25, **more}
        require([values[f"{key}:seg-{n}:length"]["lengthM"] for n in (1, 2, 3)] == [5.5, 3.0, 4.0], f"구간 길이 {values}")
        expected = {"system_name": key, "outdoor": {"model": values[f"{key}:odu"]["model"]},
                    "root": node("BRANCH", 1, children=[node("INDOOR", n + 1, model=values[f"{key}:idu-{n}"]["model"]) for n in (1, 2)])}
        require(data == write_shd(build_tree(expected, **load_export_catalog().build_kwargs(expected["outdoor"]["model"]))), "SHD가 확정한 값으로 만든 파일과 다름")
    odu = next(s["UnitObject"] for s in tree.values() if "UnitObject" in s)
    # 미리보기에서 부모별 분기 순서를 유지하고 실제 구간 키로 확정값을 찾는다.
    outgoing = {}
    for e in elements:
        if e.get("fromNodeId") and e.get("toNodeId"):
            outgoing.setdefault(e["fromNodeId"], []).append(e)
    found = []
    queue = deque([(odu, "odu", 0.0)])
    while queue:
        parent, start, base = queue.popleft()
        edges = outgoing.get(start, [])
        require(len(edges) == len(parent["Child"]), f"{start} 분기 수 불일치")
        for child, edge in zip(parent["Child"].values(), edges, strict=True):
            found.append(child)
            segment = f"{key}:{edge['elementId']}"
            height = round(base + values[f"{segment}:height"]["heightDiffM"], 3)
            indoor = child["m_dUnitType"] == UNIT_TYPE["INDOOR"]
            expected = abs(height) if indoor else height
            require(abs(child["m_fHeightDiff"] - expected) <= 0.01, f"{segment} 고저차 {child['m_fHeightDiff']} / 예상 {expected}")
            if indoor:
                require(child["m_iHeightDiv"] == int(height > 0), f"{segment} 실내기 방향 오류")
            else:
                queue.append((child, edge["toNodeId"], height))
    # 파일은 32비트 실수라 허용 오차 0.01 m로 본다
    pipes = sorted((n["Pipe"]["m_fRealPipeLength"], n["Pipe"]["m_dElbowCount"]) for n in found)
    wanted = sorted((v["lengthM"], v["elbowCount"]) for v in values.values() if v["valueType"] == "SEGMENT_LENGTH")
    require(len(pipes) == len(wanted) and all(abs(p[0] - w[0]) <= 0.01 for p, w in zip(pipes, wanted))
            and sorted(p[1] for p in pipes) == sorted(w[1] for w in wanted), f"구간 {pipes} / 확정 {wanted}")
    models = [odu["m_strUnitModelName"]] + [n["m_strUnitModelName"] for n in found if n["m_dUnitType"] == UNIT_TYPE["INDOOR"]]
    wanted = [v["model"] for v in values.values() if v["valueType"] == "EQUIPMENT"]
    require(sorted(models) == sorted(wanted), f"모델 {models} / 확정 {wanted}")


def main() -> None:
    times = {}
    src, second_input, synthetic = drawing()
    print(f"입력: {src.name} ({src.stat().st_size}바이트), 주소: {BASE}")
    log_in()
    project = call("POST", "/api/projects", {"name": "골격 경로 시험"})["projectId"]

    t0 = time.monotonic()                                    # 측정은 업로드 주소 요청부터
    ticket = call("POST", f"/api/projects/{project}/uploads", {
        "fileName": src.name, "contentType": "application/octet-stream", "fileSize": src.stat().st_size, "role": "DRAWING"})
    put = urllib.request.Request(ticket["uploadUrl"], data=src.read_bytes(), method="PUT", headers=ticket["headers"])
    with urllib.request.urlopen(put, timeout=120) as res:
        require(res.status == 200, f"서명 PUT {res.status}")
    document = call("POST", f"/api/projects/{project}/documents", {
        "objectKey": ticket["objectKey"], "fileName": src.name, "role": "DRAWING", "requestId": str(uuid.uuid4())})["documentId"]
    analysis = call("POST", f"/api/projects/{project}/analyses",
                    {"drawingId": document, "requestId": str(uuid.uuid4())})["analysisId"]
    times["올림부터 분석 요청까지"] = time.monotonic() - t0

    t1 = time.monotonic()
    view = wait_for("분석", f"/api/analyses/{analysis}", "REVIEW")
    times["분석 요청부터 REVIEW까지"] = time.monotonic() - t1
    require(view["stage"] == "LAYER_ROLES", f"stage {view['stage']}")
    layers = {layer["name"]: layer for layer in view["layers"]}
    require(bool(layers), "레이어 목록이 비었음")
    if synthetic:
        pipe = layers.get("REFRIGERANT") or {}
        require(pipe.get("entityCounts") == {"LWPOLYLINE": 3, "TEXT": 1}, f"합성 레이어 개체 수 {pipe.get('entityCounts')}")
        require(pipe.get("textSamples") == ["RNW0721C2S"], f"합성 레이어 글자 예시 {pipe.get('textSamples')}")
    print(f"첫 분석 REVIEW: 레이어 {len(layers)}개")
    # 합성 DXF에는 층 표기가 없어 null이 정상이다. 시연 DWG의 값은 사람이 확인한다
    print("층 수 제안:", (view.get("suggestedInputs") or {}).get("floorCount"))

    def export(analysis_id, system_key, version, refused=None):
        return call("POST", f"/api/analyses/{analysis_id}/exports", {
            "format": "SHD", "systemKey": system_key, "reviewVersion": version, "targetVersion": "1.9.14.0",
            "requestId": str(uuid.uuid4())}, refused=refused)

    problem = export(analysis, view["systems"][0]["systemKey"], view["reviewVersion"], refused=409)
    require(problem["code"] == "ANALYSIS_NOT_READY", f"역할을 정하기 전 출력 요청 {problem}")

    t2 = time.monotonic()
    analysis = call("POST", f"/api/projects/{project}/analyses",
                    {"drawingId": document, "requestId": str(uuid.uuid4()), **second_input})["analysisId"]
    view = wait_for("다시 분석", f"/api/analyses/{analysis}", "REVIEW")
    times["역할을 정한 분석"] = time.monotonic() - t2
    # 이어지지 않은 계통에는 구간이 없다
    system = next((s for s in view["systems"] if s["segmentCount"]), None)
    require(system is not None, f"실외기부터 이어진 계통이 없음 (계통 {len(view['systems'])}개)")
    key = system["systemKey"]
    items, cursor = [], ""
    while cursor is not None:
        page = call("GET", f"/api/analyses/{analysis}?" + urllib.parse.urlencode({"systemKey": key, "limit": 200, **({"cursor": cursor} if cursor else {})}))
        if not cursor:
            elements = page["preview"]["elements"]
        items += page["reviewItems"]
        cursor = page["nextCursor"]
    values = confirmed_values(items, call("GET", "/api/catalog/models"))
    print(f"다시 분석 REVIEW: 계통 {len(view['systems'])}개, {key} "
          f"(실내기 {system['indoorUnitCount']}대, 구간 {system['segmentCount']}개, SHD 필수 {len(values)}개)")

    problem = export(analysis, key, view["reviewVersion"], refused=422)
    require(problem["code"] == "SHD_REQUIRED_UNCONFIRMED" and len(problem["items"]) == len(values), f"확정 전 출력 요청 {problem}")
    version = call("PATCH", f"/api/analyses/{analysis}/reviews", {"reviewVersion": view["reviewVersion"], "items": [
        {"action": "CONFIRM", "itemId": i["itemId"], "value": values[i["targetKey"]], "reason": "골격 시험"}
        for i in items if i["targetKey"] in values]})["reviewVersion"]

    t3 = time.monotonic()
    ready = wait_for("출력", f"/api/exports/{export(analysis, key, version)['exportId']}", "READY")
    times["출력 요청부터 READY까지"] = time.monotonic() - t3

    with urllib.request.urlopen(ready["downloadUrl"], timeout=60) as res:
        data = res.read()
        disposition = res.headers.get("Content-Disposition", "")
    check_shd(data, key, values, synthetic, elements)
    actual = hashlib.sha256(data).hexdigest()
    require(actual == ready["sha256"], f"SHA-256 {actual} / A07 {ready['sha256']}")
    require(disposition.startswith("attachment"), f"Content-Disposition {disposition}")
    times["업로드부터 내려받기까지"] = time.monotonic() - t0

    print(f"READY: {ready['fileName']} {len(data)}바이트, SHA-256 {actual[:16]}… 확정한 값과 같음")
    if os.environ.get("SAVE_DIR"):                           # LATS에서 열어 볼 때만 파일로 남긴다
        saved = Path(os.environ["SAVE_DIR"]) / ready["fileName"]
        saved.parent.mkdir(parents=True, exist_ok=True)
        saved.write_bytes(data)
        print(f"저장: {saved}")
    for name, sec in times.items():
        print(f"  {name}: {sec:.1f}초")
    print("골격 경로 시험 통과")


if __name__ == "__main__":
    main()
