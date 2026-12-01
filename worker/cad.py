"""S1 도면 변환(DWG → DXF)과 S2 레이어 요약. 멀티에이전트 구성 S1, S2의 MS 골격 범위다."""
import subprocess
from pathlib import Path

import ezdxf
from ezdxf import recover

from .errors import JobError

TEXT_SAMPLE_LIMIT = 10          # 계약 1.2 layer_summary: 레이어마다 글자 예시 최대 10개
TEXT_TYPES = ("TEXT", "MTEXT")
CONVERT_TIMEOUT_S = 300
CONVERT_FAILED = "DWG_CONVERSION_FAILED"     # 웹(web/src/api/contracts.ts)과 같은 코드


def to_dxf(src: Path, workdir: Path) -> Path:
    """`.dxf`는 그대로, `.dwg`는 LibreDWG로 바꾼다. 경로는 호출한 쪽이 ASCII 이름으로 준다."""
    ext = src.suffix.lower()
    if ext == ".dxf":
        return src
    if ext != ".dwg":
        raise JobError("UNSUPPORTED_DRAWING", f"도면 확장자가 아님 ({ext})")
    out = workdir / "output.dxf"
    try:
        done = subprocess.run(["dwg2dxf", "--as", "r2018", "-y", "-o", str(out), str(src)],
                              capture_output=True, text=True, timeout=CONVERT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise JobError(CONVERT_FAILED, f"{CONVERT_TIMEOUT_S}초 안에 끝나지 않음") from None
    if done.returncode != 0 or not out.exists():
        raise JobError(CONVERT_FAILED, (done.stderr or done.stdout)[-500:])
    return out


def _read(path: Path):
    try:
        return ezdxf.readfile(path)
    except Exception:  # noqa: BLE001 - 일반 판독기가 형식을 못 알아봐도 복구 판독기는 여는 도면이 있다
        try:
            doc, _auditor = recover.readfile(path)
        except Exception as e:  # noqa: BLE001
            raise JobError("DXF_READ_FAILED", str(e)[:300]) from None
        return doc


def _clean(text: str) -> str:
    """jsonb와 text 칸은 NUL을 받지 않는다. 표시용 값이라 지우기만 한다"""
    return text.replace("\x00", "").strip()


def layer_summary(path: Path) -> list[dict]:
    """레이어마다 개체 종류별 수와 글자 예시. 레이어 표에만 있고 개체가 없는 레이어도 넣는다.

    DXF 레이어 이름은 대소문자를 가리지 않으므로 한 레이어로 모으고 표시는 레이어 표의 표기를 쓴다."""
    doc = _read(path)
    names: dict[str, str] = {}
    counts: dict[str, dict[str, int]] = {}
    texts: dict[str, list[str]] = {}

    def slot(raw: str) -> str:
        name = _clean(raw) or "0"
        key = name.casefold()
        if key not in names:
            names[key], counts[key], texts[key] = name, {}, []
        return key

    for layer in doc.layers:
        slot(layer.dxf.name)
    for entity in doc.modelspace():
        key = slot(entity.dxf.layer)
        kind = entity.dxftype()
        counts[key][kind] = counts[key].get(kind, 0) + 1
        if kind in TEXT_TYPES and len(texts[key]) < TEXT_SAMPLE_LIMIT:
            text = _clean(entity.plain_text() if kind == "MTEXT" else entity.dxf.text)
            if text and text not in texts[key]:
                texts[key].append(text)
    return [{"name": names[k], "entityCounts": counts[k], "textSamples": texts[k]} for k in sorted(names)]
