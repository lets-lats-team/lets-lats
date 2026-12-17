"""문서 본체 행을 도면 원문과 대조한다. 도면의 모델명과 수량은 바꾸지 않는다."""
import logging
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from . import doc_compare as compare, doc_pipeline as pipeline, model_match
from .roles.l3_spec.reader import read_spec

log = logging.getLogger("worker")
_PART = re.compile(r"(?:판넬|패널|리모[컨콘])(?!별도|포함)|분지?관|에어가이드|방진|받침|가대|제어기|설치(?:공사)?비|철거|재사용|이설|배관|드레인|인건비|소계|합계|총계|미포함|제외")
_ACCESSORY_NOTE = re.compile(r"(?:판넬|패널|(?:유선|무선)?리모[컨콘])(?:\s*[/,+]\s*(?:판넬|패널|(?:유선|무선)?리모[컨콘]))*\s*(?:미\s*포함|포함|별도)")
_NEGATIVE = re.compile(r"않|아님|아니|금지|불가|미지정|지정없|제외|\b(?:not|never|except)\b", re.I)
_FORM = re.compile(r"벽걸이|스탠드|덕트|카세트|상치형|천장매립")
_CHOICE = re.compile(r"동등|이상제품|또는|예시|참고|허용|가용|추천|대체|가능|목록|중택|예\)|\b(?:OR|EXAMPLE|EQUIVALENT)\b", re.I)
_QTY = re.compile(r"(?:^|\s)(대|SET|EA|개)\s*(\d{1,6})(?:\.0+)?\s*$", re.I)
_HP = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*HP", re.I)
_WAY = re.compile(r"([124])\s*-?\s*(?:WAY|방향)", re.I)
_PAIR = re.compile(r"냉(?:방)?\s*:?\s*(\d+(?:\.\d+)?)\s*(?:KW)?\s*/\s*난(?:방)?\s*:?\s*(\d+(?:\.\d+)?)\s*KW", re.I)
_GRADE = re.compile(r"([1-5])\s*등급")
_CONTROL = re.compile(r"기존.{0,24}제어.{0,16}(?:추가|연동|호환|재사용)|제어기.{0,12}기존재사용")
_LABEL = {"BOQ": "내역서", "SPEC": "시방서", "NOTICE": "공고문"}


@dataclass
class Entry:
    kind: str
    ref: dict
    qty: int | None
    model: str | None = None
    hp: float | None = None
    way: str | None = None
    cooling: float | None = None
    heating: float | None = None
    grade: str | None = None
    uncertain: bool = False
    form: str | None = None


def _first(pattern, text):
    match = pattern.search(text or "")
    return match[1] if match else None


def _identity(row):
    return (row.ref["documentId"], row.kind, compare.normalize_model(row.model or ""), row.hp,
            row.way, row.form, row.cooling, row.heating, row.qty)


def _body(text, kind, ref, qty):
    codes = compare._model_codes(text)
    code = compare.model_from_spec(text)
    model = next((t.group() for t in compare._TOKEN.finditer(text)
                  if compare.normalize_model(t.group()) == code), None)
    hp = _first(_HP, text)
    pair = _PAIR.search(text)
    cooling = float(pair[1]) if pair else compare.capacity_from_spec(text.replace(model, "") if model else text)
    heating = float(pair[2]) if pair else None
    uncertain = (codes is None or len(codes) > 1 or code and not model
                 or bool(_CHOICE.search("".join(text.split()))) or not (model or hp or cooling)
                 or re.search(r"\d\s*kW", text, re.I) and not cooling
                 or len(set(map(float, _HP.findall(text)))) > 1
                 or any(len(set(p.findall(text))) > 1 for p in (_WAY, _PAIR, _GRADE)))
    form = _FORM.search(text.replace(" ", ""))
    return Entry(kind, ref, qty, model, float(hp) if hp else None, _first(_WAY, text),
                 cooling, heating, _first(_GRADE, text), bool(uncertain or _NEGATIVE.search(text)),
                 form.group() if form else None)


