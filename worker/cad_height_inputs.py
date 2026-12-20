"""층 경계와 도면의 명시된 높이 자료로 입력값을 제안한다."""
import re
from collections import defaultdict
from statistics import median

from . import cad_floor_view, cad_graph, cad_sheets, cad_text
from .cad_floor import _ABOVE, _BASEMENT, _ROOF
from .layer_evidence import _non_plan


def _agreed(values):
    return round(median(values), 3) if values and max(values)-min(values) <= .002 + 1e-9 else None


def _floor(text):
    if match := _BASEMENT.match(text):
        return f"지하{int(match[1] or match[2])}층"
    if match := _ABOVE.match(text):
        return f"{int(match[1])}층"
    return "옥상" if _ROOF.match(text) else None


def _regions(doc, inp, floor_count):
    reader = cad_graph._Reader(doc, {})
    sheets = {}
    code = cad_graph.INPUT_UNIT.get(inp.get("unit")) or str(doc.header.get("$INSUNITS", 0))
    scale = cad_graph.INSUNITS_M.get(int(code), .001) if str(code).isdigit() else .001
    if reader.floor_unusable or not any(len(reader.floor_names[level]) == 1 for level, _ in reader.floor_bounds):
        cad_sheets.classify_sheets(doc, inp.get("topologyHints"), scale * 1000, sheets)
    names = {name for name, purpose in sheets.values() if purpose != "DEMOLITION"}
    names.update(filter(None, (_floor(s.strip()) for s in (floor_count or {}).get("evidenceText", "").split(","))))
    above = sorted(cad_floor_view._level(name) for name in names if re.fullmatch(r"\d+층", name))
    roof = max(above)+1 if above and above == list(range(min(above), max(above)+1)) and min(above) == 1 else None
    levels = {box: roof if name == "옥상" else cad_floor_view._level(name) for box, (name, _) in sheets.items()}
    regions = cad_floor_view.regions(reader, sheets, levels)
    rows = defaultdict(set)
    for r in regions:
        if r["level"] is not None and r["purpose"] not in ("DEMOLITION", "UNKNOWN"):
            rows[r["level"]].add(r["floor"])
    if not rows:
        for name in names:
            level = roof if name == "옥상" else cad_floor_view._level(name)
            if level is not None:
                rows[level].add(name)
    return regions, [{"level": level, "floor": next(iter(names))} for level, names in sorted(rows.items()) if len(names) == 1]


def _lats(doc, regions):
    records = {}
    hidden = {layer.dxf.name.casefold() for layer in doc.layers if layer.is_off() or layer.is_frozen()}
    # shortcut: 중첩 블록은 같은 핸들이 여러 번 배치될 수 있어 소속과 실제 위치를 함께 확인할 때 확장한다.
    for entity in doc.modelspace().query("INSERT"):
        if (not entity.has_xdata("LATS_VERLOC") or entity.mcount != 1 or _non_plan(entity)
                or entity.dxf.layer.casefold() in hidden or entity.dxf.get("invisible", 0)):
            continue
        data = cad_graph._xdata(entity)
        value = data.get(cad_graph.VERLOC_KEY)
        if not value or value[0] not in (3, 5, 6) or value[2] < 0 or data.get("LATS_PARENT"):
            continue
        point = entity.ocs().to_wcs(entity.dxf.insert)
        region = cad_floor_view.region_at(regions, (point.x, point.y))
        if region and region["level"] is not None and region["purpose"] != "DEMOLITION":
            records[entity.dxf.handle] = (region["level"], *value, data.get("LATS_RELATIONOBJECT"))
    roots = {handle: level for handle, (level, kind, elevation, install, _) in records.items()
             if kind == 6 and elevation == install == 0}
    bases = defaultdict(list)
    installations = defaultdict(list)
    occupied = set()
    for level, kind, elevation, install, owner in records.values():
        if kind == 3 and owner in roots:
            bases[owner, level].append(elevation-install)
            bases[owner, roots[owner]].append(0.)
            installations[kind].append(install)
            occupied.add((owner, level))
    # 실외기별 기준을 같은 층에 맞춰 본 뒤 같은 기준에서 확인되는 높이 차만 사용한다.
    anchors = defaultdict(list)
    for (owner, level), values in bases.items():
        anchors[roots[owner], level].extend(values)
    heights = defaultdict(list)
    for (anchor, level), values in anchors.items():
        if (anchor, level+1) not in anchors:
            continue
        upper = _agreed(anchors.get((anchor, level+1), []))
        lower = _agreed(values)
        heights[level].append(upper-lower if upper is not None and lower is not None and upper > lower else None)
    for level, kind, elevation, install, owner in records.values():
        if kind == 5 and (owner, level) in occupied:
            base = _agreed(bases.get((owner, level), []))
            agreed_base = _agreed(anchors.get((roots[owner], level), []))
            if base is not None and agreed_base is not None and abs(elevation-install-base) <= .002 + 1e-9:
                installations[kind].append(install)
    # 마지막 층은 위층 근거가 없으므로 높이를 제안하지 않는다.
    return {level: _agreed(values) if None not in values else None for level, values in heights.items()}, installations


