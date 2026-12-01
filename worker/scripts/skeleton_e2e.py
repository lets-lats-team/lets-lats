"""골격 경로 시험 (개발 계획 v1.0 7장 MS). HTTP만 써서 업로드부터 `.shd` 내려받기까지 한 번 돈다.

실행(저장소 루트): uv run --directory worker python scripts/skeleton_e2e.py
환경 변수: BASE_URL(기본 http://127.0.0.1:8080), LATS_DEMO_DWG(있으면 그 도면이고 없으면 합성 DXF), WAIT_SECONDS(기본 120)
호스트에서 실행한다. 서명 주소가 브라우저 기준 주소(로컬 http://localhost:9000)로 나오기 때문이다.
"""
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # 저장소 루트에서 worker 패키지를 찾는다

import ezdxf  # noqa: E402

from worker.export import skeleton  # noqa: E402
from worker.export.shd_archive import read_shd, write_shd  # noqa: E402
from worker.export.shd_tree import build_tree  # noqa: E402

# Windows의 Python은 localhost를 IPv6부터 시도해 요청마다 약 2초 늦어진다. 측정이 흔들리지 않게 IPv4 주소를 기본으로 쓴다
BASE = os.environ.get("BASE_URL", "http://127.0.0.1:8080").rstrip("/")
WAIT = float(os.environ.get("WAIT_SECONDS", "120"))


def call(method: str, url: str, body: dict | None = None, timeout: float = 30) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + url, data=data, method=method,
                                 headers={"Content-Type": "application/json; charset=UTF-8"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.loads(res.read())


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


SYNTHETIC_LAYER = "REFRIGERANT"


def drawing() -> tuple[Path, bool]:
    demo = os.environ.get("LATS_DEMO_DWG")
    if demo:
        return Path(demo), False
    doc = ezdxf.new()
    msp = doc.modelspace()
    doc.layers.add(SYNTHETIC_LAYER)
    msp.add_lwpolyline([(0, 0), (1000, 0), (1000, 500)], dxfattribs={"layer": SYNTHETIC_LAYER})
    msp.add_text("RNW0721C2S", dxfattribs={"layer": SYNTHETIC_LAYER})
    path = Path(tempfile.mkdtemp()) / "합성 도면.dxf"
    doc.saveas(path)
    return path, True


def main() -> None:
    times = {}
    src, synthetic = drawing()
    print(f"입력: {src.name} ({src.stat().st_size}바이트), 주소: {BASE}")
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
        pipe = layers.get(SYNTHETIC_LAYER) or {}
        require(pipe.get("entityCounts") == {"LWPOLYLINE": 1, "TEXT": 1}, f"합성 레이어 개체 수 {pipe.get('entityCounts')}")
        require(pipe.get("textSamples") == ["RNW0721C2S"], f"합성 레이어 글자 예시 {pipe.get('textSamples')}")
    require(len(view["systems"]) == 1, f"계통 수 {len(view['systems'])}")
    system = view["systems"][0]
    require((system["systemKey"], system["indoorUnitCount"], system["segmentCount"]) == (skeleton.SYSTEM_KEY, 3, 5),
            f"고정 계통 요약 {system}")
    print(f"REVIEW: 레이어 {len(layers)}개, 계통 {system['systemKey']} "
          f"(실내기 {system['indoorUnitCount']}대, 구간 {system['segmentCount']}개)")

    t2 = time.monotonic()
    export = call("POST", f"/api/analyses/{analysis}/exports", {
        "format": "SHD", "systemKey": system["systemKey"], "reviewVersion": view["reviewVersion"],
        "targetVersion": "1.9.14.0", "requestId": str(uuid.uuid4())})["exportId"]
    ready = wait_for("출력", f"/api/exports/{export}", "READY")
    times["출력 요청부터 READY까지"] = time.monotonic() - t2

    with urllib.request.urlopen(ready["downloadUrl"], timeout=60) as res:
        data = res.read()
        disposition = res.headers.get("Content-Disposition", "")
    read_shd(data)                                           # 마지막 바이트까지 다시 읽힌다
    expected = hashlib.sha256(write_shd(build_tree(skeleton.SNAPSHOT))).hexdigest()
    actual = hashlib.sha256(data).hexdigest()
    require(actual == expected == ready["sha256"], f"SHA-256 {actual} / 고정 계통 {expected} / A07 {ready['sha256']}")
    require(disposition.startswith("attachment"), f"Content-Disposition {disposition}")
    times["업로드부터 내려받기까지"] = time.monotonic() - t0

    print(f"READY: {ready['fileName']} {len(data)}바이트, SHA-256 {actual[:16]}… 고정 계통 출력과 같음")
    for name, sec in times.items():
        print(f"  {name}: {sec:.1f}초")
    print("골격 경로 시험 통과")


if __name__ == "__main__":
    main()