def _where(role, ref):
    loc = ref["location"]
    if ref["kind"] == "XLSX":
        return f"내역서 {loc['sheet']} {loc['cell']}"
    page = f" {loc['page']}쪽" if loc.get("page") else ""
    return f"{_LABEL[role]}{page} {loc.get('clauseNo') or ''}".strip()


def _pdf(doc, result, controls):
    """줄이 나뉜 표는 수량을 짐작하지 않는다. 부분 판독을 전체 수량으로 표시하지 않는다."""
    uid = doc["documentId"]
    source = read_spec(doc["path"], uid, "pdf")
    entries, seen = [], set()
    error = None
    for index, line in enumerate(source.lines):
        text = pipeline._storable(line.text).strip()
        body = _ACCESSORY_NOTE.sub(" ", text)
        compact = "".join(body.split())
        ref = {"documentId": uid, "kind": "PDF", "location": {"page": line.page}}
        if _CONTROL.search(compact):
            controls.append(("BOQ", ref))
        kind = compare.kind_from_item(body)
        if _PART.search(compact) or not re.search(r"실[내외]기", compact):
            continue
        match = _QTY.search(text)
        if not kind or not match or not int(match[2]):
            error = f"내역서 {line.page}쪽 본체의 종류와 수량 확인 필요"
            continue
        entry = _body(text[:match.start()], kind, ref, int(match[2]))
        key = _identity(entry)
        if key in seen:
            error = f"내역서 {line.page}쪽 본체 행 중복 확인 필요"
            continue
        seen.add(key)
        entries.append(entry)
        result["documentValues"].append({
            "valueKey": f"boq:pdf:{line.page}:row:{index + 1}", "sourceRef": ref, "rawValue": text,
            "condition": None, "normalized": {"kind": kind, "model": entry.model, "qty": entry.qty,
                                             "hp": entry.hp, "coolingKw": entry.cooling, "heatingKw": entry.heating},
        })
    if source.image_pages:
        error = f"내역서 {source.image_pages[0]}쪽에 글자층이 없어 원문 확인 필요"
    if not entries or error:
        result["optionalDocFailed"] = True
        result["items"].append(pipeline.held_comparison("doc-hold:pdf-boq", error or "내역서 본체 행을 읽지 못함"))
        return []
    return entries


def _verified_rows(verified, controls):
    entries = []
    for role, v, ref, quote in verified:
        if role == "BOQ":
            if v.get("type") != "ROW" or v.get("class") != "ITEM" or v.get("kind") != "EQUIPMENT":
                continue
            text = f"{v.get('item', '')} {v.get('spec', '')}"
            body = _ACCESSORY_NOTE.sub(" ", text)
            kind = compare.kind_from_item(body)
            if not kind or _PART.search("".join(body.split())):
                continue
            quantity = v.get("qty")
            entry = _body(text, kind, ref, quantity)
            if not quantity or not float(quantity).is_integer() or str(v.get("unit")).upper() not in ("대", "SET", "EA", "개"):
                entry.uncertain = True
            entries.append(entry)
            continue
        if _CONTROL.search("".join(quote.split())):
            controls.append((role, ref))
        kind = compare.UNIT_KIND.get(v.get("item"))
        body = _ACCESSORY_NOTE.sub(" ", quote)
        if not kind or _PART.search("".join(body.split())):
            continue
        if v.get("attribute") == "model":
            code = compare.model_from_spec(str(v["value"]))
            model = next((m.group() for m in compare._TOKEN.finditer(quote)
                          if compare.normalize_model(m.group()) == code), None)
            entry = _body(quote, kind, ref, None)
            if (not model or v["operator"] != "=" or compare._model_codes(quote) != {code}
                    or not re.search(r"지정|반드시|사용한다|적용한다|설치한다|shall|must", quote, re.I)):
                entry.uncertain = True
            entries.append(entry)
        elif grade := _first(_GRADE, quote):
            entries.append(Entry(kind, ref, None, grade=grade))
    return entries

def _note(info, role, ref, message, hold=False):
    text = f"{_where(role, ref)} / {message}"
    if text not in info["notes"]:
        info["notes"].append(text)
    if ref not in info["refs"]:
        info["refs"].append(ref)
    if hold:
        info["hold"] = True


