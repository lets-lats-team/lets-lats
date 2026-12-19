"""장비 이름표와 실제 분기관의 접속으로 혼합 레이어의 개체 역할을 확인한다."""
from collections import Counter, defaultdict
import math
import re

from ezdxf.math import Matrix44

from . import cad_geometry as geo, cad_plan_links, cad_sheets, cad_system_marks, cad_terminals, cad_text


def _verified_pipes(pipes, fittings, contacts, diameters, known, tolerance, matching_style=False):
    from . import cad_graph as cg

    index = cg._Grid(tolerance)
    by_handle = {pipe.handle: pipe for pipe in pipes}
    adjacency = defaultdict(set)
    segments = geo.BoxIndex(2000*tolerance)
    for pipe in pipes:
        for point in (pipe.points[0][:2], pipe.points[-1][:2]):
            index.add(point, pipe.handle)
        for a,b in zip(pipe.points, pipe.points[1:]):
            segments.add(geo.box((a,b)), (pipe.handle,a,b))
    for pipe in pipes:
        for point in (pipe.points[0][:2], pipe.points[-1][:2]):
            adjacency[pipe.handle].update(handle for _, handle in index.near(point))
            hits = {h for h,a,b in segments.near(point,tolerance) if h != pipe.handle
                    and geo.project(point,a,b)[0] <= tolerance}
            if len(hits) == 1:
                other = next(iter(hits))
                adjacency[pipe.handle].add(other)
                adjacency[other].add(pipe.handle)
    for fitting, _, ports, _ in fittings:
        attached = {handle for port in ports for _, handle in index.near(port)}
        if len(attached) >= 3:
            for handle in attached:
                adjacency[handle].update(attached-{handle})
            for handle in attached:
                adjacency[handle].add(fitting.handle)
                adjacency[fitting.handle].add(handle)
    fitting_handles = {fitting.handle for fitting, *_ in fittings}
    seen, accepted = set(), set()
    for handle in by_handle:
        if handle in seen:
            continue
        component, todo = {handle}, [handle]
        while todo:
            for neighbor in adjacency[todo.pop()] - component:
                component.add(neighbor)
                todo.append(neighbor)
        seen.update(component)
        units = set().union(*(contacts.get(h, set()) for h in component))
        if units and (known or component & diameters or len(units) >= 2 and (component & fitting_handles or matching_style)):
            accepted.update(component)
    return accepted


def _ehp_outline_roles(reader, tags, box, unit, geometry):
    from . import cad_graph as cg

    tags = [mark for mark in tags if mark.kind == "INDOOR"]
    if len(tags) < 2 or not reader.pipes:
        return {}, {}
    terminal_index = cg._Grid(cg.PORT_MM/unit)
    for pipe in reader.pipes:
        for point in (pipe.points[0][:2], pipe.points[-1][:2]):
            if cad_sheets.contains([box], *point):
                terminal_index.add(point, pipe.group)
    terminals = [(group, p) for values in terminal_index.cells.values() for p, group in values
                 if len(terminal_index.near(p)) == 1]
    if not terminals:
        return {}, {}
    shapes, bounds = [], {}
    for shape, body in geometry:
        if cad_sheets.contains_box([box], body):
            shapes.append(shape)
            bounds[shape[0].dxf.handle] = body
    outlines = cad_terminals.outlines(shapes, terminals, unit)
    choices, reverse = defaultdict(list), defaultdict(list)
    contacts, body_families = {}, {}
    for i, (_, layer, _, body, paths, _) in enumerate(outlines):
        hits = {point for _,point in terminals if geo.box_distance(point,body) <= cg.PORT_MM/unit
                and geo.outline_distance(point,paths,False) <= cg.PORT_MM/unit}
        if not hits:
            continue
        contacts[i] = hits
        a,b,c,d = body
        body_families[i] = (layer,*sorted((round((c-a)*unit),round((d-b)*unit))),
                            tuple(sorted(len(path) for path in paths)))
        for j, tag in enumerate(tags):
            distance = geo.box_distance(tag.at, body)
            if distance <= max(cg.MARK_MM/unit, 22*tag.height):
                choices[i].append((distance, j))
                reverse[j].append((distance, i))
    matched = {}
    families = Counter()
    for i, candidates in choices.items():
        j = geo.nearest(candidates, tie=cg.TIE_MM/unit)
        if j is None or geo.nearest(reverse[j], tie=cg.TIE_MM/unit) != i:
            continue
        family = body_families[i]
        matched[i] = j, family
        families[family] += 1
    roles, marks = {}, {}
    selected = {i:j for i,(j,family) in matched.items() if families[family] >= 2}
    occupied = set().union(*(contacts[i] for i in selected))
    candidates = [i for i,family in body_families.items() if i not in selected and families[family] >= 2
                  and not contacts[i]&occupied]
    if len(candidates)+len(selected) <= len(tags):
        for i in candidates:
            if not any(contacts[i]&contacts[j] for j in candidates if j != i):
                selected[i] = None
    for i,j in selected.items():
        _, layer, handle, body, _, _ = outlines[i]
        marks[handle] = tags[j] if j is not None else cad_system_marks.Mark(
            "", "INDOOR", None, 1, ((body[0]+body[2])/2,(body[1]+body[3])/2), 0, (handle,))
        for entity, _, _, candidate_layer in shapes:
            if candidate_layer == layer and cad_sheets.contains_box([body], bounds[entity.dxf.handle]):
                roles[entity.dxf.handle] = "UNIT_LABEL"
    return roles, marks


