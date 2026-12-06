"""S1 도면 변환(DWG → DXF)과 S2 레이어 요약. 멀티에이전트 구성 S1, S2의 MS 골격 범위다."""
import itertools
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


def read_dxf(path: Path):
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


def _block_entities(doc):
    """모델 공간에서 쓰인 블록 정의(INSERT, DIMENSION) 안의 개체. 중첩 블록까지 정의마다 한 번 돈다(넣은 횟수만큼 곱하지 않는다).

    시연 도면(한신대)은 배관, 장비 개체가 층 블록 안에만 있다(PR 11A 버그기록).
    shortcut: 블록 안 0번 레이어 개체는 넣은 INSERT의 레이어를 물려받지만 정의마다 한 번 세므로 0번 레이어로 센다. 계통 구성(PR 12)에서 넣은 위치별로 풀 때 다시 본다
    """
    names = [n for e in doc.modelspace() if (n := _block_name(e))]
    seen: set[str] = set()
    for name in names:                    # 돌면서 중첩 블록 이름을 뒤에 더한다
        block = doc.blocks.get(name)
        if block is None or block.block_record_handle in seen:   # 이름 비교 규칙은 ezdxf에 맡기고 정의로 거른다
            continue
        seen.add(block.block_record_handle)
        for entity in block:
            if inner := _block_name(entity):
                names.append(inner)
            yield entity


def _block_name(entity) -> str | None:
    """개체가 그리는 블록 정의 이름. INSERT는 넣은 블록, DIMENSION은 치수 모양 익명 블록(*D)"""
    kind = entity.dxftype()
    if kind == "INSERT":
        return entity.dxf.name
    if kind == "DIMENSION":
        return entity.dxf.get("geometry")
    return None


def layer_summary(doc, attribs: bool = True) -> list[dict]:
    """레이어마다 개체 종류별 수와 글자 예시. 모델 공간과 거기서 쓰인 블록 안 개체를 센다. 레이어 표에만 있고 개체가 없는 레이어도 넣는다.

    DXF 레이어 이름은 대소문자를 가리지 않으므로 한 레이어로 모으고 표시는 레이어 표의 표기를 쓴다. doc은 read_dxf가 연 문서다."""
    names: dict[str, str] = {}
    counts: dict[str, dict[str, int]] = {}
    texts: dict[str, list[str]] = {}

    def slot(raw: str) -> str:
        name = _clean(raw) or "0"
        key = name.casefold()
        if key not in names:
            names[key], counts[key], texts[key] = name, {}, []
        return key

    attrib_texts: dict[str, list[str]] = {}

    def sample(bucket: dict[str, list[str]], key: str, text: str) -> None:
        text = _clean(text)
        if text and len(bucket.setdefault(key, [])) < TEXT_SAMPLE_LIMIT and text not in bucket[key]:
            bucket[key].append(text)

    for layer in doc.layers:
        slot(layer.dxf.name)
    # 모델 공간 글자가 예시 앞자리를 먼저 차지한다
    for entity in itertools.chain(doc.modelspace(), _block_entities(doc)):
        key = slot(entity.dxf.layer)
        kind = entity.dxftype()
        counts[key][kind] = counts[key].get(kind, 0) + 1
        if kind in TEXT_TYPES:
            sample(texts, key, entity.plain_text() if kind == "MTEXT" else entity.dxf.text)
        elif kind == "INSERT" and attribs:
            for attrib in entity.attribs:
                if attrib.is_invisible:               # 장비 내부 코드가 글자 예시 칸을 먼저 차지하지 않게 뺀다
                    continue
                # 0번 레이어 속성은 붙은 INSERT 레이어를 따른다
                akey = key if attrib.dxf.layer == "0" else slot(attrib.dxf.layer)
                counts[akey]["ATTRIB"] = counts[akey].get("ATTRIB", 0) + 1
                text = attrib.virtual_mtext_entity() if attrib.has_embedded_mtext_entity else attrib
                sample(attrib_texts, akey, text.plain_text())
    # 블록 속성 값은 TEXT, MTEXT 글자 뒤 남은 칸을 채운다
    for key, extra in attrib_texts.items():
        for text in extra:
            sample(texts, key, text)
    return [{"name": names[k], "entityCounts": counts[k], "textSamples": texts[k]} for k in sorted(names)]