def _hp(unit):
    mark = _first(_HP, unit["row"].mark) if unit["row"] else None
    return unit.get("hp") or (float(mark) if mark else None)


def _matches(unit, row):
    source = unit["row"]
    if source and source.type_text:
        if row.way and _first(_WAY, source.type_text) not in (None, row.way):
            return False
        form = _FORM.search(source.type_text.replace(" ", ""))
        if row.form and form and row.form != form.group():
            return False
    if row.hp:
        return _hp(unit) == row.hp
    if row.cooling:
        return unit["capacityKw"] and compare._same_capacity(row.cooling, unit["capacityKw"])
    return True


def _targets(group, row):
    matches = [u for u in group if _matches(u, row)]
    if row.model and row.qty and not (row.hp or row.cooling):
        named = [u for u in matches if compare.normalize_model(u.get("model") or "") == compare.normalize_model(row.model)]
        if named:
            return named
    return matches


def _consistent(unit, row):
    source = unit["row"]
    way = _first(_WAY, source.type_text) if source else None
    model = unit.get("model")
    if (row.way and not way and model and unit["kind"] == "INDOOR_UNIT"
            and (not row.model or compare.normalize_model(model) == compare.normalize_model(row.model))):
        way = _first(_WAY, model_match.indoor_type_name(model))
    return not (
        (source and source.ambiguous)
        or (row.form and (not source or row.form not in (source.type_text or "").replace(" ", "")))
        or (row.way and row.way != way)
        or (row.cooling and (not unit["capacityKw"] or not compare._same_capacity(row.cooling, unit["capacityKw"])))
        or (row.heating and (not source or not source.heating_kw or not compare._same_capacity(row.heating, source.heating_kw)))
    )


def hp_difference(unit, row, schedule):
    """형식과 정격 및 수량이 같은 일람표 행 하나를 검토용으로만 보여 준다."""
    if not (unit.get("hp") == row.hp and row.hp and row.cooling and row.heating and row.qty and row.way):
        return None
    matches = [s for s in schedule if s.kind == row.kind and not s.ambiguous and s.quantity == row.qty
               and s.cooling_kw == row.cooling and s.heating_kw == row.heating
               and _first(_WAY, s.type_text) == row.way]
    if len(matches) == 1 and (other := _first(_HP, matches[0].mark)) and float(other) != row.hp:
        return (f"평면도와 내역서 {row.hp:g}HP / 일람표 {other}HP. 양쪽 모두 {row.way}WAY {row.qty}대, "
                f"냉방 {row.cooling:g}kW, 난방 {row.heating:g}kW. 마력 확인 필요")
    return None


def _link(unit, row, confirmed, info, role, uncertain):
    handle = unit["location"]["handle"]
    state = info.setdefault(handle, {"notes": [], "refs": []})
    if row.grade:
        _note(state, role, row.ref, f"에너지 효율 {row.grade}등급 충족 여부 확인 필요")
    if row.ref["documentId"] not in confirmed:
        _note(state, role, row.ref, "건물과 층 범위 확인 필요", bool(row.model or row.uncertain))
    if uncertain or row.uncertain or not _consistent(unit, row):
        _note(state, role, row.ref, "장비 규격과 수량 또는 지정 대상 확인 필요", True)
    if not row.model:
        return
    current = unit.get("model") or state.get("model")
    if current and compare.normalize_model(current) != compare.normalize_model(row.model):
        state["modelConflict"] = True
        state.setdefault("conflictModels", {})[compare.normalize_model(row.model)] = row.model
        _note(state, role, row.ref, f"모델 충돌 {current} / {row.model}", True)
    elif not state.get("hold"):
        state["model"] = row.model
        _note(state, role, row.ref, f"지정 모델 {row.model}")
    else:
        _note(state, role, row.ref, f"모델 표기 {row.model} 확인 필요")


