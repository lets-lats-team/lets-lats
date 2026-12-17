"""S1 도면 변환(DWG → DXF)과 S2 레이어 요약. 멀티에이전트 구성 S1, S2의 MS 골격 범위다."""
import itertools
import logging
import re
import subprocess
from collections import defaultdict
from pathlib import Path

import ezdxf
from ezdxf import recover

from . import cad_geometry as geo
from .errors import JobError

log = logging.getLogger("worker")

TEXT_SAMPLE_LIMIT = 10          # 계약 1.2 layer_summary: 레이어마다 글자 예시 최대 10개
TEXT_TYPES = ("TEXT", "MTEXT")
CONVERT_TIMEOUT_S = 300
CONVERT_FAILED = "DWG_CONVERSION_FAILED"     # 웹(web/src/api/contracts.ts)과 같은 코드
_R2000_SOURCES = {b"AC1012", b"AC1014", b"AC1015"}     # R13, R14, 2000 머리글
_SURROGATE = re.compile(r"[\ud800-\udfff]")
_NON_ESCAPE_SURROGATE = re.compile(r"[\ud800-\udc7f\udd00-\udfff]")
_HANGUL = re.compile(r"[\uac00-\ud7a3]")
_HANJA = re.compile(r"[\u3400-\u9fff\uf900-\ufaff]")
_CP949_RUN = re.compile(r"(?:[\udc80-\udcff]{2}|[\udc80-\udcff][A-Za-z])+")
_INVALID_TABLE_CHARS = re.compile(r'[<>/\\":;?*=|]')