def infer(reader, labels, mm_per_unit, model_kinds=None, powers=None, attribute_marks=()):
    from . import cad_graph as cg

    if not reader.frames:
        return {}, {}
    if len(reader.frames) != len(set(reader.frames.values())):
        frames,borders = reader.frames,reader.borders
        scopes = list(cad_system_marks.sheet_groups(frames,borders,cg.TIE_MM/mm_per_unit))
        if len(scopes) == 1:
            return {},{}
        roles,units = {},{}
        try:
            for scope,edges in scopes:
                reader.frames,reader.borders = scope,edges
                found,marks = infer(reader,labels,mm_per_unit,model_kinds,powers,attribute_marks)
                roles.update(found)
                units.update(marks)
        finally:
            reader.frames,reader.borders = frames,borders
        return roles,units
    labels = cad_system_marks._labels(reader, labels)
    model_kinds = model_kinds or {}
    powers = powers or {}
    diagram = cad_system_marks._diagram_marks(reader, labels, model_kinds, powers, reader.borders, attribute_marks)
    if not diagram:
        return {}, {}
    roles, units = {}, {}
    bounds_cache = {}
    for box in reader.frames:
        sheet_tags = cad_system_marks._sheet_marks(reader, labels, box, model_kinds, powers, attribute_marks)
        existing_tags = [tag for tag in sheet_tags if tag.kind == "INDOOR" and tag.existing and tag.name in diagram]
        if existing_tags:
            paired = defaultdict(list)
            for insert in reader.doc.modelspace().query("INSERT"):
                if (insert.mcount != 1 or insert.xdata or geo.unit_kinds(insert.dxf.name) != {"INDOOR"}
                        or reader.role_of(insert) not in (None,"UNKNOWN","UNIT_LABEL","ANNOTATION")):
                    continue
                block = insert.block()
                if not block or sum(e.dxftype() in ("LINE","ARC","LWPOLYLINE","POLYLINE") for e in block) < 4:
                    continue
                try:
                    extent = cad_sheets._local_bounds(block.block_record,block,bounds_cache)
                    body = geo.box([(p.x,p.y) for p in insert.matrix44().transform_vertices(extent.cube_vertices())])
                except (ValueError,TypeError,AttributeError):
                    continue
                if not cad_sheets.contains_box([box],body):
                    continue
                matches = [tag for tag in existing_tags if body[0] <= tag.at[0] <= body[2]
                           and geo.box_distance(tag.at,body) <= 22*tag.height]
                if len(matches) == 1:
                    paired[matches[0]].append(insert)
            if len(paired) == len(existing_tags) and all(len(values) == 1 for values in paired.values()):
                for tag,values in paired.items():
                    handle = values[0].dxf.handle
                    roles[handle] = "UNIT_LABEL"
                    units[handle] = tag
        tags = [tag for tag in sheet_tags if tag.kind == "OUTDOOR" and tag.name in diagram and not tag.existing]
        if not tags:
            continue
        hardware, unknown = [], []
        def body_of(insert):
            block = insert.block()
            if not block or sum(e.dxftype() in ("LINE","ARC","CIRCLE","LWPOLYLINE","POLYLINE","INSERT") for e in block) < 4:
                return None
            try:
                extent = cad_sheets._local_bounds(block.block_record,block,bounds_cache)
                body = geo.box([(p.x,p.y) for p in insert.matrix44().transform_vertices(extent.cube_vertices())])
            except (ValueError,TypeError,AttributeError):
                return None
            return body if cad_sheets.contains_box([box],body) else None

        for insert in reader.doc.modelspace().query("INSERT"):
            hp = cad_plan_links._CAPACITY.findall(insert.dxf.name) if powers else ()
            hp_match = len(hp) == 1 and any(tag.capacity is not None and int(hp[0][0] or hp[0][1]) <= tag.capacity <= int(hp[0][1])
                                             for tag in tags)
            named = geo.unit_kinds(insert.dxf.name) == {"OUTDOOR"} or hp_match
            if (insert.mcount != 1 or insert.xdata
                    or geo.equipment_support(insert.dxf.name)
                    or not named and not reader.pipes
                    or reader.role_of(insert) not in ((None, "UNKNOWN", "ANNOTATION", "UNIT_LABEL", "PIPE_TAG","TITLE_BLOCK")
                                                      if hp_match else (None, "UNKNOWN", "ANNOTATION", "UNIT_LABEL", "PIPE_TAG"))):
                continue
            if not named:
                unknown.append(insert)
            elif body := body_of(insert):
                hardware.append((insert,body))
        verified = {}
        if not hardware:
            families = defaultdict(list)
            for insert in unknown:
                if (body := body_of(insert)) and any(geo.box_distance(tag.at,body) <= 22*tag.height for tag in tags):
                    families[insert.dxf.name].append((insert,body))
            matches = []
            for family in families.values():
                if len(family) != len(tags):
                    continue
                contacts = {}
                for insert,body in family:
                    points = {p[:2] for pipe in reader.pipes for p in (pipe.points[0],pipe.points[-1])
                              if geo.box_distance(p[:2],body) <= cg.PORT_MM/mm_per_unit}
                    paths = []
                    for entity in insert.block().query("LINE ARC LWPOLYLINE POLYLINE"):
                        vertices,bad = geo.polyline_points(entity,insert.matrix44())
                        if not bad and len(vertices)>=2:
                            paths.append(vertices)
                    hits = tuple(p for p in points if any(geo.project(p,a,b)[0] <= cg.PORT_MM/mm_per_unit
                                 for path in paths for a,b in zip(path,path[1:])))
                    if len(hits) == 1:
                        contacts[insert.dxf.handle] = hits
                if len(contacts) == len(family):
                    matches.append((family,contacts))
            if len(matches) == 1:
                hardware,verified = matches[0]
        if len(hardware) == len(tags):
            for insert,body in hardware:
                if reader.role_of(insert) == "UNIT_LABEL" and not verified:
                    continue
                handle = insert.dxf.handle
                roles[handle] = "UNIT_LABEL"
                units[handle] = cad_system_marks.Mark("", "OUTDOOR", None, 1,
                    ((body[0]+body[2])/2,(body[1]+body[3])/2), 0, (handle,), ports=verified.get(handle,()))
    ehp_boxes = set()
    if powers:
        matrix = Matrix44()
        geometry = []
        for entity in reader.doc.modelspace().query("LINE ARC LWPOLYLINE POLYLINE CIRCLE"):
            if entity.xdata or reader.role_of(entity) not in (None, "UNKNOWN", "UNIT_LABEL", "ANNOTATION", "TITLE_BLOCK"):
                continue
            points, bad = geo.polyline_points(entity, matrix)
            if not bad and len(points) >= 2:
                body = geo.box(points)
                if cad_sheets.contains_box(reader.frames, body):
                    geometry.append(((entity, matrix, "", entity.dxf.layer), body))
        for box in reader.frames:
            local = [label for label in labels if cad_sheets.contains([box], label.x, label.y)]
            tags = [mark for mark in cad_system_marks._plan_names(
                cad_system_marks._numbered_ehp(reader, local, box, powers), diagram) if mark.name in diagram or not mark.name]
            found_roles, found_marks = _ehp_outline_roles(reader, tags, box, mm_per_unit, geometry)
            roles.update(found_roles)
            units.update(found_marks)
            if found_roles:
                ehp_boxes.add(box)
    if reader.pipes and any(n.kind == "INDOOR" for n in reader.nodes):
        return roles, units
    text_cache = {}
    plans = []
    repeated = Counter()
    for box in reader.frames:
        if box in ehp_boxes:
            continue
        tags = [tag for tag in cad_system_marks._sheet_marks(reader, labels, box, model_kinds, powers, attribute_marks)
                if tag.kind == "INDOOR" and tag.name in diagram]
        if len(tags) < 2 or any(tag.quantity != 1 for tag in tags):
            continue
        families = defaultdict(list)
        for insert in reader.doc.modelspace().query("INSERT"):
            if insert.mcount != 1 or insert.xdata or reader.role_of(insert) not in (
                    None, "UNKNOWN", "ANNOTATION", "PIPE_TAG", "UNIT_LABEL"):
                continue
            if reader._block_any(insert.dxf.name, text_cache,
                                 lambda e: e.dxftype() in ("TEXT", "MTEXT", "ATTDEF", "ATTRIB")):
                continue
            if block := insert.block():
                try:
                    key = block.block_record
                    extent = cad_sheets._local_bounds(key, block, bounds_cache)
                    body = geo.box([(p.x, p.y) for p in insert.matrix44().transform_vertices(extent.cube_vertices())])
                except (ValueError, TypeError, AttributeError):
                    continue
                if cad_sheets.contains_box([box], body) and not any(cad_sheets.contains([body], *tag.at) for tag in tags):
                    families[insert.dxf.name, insert.dxf.layer].append((insert.dxf.handle, body))
        plans.append((box, tags, families))
        repeated.update(key for key, members in families.items() if len(members) == len(tags))
    matched_plans, supported = [], set()
    for box, tags, families in plans:
        matches = []
        for key, members in families.items():
            if len(members) != len(tags):
                continue
            distances = [[geo.box_distance(tag.at, body) for tag in tags] for _, body in members]
            choices = [geo.nearest([(d, j) for j, d in enumerate(row) if d <= max(
                cg.MARK_MM/mm_per_unit, 22*tags[j].height)], tie=cg.TIE_MM/mm_per_unit) for row in distances]
            matched = {i: j for i, j in enumerate(choices) if j is not None and
                       geo.nearest([(row[j], k) for k, row in enumerate(distances)],
                                   tie=cg.TIE_MM/mm_per_unit) == i}
            if (len(matched) <= len(tags)/2 or len(matched) < 2) and repeated[key] < 2:
                continue
            if len(matched) >= 2:
                supported.add(key)
            # 여러 장비에서 반복되는 이름표 배치 방향으로 나머지 짝을 대조한다.
            def center(body):
                return (body[0]+body[2])/2, (body[1]+body[3])/2

            offsets = [tuple(a-b for a, b in zip(center(members[i][1]), tags[j].at)) for i, j in matched.items()]
            missing = set(range(len(tags)))-set(matched.values())
            candidates = defaultdict(set)
            for i, (_, body) in enumerate(members):
                if i in matched:
                    continue
                for j in missing:
                    offset = tuple(a-b for a, b in zip(center(body), tags[j].at))
                    if sum(math.dist(offset, reference) < tags[j].height for reference in offsets) >= 2:
                        candidates[i].add(j)
            for i, possible in candidates.items():
                if len(possible) == 1 and sum(possible == other for other in candidates.values()) == 1:
                    matched[i] = next(iter(possible))
            matches.append((key, [(handle, body, tags[matched[i]] if i in matched else
                                   cad_system_marks.Mark("", "INDOOR", None, 1, center(body), 0, ()))
                                  for i, (handle, body) in enumerate(members)]))
        matched_plans.append((box, matches))
    for box, matches in matched_plans:
        matches = [hardware for key, hardware in matches if key in supported]
        if len(matches) != 1:
            continue
        hardware = matches[0]
        ports = {handle: reader._points(reader.doc.entitydb[handle], Matrix44()) for handle, _, _ in hardware}
        # 색은 같은 종류의 선을 묶는 데만 쓴다. 분기관과 장비에 실제로 닿는 선만 냉매 배관으로 본다.
        styles, outlines = defaultdict(list), []
        for entity in reader.doc.modelspace().query("LINE ARC LWPOLYLINE POLYLINE"):
            role = reader.role_of(entity)
            if entity.xdata or role in ("DEMOLITION", "TITLE_BLOCK", "LEGEND_TABLE"):
                continue
            points, bad = geo.polyline_points(entity, Matrix44())
            if bad or len(points) < 2 or not cad_sheets.contains_box([box], geo.box(points)):
                continue
            pipe = cg.Pipe(entity.dxf.handle, "", points, layer=entity.dxf.layer)
            style = entity.dxf.layer, entity.dxf.color, entity.dxf.linetype, entity.dxf.get("true_color")
            if len(points) >= 5 and points[0][:2] == points[-1][:2] and max(
                    math.dist(p[:2], points[0][:2]) for p in points) <= 1500/mm_per_unit:
                if role not in ("ARCH_BACKGROUND", "DRAIN_PIPE"):
                    outlines.append(pipe)
            else:
                # 다른 역할의 선이 관경 지시선과 더 가까우면 근처의 냉매 후보에 잘못 붙이지 않는다.
                styles[style].append(pipe)
        inserted = set()
        for insert in reader.doc.modelspace().query("INSERT"):
            if insert.xdata or reader.role_of(insert) not in (None, "UNKNOWN", "ANNOTATION", "PIPE_TAG", "UNIT_LABEL"):
                continue
            point = insert.ocs().to_wcs(insert.dxf.insert)
            if not cad_sheets.contains([box],point.x,point.y):
                continue
            if points := cad_terminals.inserted_outline(insert, mm_per_unit):
                if cad_sheets.contains_box([box], geo.box(points)):
                    outlines.append(cg.Pipe(insert.dxf.handle, "", points, layer=insert.dxf.layer))
                    inserted.add(insert.dxf.handle)
        contacts = {}
        touching = {}
        for style, pipes in styles.items():
            local = {pipe.handle: {handle for handle, body, _ in hardware if any(
                geo.box_distance(p[:2], body) <= cg.PORT_MM/mm_per_unit or
                any(math.dist(p[:2], port) <= cg.PORT_MM/mm_per_unit for port in ports[handle])
                for p in (pipe.points[0], pipe.points[-1]))} for pipe in pipes}
            if len(set().union(*local.values())) >= 2:
                touching[style] = pipes
                if reader.role.get(style[0].casefold()) not in ("ARCH_BACKGROUND", "DRAIN_PIPE"):
                    contacts.update(local)
        diameter_hits = defaultdict(set)
        drains = set()
        leaders = []
        for entity in reader.doc.modelspace().query("LEADER"):
            pts = list(entity.vertices)
            if len(pts) >= 2 and all(cad_sheets.contains([box], p[0], p[1]) for p in pts):
                leaders.append(((pts[-1][0], pts[-1][1]), (pts[0][0], pts[0][1])))
        for style, pipes in styles.items():
            if style in touching or reader.role.get(style[0].casefold()) not in ("PIPE_TAG", "ANNOTATION", "UNKNOWN", None):
                continue
            for pipe in pipes:
                a, b = pipe.points[0][:2], pipe.points[-1][:2]
                leaders.extend(((a, b), (b, a)))
        leader_index = geo.BoxIndex(2000/mm_per_unit)
        for i, (end, _) in enumerate(leaders):
            leader_index.add((*end, *end), i)

        def nearest_style(point, limit):
            ranked = []
            for style, pipes in touching.items():
                if pipes:
                    distance, handle = min((cg._dist_to_polyline(point, pipe.points), pipe.handle) for pipe in pipes)
                    if distance <= limit/mm_per_unit:
                        ranked.append((distance, (style, handle)))
            ranked.sort(key=lambda row: row[0])
            if ranked and (len(ranked) == 1 or ranked[1][0]-ranked[0][0] > cg.TIE_MM/mm_per_unit
                           and ranked[1][0] >= 1.3*ranked[0][0]):
                return ranked[0][1]
            return None

        for label in labels:
            if not cad_sheets.contains([box], label.x, label.y) or label.role == "LEGEND_TABLE":
                continue
            _, liquid, gas = cad_text._parse_diameter(label.text)
            pair = liquid is not None and gas is not None
            if not pair and (match := re.fullmatch(r"(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)", label.text.strip())):
                # 기호가 생략된 관경은 인치 규격의 두 값이 실제 배관에 닿는 경우에만 쓴다.
                a, b = map(float, match.groups())
                pair = a != b and all(cad_text.MIN_PIPE_MM <= d <= cad_text.MAX_PIPE_MM
                                      and abs(d - round(d / 3.175) * 3.175) <= .02 for d in (a, b))
            drain = bool(re.search(r"방류|드레인|배수", label.text))
            if not (pair or drain):
                continue
            point = (label.x, label.y)
            reach = max(cg.LEADER_TAG_MM/mm_per_unit, 2*label.height)
            if drain:
                # 배수 지시선은 실제 끝이 배관에 닿고 글자에 가장 가까운 지시선만 근거로 쓴다.
                drain_hits = [(math.dist(point,end), hit) for i in leader_index.near(point, reach)
                              for end,tip in (leaders[i],) if math.dist(point,end) <= reach
                              and (hit := nearest_style(tip, cg.PORT_MM))]
                if hit := geo.nearest(drain_hits, tie=cg.TIE_MM/mm_per_unit):
                    drains.add(hit[0])
            targets = {hit for i in leader_index.near(point, reach) for end, tip in (leaders[i],)
                       if math.dist(point, end) <= reach and (hit := nearest_style(tip, cg.LEADER_PIPE_MM))}
            if len({style for style, _ in targets}) == 1:
                style = next(iter(targets))[0]
                if pair:
                    diameter_hits[style].update(handle for _, handle in targets)
            elif not targets and pair and (hit := nearest_style(point, cg.TAG_PIPE_MM)):
                style, handle = hit
                diameter_hits[style].add(handle)
        for style, pipes in touching.items():
            role = reader.role.get(style[0].casefold())
            if role not in (None, "UNKNOWN", "ANNOTATION", "PIPE_TAG", "REFRIGERANT_PIPE"):
                continue
            _, fittings = cad_terminals.fittings(pipes+outlines, mm_per_unit)
            accepted = _verified_pipes(pipes, fittings, contacts, diameter_hits[style],
                                       role == "REFRIGERANT_PIPE", cg.PORT_MM/mm_per_unit)
            # 지시선이 다른 종류의 선에 겹쳐 닿는 경우 실제 분기관 세 면과 여러 장비가 연결된 근거를 대조한다.
            if style in drains and sum(fitting.handle in accepted for fitting, *_ in fittings) < 2:
                continue
            if accepted and any(fitting.handle in accepted for fitting, *_ in fittings):
                accepted.update(_verified_pipes(pipes, fittings, contacts, diameter_hits[style],
                                                role == "REFRIGERANT_PIPE", cg.PORT_MM/mm_per_unit, True))
            for handle in accepted:
                if reader.role_of(reader.doc.entitydb[handle]) not in ("BRANCH_FITTING", "DEMOLITION", "DRAIN_PIPE", "ARCH_BACKGROUND"):
                    roles[handle] = "BRANCH_FITTING" if handle in inserted else "REFRIGERANT_PIPE"
        contacted = set().union(*contacts.values())
        for handle, _, tag in hardware:
            if not tag.name and handle not in contacted:
                continue
            roles[handle] = "UNIT_LABEL"
            units[handle] = tag
    return roles, units