def _compare_pdf(units, rows, result, unknown):
    for kind in compare.KIND_NAMES:
        entries = [r for r in rows if r.kind == kind]
        if not entries:
            continue
        drawing = [u for u in units if u["kind"] == kind]
        qty = sum(r.qty for r in entries)
        refs = []
        for row in entries:
            if row.ref not in refs:
                refs.append(row.ref)
        item = pipeline.held_comparison(f"compare:boq:pdf:{kind}", "장비 수량 확인 필요", source_refs=refs)
        item["original"].update(kind=kind, drawingValue=str(len(drawing)), documentValue=str(qty), unit="대")
        item["unitKeys"] = [u["key"] for u in drawing]
        groups = [(_targets(drawing, r), r) for r in entries]
        exact = (all(len(group) == row.qty and all(_consistent(u, row) and
                     (not row.model or not u.get("model") or compare.normalize_model(u["model"]) == compare.normalize_model(row.model))
                     for u in group) for group, row in groups)
                 and len({u["key"] for group, _ in groups for u in group}) == len(drawing))
        if not unknown and not any(r.uncertain for r in entries) and (qty != len(drawing) or exact):
            delta = qty - len(drawing)
            item.update(status="PENDING", verdict="DIFFERENT" if delta else "MATCH")
            item["original"].update(reason=None, difference=f"{delta:+}" if delta else None)
        result["items"].append(item)


def meets_limits(state, kw):
    return all(kw and compare._OPS[op](round(kw, 6), threshold) for op, threshold in state.get("limits", []))


def capacity_limits(info, units, verified, confirmed):
    for role, v, ref, _ in verified:
        if v.get("attribute") != "capacity_kw":
            continue
        kind = compare.UNIT_KIND.get(v["item"])
        for unit in units:
            if unit["kind"] != kind:
                continue
            state = info.setdefault(unit["location"]["handle"], {"notes": [], "refs": []})
            if ref["documentId"] not in confirmed or v["unit"] != "kW" or v["operator"] not in compare._OPS:
                _note(state, role, ref, "용량 조건과 적용 범위 확인 필요", True)
                continue
            op, threshold = v["operator"], round(float(v["value"]), 6)
            state.setdefault("limits", []).append((op, threshold))
            conflict = not meets_limits(state, unit["capacityKw"])
            label = "용량 충돌" if conflict else "요구 용량"
            _note(state, role, ref, f"{label} {op} {threshold:g}kW", conflict)


def apply(graph, units, docs, verified, confirmed, result, checkpoint):
    """도면 원문으로 수량 대조를 마친 뒤 검토 항목에만 문서 근거를 붙인다."""
    if not docs or "documentId" not in docs[0]:
        return
    info, controls = {}, []
    graph["documentEquipment"] = info
    roles = {d["documentId"]: d["role"] for d in docs}
    unknown = graph.get("unknownComparisonUnits", False)
    capacity_limits(info, units, verified, confirmed)
    rows = _verified_rows(verified, controls)
    for doc in docs:
        if Path(doc["fileName"]).suffix.lower() != ".pdf":
            continue
        if checkpoint:
            checkpoint()
        try:
            if doc["role"] == "BOQ":
                pdf_rows = _pdf(doc, result, controls)
                _compare_pdf(units, pdf_rows, result, unknown)
                rows.extend(pdf_rows)
            else:
                pages = read_spec(doc["path"], doc["documentId"], "pdf").image_pages
                if pages:
                    result["items"].append(pipeline.held_comparison(
                        f"doc-hold:image:{doc['documentId']}", f"{_LABEL[doc['role']]} {pages[0]}쪽 이미지 원문 확인 필요",
                        source_refs=[{"kind": "PDF", "documentId": doc["documentId"], "location": {"page": p}} for p in pages]))
        except Exception as error:
            log.warning("문서 %s 장비 판독 실패 %s", doc["documentId"], type(error).__name__)
            result["optionalDocFailed"] = True
            result["items"].append(pipeline.held_comparison(f"doc-hold:read:{doc['documentId']}", "장비 문서 판독 실패"))
    if result["optionalDocFailed"]:
        graph["documentHold"] = "문서 일부를 읽지 못해 장비 지정과 추천을 보류했습니다."
    for unit in units:
        handle = unit["location"]["handle"]
        if controls:
            state = info.setdefault(handle, {"notes": [], "refs": []})
            for role, ref in controls:
                _note(state, role, ref, "기존 제어기 연동과 호환성 확인 필요")
    grouped = defaultdict(list)
    for row in rows:
        grouped[row.ref["documentId"], row.kind].append(row)
    for uid, role in roles.items():
        if role != "BOQ" or result["optionalDocFailed"]:
            continue
        for kind in compare.KIND_NAMES:
            missing = [u for u in units if u["kind"] == kind]
            if not missing or (uid, kind) in grouped:
                continue
            message = f"내역서에서 {compare.KIND_NAMES[kind]} 본체 행을 확인하지 못했습니다."
            item = pipeline.held_comparison(f"doc-hold:missing:{kind}", message)
            item["original"].update(kind=kind, drawingValue=str(len(missing)), unit="대")
            item["unitKeys"] = [u["key"] for u in missing]
            result["items"] = [i for i in result["items"] if not _boq_kind(i, kind)]
            result["items"].append(item)
            for unit in missing:
                state = info.setdefault(unit["location"]["handle"], {"notes": [], "refs": []})
                state["notes"].append(message)
                state["hold"] = True
    for (uid, kind), entries in grouped.items():
        group = [u for u in units if u["kind"] == kind]
        _match_group(graph, info, group, entries, roles[uid], confirmed, unknown, result)