def to_dxf(src: Path, workdir: Path) -> Path:
    """`.dxf`는 그대로, `.dwg`는 LibreDWG로 바꾼다. 경로는 호출한 쪽이 ASCII 이름으로 준다."""
    ext = src.suffix.lower()
    if ext == ".dxf":
        return src
    if ext != ".dwg":
        raise JobError("UNSUPPORTED_DRAWING", f"도면 확장자가 아님 ({ext})")
    out = workdir / "output.dxf"
    try:
        with src.open("rb") as f:
            header = f.read(6)
    except OSError:
        header = b""
    # LibreDWG 0.15는 이 옛 형식 원본을 2004 이후 DXF로 쓰면 모형 공간 개체를 빠뜨려 r2000으로 쓴다
    target = "r2000" if header in _R2000_SOURCES else "r2018"
    try:
        done = subprocess.run(["dwg2dxf", "--as", target, "-y", "-o", str(out), str(src)],
                              capture_output=True, text=True, timeout=CONVERT_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise JobError(CONVERT_FAILED, f"{CONVERT_TIMEOUT_S}초 안에 끝나지 않음") from None
    if done.returncode != 0 or not out.exists():
        raise JobError(CONVERT_FAILED, (done.stderr or done.stdout)[-500:])
    return out


def _recover_text(text: str) -> str:
    """UTF-8로 잘못 읽힌 CP949 대리 문자를 되돌린다. 정상 글자는 그대로 두고 대리 문자를 남기지 않는다."""
    if text.isascii() or not _SURROGATE.search(text):
        return text
    if _NON_ESCAPE_SURROGATE.search(text):
        parts = _NON_ESCAPE_SURROGATE.split(text)
        return "\ufffd".join(_recover_text(p) for p in parts)
    raw = text.encode("utf-8", "surrogateescape")
    try:
        whole = raw.decode("cp949")
    except UnicodeDecodeError:
        whole = None
    if _HANGUL.search(text):
        # 정상 한글과 섞인 글자. 정상 UTF-8 한글을 CP949로 다시 풀면 한자가 나오므로 그때는 깨진 구간만 되돌린다
        part = _CP949_RUN.sub(lambda m: m[0].encode("utf-8", "surrogateescape").decode("cp949", "replace"), text)
        part = _SURROGATE.sub("\ufffd", part)
        if whole is None or (_HANJA.search(whole) and not _HANJA.search(part) and "\ufffd" not in part):
            return part
    return whole if whole is not None else raw.decode("cp949", "replace")


def _safe_table_name(name: str) -> str:
    """DXF 표 이름에 허용되지 않는 문자를 빼고 정리한다."""
    return _INVALID_TABLE_CHARS.sub("_", name.replace("\x00", ""))


def _recover_doc(doc):
    """문서의 레이어와 블록 이름, 개체 글자에서 대리 문자를 한 번에 되돌린다."""
    layer_map: dict[str, str] = {}
    for layer in list(doc.layers):
        old = layer.dxf.name
        if old.isascii() or not _SURROGATE.search(old):
            continue
        target = _safe_table_name(_recover_text(old)) or "0"
        if doc.layers.has_entry(target):
            canonical = doc.layers.get(target).dxf.name
            layer_map[old] = canonical
            doc.layers.remove(old)
        else:
            layer.dxf.name = target
            doc.layers.replace(old, layer)
            layer_map[old] = target

    block_map: dict[str, str] = {}
    for block in list(doc.blocks):
        if block.is_any_layout:
            continue
        old = block.name
        if old.isascii() or not _SURROGATE.search(old):
            continue
        target = _safe_table_name(_recover_text(old)) or f"BLOCK_{block.block_record_handle}"
        existing = doc.blocks.get(target)
        if existing is None:
            doc.blocks.rename_block(old, target)
            block_map[old] = target
        elif not existing.is_any_layout and len(existing) == 0 and len(block) > 0:
            doc.blocks.delete_block(existing.name, safe=False)
            doc.blocks.rename_block(old, target)
            block_map[old] = target
        elif len(block) == 0:
            doc.blocks.delete_block(old, safe=False)
            block_map[old] = existing.name
        else:
            n = 2
            cand = f"{target}_{n}"
            while doc.blocks.get(cand) is not None:
                n += 1
                cand = f"{target}_{n}"
            doc.blocks.rename_block(old, cand)
            block_map[old] = cand

    existing_layers = {layer.dxf.name.casefold(): layer.dxf.name for layer in doc.layers}
    layer_cache: dict[str, str] = dict(layer_map)
    block_cache: dict[str, str] = dict(block_map)

    def fix_layer(raw: str) -> str:
        cached = layer_cache.get(raw)
        if cached is not None:
            return cached
        if not _SURROGATE.search(raw):
            layer_cache[raw] = raw
            return raw
        fixed = _safe_table_name(_recover_text(raw)) or "0"
        fixed = existing_layers.get(fixed.casefold(), fixed)
        layer_cache[raw] = fixed
        return fixed

    def fix_block(raw: str) -> str:
        cached = block_cache.get(raw)
        if cached is not None:
            return cached
        if not _SURROGATE.search(raw):
            block_cache[raw] = raw
            return raw
        fixed = _safe_table_name(_recover_text(raw)) or raw
        block_cache[raw] = fixed
        return fixed

    for entity in doc.entitydb.values():
        dxf = entity.dxf
        if dxf.hasattr("layer"):
            lay = dxf.layer
            if not lay.isascii():
                new_lay = fix_layer(lay)
                if new_lay != lay:
                    dxf.layer = new_lay
        kind = entity.dxftype()
        if kind == "INSERT":
            bname = dxf.name
            if not bname.isascii():
                new_b = fix_block(bname)
                if new_b != bname:
                    dxf.name = new_b
        elif kind in ("TEXT", "ATTRIB", "ATTDEF"):
            if dxf.hasattr("text"):
                val = dxf.text
                if val and not val.isascii():
                    fixed = _recover_text(val)
                    if fixed != val:
                        dxf.text = fixed
            if kind in ("ATTRIB", "ATTDEF"):
                if dxf.hasattr("tag"):
                    tag = dxf.tag
                    if tag and not tag.isascii():
                        fixed = _recover_text(tag)
                        if fixed != tag:
                            dxf.tag = fixed
                if entity.has_embedded_mtext_entity:
                    mt = entity.virtual_mtext_entity()
                    mval = mt.text
                    if mval and not mval.isascii():
                        mfixed = _recover_text(mval)
                        if mfixed != mval:
                            mt.text = mfixed
                            entity.set_mtext(mt)
        elif kind == "MTEXT":
            val = entity.text
            if val and not val.isascii():
                fixed = _recover_text(val)
                if fixed != val:
                    entity.text = fixed
        elif kind in ("DIMENSION", "ACAD_TABLE"):
            if dxf.hasattr("geometry"):
                geom = dxf.geometry
                if geom and not geom.isascii():
                    new_g = fix_block(geom)
                    if new_g != geom:
                        dxf.geometry = new_g
            if kind == "DIMENSION" and dxf.hasattr("text"):
                val = dxf.text
                if val and not val.isascii():
                    fixed = _recover_text(val)
                    if fixed != val:
                        dxf.text = fixed
    return doc


def read_dxf(path: Path):
    try:
        doc = ezdxf.readfile(path)
    except Exception:  # noqa: BLE001 - 일반 판독기가 형식을 못 알아봐도 복구 판독기는 여는 도면이 있다
        try:
            doc, _auditor = recover.readfile(path)
        except Exception as e:  # noqa: BLE001
            raise JobError("DXF_READ_FAILED", str(e)[:300]) from None
    try:
        _recover_doc(doc)
    except Exception:  # noqa: BLE001 - 글자 복구에 실패해도 배관은 읽을 수 있다
        log.exception("깨진 글자 복구 실패, 원래 글자로 진행")
    return doc


def _clean(text: str) -> str:
    """jsonb와 text 칸은 NUL과 대리 문자를 받지 않는다. 표시용 값이라 정리한다"""
    return _recover_text(text).replace("\x00", "").strip()


def _block_entities(doc):
    """모델 공간에서 쓰인 블록 정의(INSERT, DIMENSION) 안의 개체. 중첩 블록까지 정의마다 한 번 돈다(넣은 횟수만큼 곱하지 않는다).

    시연 도면은 배관, 장비 개체가 층 블록 안에만 있다(PR 11A 버그기록).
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


_HP = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,2})? {0,3}HP", re.I | re.ASCII)
_HP_BLOCK = re.compile(r"(?<![A-Z0-9.])" + _HP.pattern + r"(?![A-Z0-9])", re.I | re.ASCII)
_EXCLUDE = re.compile(
    r"기존|철거|범례|일람표|기호표|리모컨|제어|치수|점검구|설치공간|풍향|분지관|취출구|"
    r"EXIST|DEMO|LEGEND|TABLE|SCHEDULE|REMOTE|CONTROL|DIMENSION|INDEX|_DIA$", re.I)


def _excluded(name):
    return _EXCLUDE.search(name) or geo._NOT_INDOOR.search(name.upper())


class _Equipment:
    """블록 이름은 남기지 않고 다른 정의에서 종류와 용량이 각각 확인되는지 본다."""
    def __init__(self):
        self.counts = dict(unitBlocks=0, formBlocks=0, hpBlocks=0, hpTexts=0)
        self.sample = None
        self.first = None
        self.distinct = False

    def block(self, doc, name):
        if _excluded(name):
            return
        unit = bool(geo.unit_kinds(name))
        form = geo.indoor_form(name)
        hp = bool(_HP_BLOCK.search(name))
        if not (unit or form or hp):
            return
        block = doc.blocks.get(name)
        if block is None:
            return
        handle = block.block_record_handle
        if self.first is None:
            self.first = handle
        self.distinct |= handle != self.first
        self.counts["unitBlocks"] += unit
        self.counts["formBlocks"] += form
        self.counts["hpBlocks"] += hp

    def text(self, text):
        if _HP.fullmatch(text):
            self.counts["hpTexts"] += 1
            self.sample = self.sample or text

    def enrich(self, layer, ordinary):
        c = self.counts
        if not (self.distinct and c["hpBlocks"] and (c["unitBlocks"] or c["formBlocks"])):
            return layer
        texts = layer["textSamples"]
        if _excluded(layer["name"]) or any(_EXCLUDE.search(t) for t in texts):
            return layer
        if self.sample and not any(_HP.fullmatch(t) for t in texts) and ordinary:
            # 일반 글자 한 칸만 바꾸고 블록 속성 값은 그대로 둔다.
            texts = [*texts[:ordinary - 1], self.sample, *texts[ordinary:]]
        return {**layer, "textSamples": texts, "equipmentHints": c, "_original": layer}


def layer_summary(doc, attribs: bool = True, *, equipment: bool = False) -> list[dict]:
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
    hints = defaultdict(_Equipment)
    space = doc.modelspace()

    def sample(bucket: dict[str, list[str]], key: str, text: str) -> None:
        text = _clean(text)
        if text and len(bucket.setdefault(key, [])) < TEXT_SAMPLE_LIMIT and text not in bucket[key]:
            bucket[key].append(text)

    for layer in doc.layers:
        slot(layer.dxf.name)
    # 모델 공간 글자가 예시 앞자리를 먼저 차지한다
    for entity in itertools.chain(space, _block_entities(doc)):
        key = slot(entity.dxf.layer)
        kind = entity.dxftype()
        counts[key][kind] = counts[key].get(kind, 0) + 1
        if kind in TEXT_TYPES:
            text = entity.plain_text() if kind == "MTEXT" else entity.dxf.text
            sample(texts, key, text)
            if equipment and entity.dxf.owner == space.block_record_handle:
                hints[key].text(text.strip())
        elif kind == "INSERT":
            if equipment and entity.dxf.owner == space.block_record_handle:
                hints[key].block(doc, entity.dxf.name)
            if not attribs:
                continue
            for attrib in entity.attribs:
                if attrib.is_invisible:               # 장비 내부 코드가 글자 예시 칸을 먼저 차지하지 않게 뺀다
                    continue
                # 0번 레이어 속성은 붙은 INSERT 레이어를 따른다
                akey = key if attrib.dxf.layer == "0" else slot(attrib.dxf.layer)
                counts[akey]["ATTRIB"] = counts[akey].get("ATTRIB", 0) + 1
                text = attrib.virtual_mtext_entity() if attrib.has_embedded_mtext_entity else attrib
                sample(attrib_texts, akey, text.plain_text())
    # 블록 속성 값은 TEXT, MTEXT 글자 뒤 남은 칸을 채운다
    ordinary = {k: len(texts[k]) for k in hints}
    for key, extra in attrib_texts.items():
        for text in extra:
            sample(texts, key, text)
    layers = []
    for k in sorted(names):
        row = {"name": names[k], "entityCounts": counts[k], "textSamples": texts[k]}
        layers.append(hints[k].enrich(row, ordinary[k]) if k in hints else row)
    return layers