_HEIGHT = re.compile(r"(층\s*고|분기관\s*(?:설치\s*)?높이|실내기\s*(?:설치\s*)?높이)\s*[:=：]?\s*((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(mm|cm|m)?(?![\d,.a-z])", re.I)
_CEILING = re.compile(r"\bCH\s*[:=：]\s*\d[\d,]*(?:\.\d+)?\s*(?:mm|cm|m)?", re.I)


def suggest(doc, inp, floor_count):
    regions, rows = _regions(doc, inp, floor_count)
    lats, installs = _lats(doc, regions) if regions else ({}, {})
    texts = defaultdict(list)
    ceiling = []
    for label in cad_text.note_labels(doc, {}):
        text = label.text.strip()
        region = cad_floor_view.region_at(regions, (label.x, label.y))
        if region and region["purpose"] == "DEMOLITION":
            continue
        floor = _floor(text) or (region["floor"] if region else None)
        if _CEILING.search(text):
            note = {"text": text}
            if floor:
                note["floor"] = floor
            if note not in ceiling:
                ceiling.append(note)
        for match in _HEIGHT.finditer(text):
            unit = (match[3] or inp.get("unit") or "").lower()
            factor = {"mm": .001, "cm": .01, "m": 1}.get(unit)
            if factor is None:
                continue
            height = float(match[2].replace(",", ""))*factor
            key = re.sub(r"\s+", "", match[1])
            if not 0 <= height < float("inf") or key == "층고" and height == 0:
                continue
            target = floor if key == "층고" else "branchHeight" if key.startswith("분기관") else "indoorHeight"
            if target:
                texts[target].append((height, text))

    def evidence(value, source, text):
        return {"heightM": value, "source": source, "evidenceText": text}

    def drawing(key):
        records = texts.get(key, [])
        value = _agreed([v for v, _ in records])
        if value is not None:
            return evidence(value, "DRAWING", " / ".join(dict.fromkeys(t for _, t in records)))
        return {}

    for row in rows:
        height = lats.get(row["level"])
        if height is not None:
            row.update(evidence(height, "LATS", "LATS 장비의 층 기준 높이 차"))
        elif row["level"] in lats:
            row["evidenceText"] = "LATS 장비의 층 기준 높이가 서로 다릅니다."
        else:
            row.update(drawing(row["floor"]))
    result = {"floorHeights": rows} if rows else {}
    if not floor_count:
        count = sum(bool(re.fullmatch(r"\d+층", row["floor"])) for row in rows)
        if count:
            result["floorCount"] = {"value": count, "evidenceText": ", ".join(row["floor"] for row in rows)}
    for kind, key in ((5, "branchHeight"), (3, "indoorHeight")):
        values = installs.get(kind, [])
        height = _agreed(values)
        data = evidence(height, "LATS", f"LATS 장비 설치 높이 {len(values)}개 일치") if height is not None else {} if values else drawing(key)
        if data:
            result[key] = data
    if ceiling:
        result["ceilingNotes"] = ceiling
    return result