def _boq_kind(item, kind):
    return item["targetKey"].startswith("compare:boq:") and item["original"]["kind"] == kind


def _match_group(graph, info, group, rows, role, confirmed, unknown, result):
    # 행별로 먼저 대상을 좁혀 서로 다른 형식이나 모델을 같은 장비로 세지 않는다.
    targets = [(r, _targets(group, r)) for r in rows]
    counts = Counter(u["location"]["handle"] for row, matches in targets for u in matches if row.qty is not None)
    duplicates = Counter(_identity(r) for r in rows if r.qty is not None)
    if any(n > 1 for n in duplicates.values()):
        result["items"] = [i for i in result["items"] if not _boq_kind(i, rows[0].kind)]
        result["items"].append(pipeline.held_comparison(
            f"doc-hold:duplicate:{rows[0].kind}", "내역서 본체 행 중복으로 전체 수량 확인 필요",
            source_refs=[r.ref for r in rows if duplicates[_identity(r)] > 1]))
    if role == "BOQ":
        for unit in group:
            handle = unit["location"]["handle"]
            if not counts[handle]:
                _note(info.setdefault(handle, {"notes": [], "refs": []}), role, rows[0].ref,
                      "내역서에 대응하는 장비 규격이 없어 확인 필요", True)
    for row, matched in targets:
        ambiguous = False
        if row.model:
            missing = any((row.hp and not _hp(u)) or (row.cooling and not row.hp and not u["capacityKw"]) for u in group)
            signatures = {(_hp(u), u["capacityKw"], u["row"].type_text if u["row"] else None,
                           u["row"].heating_kw if u["row"] else None) for u in matched}
            ambiguous = unknown or missing or len(signatures) > 1
            if missing or (not matched and role != "BOQ"):
                for unit in group:
                    if not matched or (row.hp and not _hp(unit)) or (not row.hp and not unit["capacityKw"]):
                        _note(info.setdefault(unit["location"]["handle"], {"notes": [], "refs": []}),
                              role, row.ref, "문서 지정 대상 확인 필요", True)
        for unit in matched:
            handle = unit["location"]["handle"]
            if not unit["row"] and (difference := hp_difference(unit, row, graph.get("schedule", []))):
                state = info.setdefault(handle, {"notes": [], "refs": []})
                _note(state, role, row.ref, difference, True)
                if not row.model:
                    continue
            mismatch = False
            if row.qty is not None:
                qty = len(matched)
                if not row.model and unknown:
                    # 전체 대수를 알 수 없으면 용량(HP)을 확인한 장비에만 일람표의 수량을 쓴다.
                    qty = unit.get("hp") and unit["row"] and unit["row"].quantity
                mismatch = qty != row.qty or counts[handle] != 1 or duplicates[_identity(row)] > 1
            _link(unit, row, confirmed, info, role, ambiguous or mismatch)
