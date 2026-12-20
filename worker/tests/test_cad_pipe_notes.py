import ezdxf

from worker import cad_pipe_notes, cad_text


def test_existing_endpoint_requires_original_cold_pipe_and_unique_leader():
    doc = ezdxf.new()
    space = doc.modelspace()
    space.add_text("기존 냉매배관에서 분기", dxfattribs={"insert": (300, 900), "height": 100, "layer": "NOTE"})
    space.add_lwpolyline([(250, 950), (250, 400), (270, 500), (230, 500), (250, 400)],
                         dxfattribs={"layer": "NOTE"})
    space.add_text("기존 드레인에 연결", dxfattribs={"insert": (300, 600), "height": 100, "layer": "NOTE"})
    roles = {"NOTE": "ANNOTATION", "PIPE": "REFRIGERANT_PIPE"}
    labels = cad_text.note_labels(doc, roles)
    terminal = {"x": 260., "y": 400., "handle": "ab", "kind": "OPEN", "floor": "1층"}
    systems = [{"key": "PIPE-1", "graph": {"terminals": [terminal], "candidates": [], "pipes": []}}]
    region = {"id": "floor-1", "floor": "1층", "label": "1층", "purpose": "INSTALLATION",
              "outline": [[0, 0], [3000, 0], [3000, 3000], [0, 3000], [0, 0]]}
    notes = cad_pipe_notes.collect(doc, roles, labels, systems, [region], {(0,0,3000,3000): "newPlan"}, 1.)
    existing = next(n for n in notes if n["medium"] == "REFRIGERANT")
    drain = next(n for n in notes if n["medium"] == "DRAIN")
    assert existing["kind"] == "EXISTING_CONNECTION"
    assert existing["status"] == "ATTACHED"
    assert existing["terminal"] == [260., 400.]
    assert terminal["kind"] == "EXISTING_PIPE"
    assert drain["terminal"] is None


def test_semantics_keep_non_refrigerant_and_global_conditions_separate():
    classify = cad_pipe_notes.classify
    assert classify("기존 중앙제어선에 연결")[0:2] == ("UNRELATED", "OTHER")
    assert classify("기존 GHP 실외기에 연결", "도시가스배관 평면도")[0:2] == ("UNRELATED", "OTHER")
    assert classify("기존드레인 연결")[0:2] == ("EXISTING_CONNECTION", "DRAIN")
    assert classify("기존 냉매배관, 배수배관은 재사용하되 분기관, 통신선, 제어선은 교체하여 연결한다.")[0:2] == ("REUSE", "MIXED")
    assert classify("2층으로 분지.")[0] == "FLOOR_TRANSFER"
    assert classify("4층 13번실외기에 화장실 추가및 배관연결")[0] == "OUTDOOR_CONNECTION"
    assert cad_pipe_notes.relevant("13번실외기에 화장실 추가")
    assert classify("13번실외기에 화장실 추가")[0] == "OUTDOOR_CONNECTION"
    assert cad_pipe_notes.relevant("기존 멀티형 냉매배관은 사용하므로, 마감 후 냉매 충진")
    assert classify("기존 멀티형 냉매배관은 사용하므로, 마감 후 냉매 충진")[0] == "REUSE"
    assert classify("추후공사 대비 배관 설치")[0] == "FUTURE_END"
    assert classify("벽체코아")[0] == "UNRELATED"
    assert classify("코아작업(2EA)")[0] == "UNKNOWN"
    assert classify("보 및 슬라브 타공 부위")[0] == "UNKNOWN"
    assert classify("1층 소화배관 평면도에 연결")[0:2] == ("UNRELATED", "OTHER")
    assert classify("기존 가대는 도색 후 재사용")[0:2] == ("UNRELATED", "OTHER")
    assert classify("실외기간 연결분지관")[0] == "UNRELATED"


def test_explicit_pipe_action_survives_specification_qualifiers():
    classify = cad_pipe_notes.classify
    assert classify("기존 냉매배관에 연결 (감독관 협의)")[0] == "EXISTING_CONNECTION"
    assert classify("기존 냉매배관 분기 (관경 확인)")[0] == "EXISTING_CONNECTION"
    assert classify("기존 냉매배관은 재사용 (보온재 교체)")[0] == "REUSE"
    assert classify("추후공사 대비 배관 설치 (보온재 19T)")[0] == "FUTURE_END"
    assert classify("기존 실외기에 냉매배관 연결")[0] == "OUTDOOR_CONNECTION"
    assert classify("6번 실외기로 연결 (관경 확인)")[0] == "OUTDOOR_CONNECTION"
    assert classify("6층에 연결 (감독관 협의)")[0] == "FLOOR_TRANSFER"
    assert classify("기존 냉매배관 커버 철거 후 도색")[0] == "UNRELATED"
    assert classify("기존 냉매배관 분기관 규격")[0] != "EXISTING_CONNECTION"
    assert classify("실내기 철거 후 받침 재사용")[0] == "UNKNOWN"
    assert classify("기존 배관에 연결 (스리브 확인)") == ("EXISTING_CONNECTION", "MIXED")
    assert classify("기존 배관 재사용 (통신선 교체)") == ("REUSE", "MIXED")
    assert classify("기존 통신선 배관에 연결") == ("UNRELATED", "OTHER")
    assert classify("기존 가스배관에 연결") == ("UNRELATED", "OTHER")


def test_protected_pipe_end_cannot_be_reconnected_via_outdoor_unit():
    from worker import cad_graph as cg, cad_plan_links
    from worker.tests.test_cad_graph import middle_gap

    doc, roles, _ = middle_gap()
    g = cg._Graph(cg._Reader(doc, roles), 1)
    root, = (v for v in g.kind if g.kind[v] == "OUTDOOR")
    end = cg._outdoor_end(g, root)
    assert end != root and g.kind[end] == "OPEN"
    g.note_terminal_kinds[end] = "EXISTING_PIPE"
    assert not cad_plan_links.assemble(g, root, (end,))
    g.kind[end] = "EXISTING_PIPE"
    other = next(v for v in g.kind if g.kind[v] == "OPEN" and v != end)
    row = {"from": list(g.at[root]), "to": list(g.at[other]), "floors": 0}
    assert cg._link_hints(g, [row], 500) == 1
    assert not g.applied_links


def test_note_batch_bounds_the_length_of_required_quotes():
    from uuid import uuid4
    from worker.gateway.context import WorkerContext
    from worker.roles.contract import DocumentRef, RoleLimits
    from worker.roles.l1_layer.pipe_notes import PipeNoteModule

    notes = [{"id": str(i), "text": "긴 문구" * 100, "kind": "UNKNOWN", "status": "HELD",
              "globalCondition": False} for i in range(7)]
    tasks = PipeNoteModule(notes).prepare(WorkerContext(uuid4(), [], RoleLimits()),
                                         DocumentRef(id=uuid4(), role="DRAWING", file_name="drawing.dxf", extension="dxf"))
    assert [len(task.private["notes"]) for task in tasks] == [3, 3, 1]
    assert [key for task in tasks for key in task.private["notes"]] == [str(i) for i in range(7)]


def test_specification_clauses_keep_the_actual_original_without_attaching_a_terminal():
    doc = ezdxf.new()
    space = doc.modelspace()
    space.add_mtext("- 기존 냉매배관, 배수배관은 재사용하되 분기관은 교체한다.\\P- 기존 냉매배관에서 분기",
                    dxfattribs={"insert": (500, 500), "char_height": 50, "layer": "NOTE"})
    roles = {"NOTE": "ANNOTATION"}
    labels = cad_text.note_labels(doc, roles)
    notes = cad_pipe_notes.collect(doc, roles, labels, [], [], {}, 1.)
    assert len(notes) == 2
    assert notes[0]["globalCondition"] and notes[0]["kind"] == "REUSE"
    assert notes[1]["kind"] == "EXISTING_CONNECTION" and notes[1]["terminal"] is None
    assert notes[0]["handle"] == notes[1]["handle"]


def test_model_failure_or_disagreement_only_holds_the_phrase():
    from uuid import uuid4
    from worker import jobs
    from worker.gateway.budget import Budget
    from worker.gateway.providers.fake import FakeProvider
    from worker.roles.contract import RoleLimits
    from worker.roles.l1_layer import pipe_notes

    def note(i):
        return {"id": f"note-{i}", "handle": str(i), "text": f"도면의 참고 문구 {i}",
                "point": [i, 100.0], "layer": "NOTE", "floor": "1층", "sheet": "설치 평면도",
                "medium": "UNKNOWN", "kind": "UNKNOWN", "status": "HELD", "source": "CODE", "globalCondition": False,
                "reason": "문구 확인 필요", "terminal": None, "nearby": []}

    class Route:
        def __init__(self, left, right):
            self.left, self.right = FakeProvider([left], "left"), FakeProvider([right], "right")

        def provider(self, role):
            return self.left

        def verifier_provider(self, role):
            return self.right

        def limits(self, role):
            return RoleLimits()

    def response(i, kind, quote=None):
        return {"id": f"note-{i}", "kind": kind, "quote": note(i)["text"] if quote is None else quote}

    job = {"id": uuid4(), "document_id": uuid4(), "file_name": "a.dxf", "ai_enabled": True}
    notes = [note(1), note(2), note(3)]
    routing = Route({"notes": [response(1, "UNRELATED"), response(2, "EXISTING_CONNECTION"), response(3, "REUSE")]},
                    {"notes": [response(1, "UNRELATED"), response(2, "REUSE"), response(3, "REUSE", "다른 문구")]})
    jobs.suggest_pipe_notes(job, notes, (pipe_notes.MODULE, routing),
                            Budget(10, 60, 1.0, {"left": (0.1, 0.5), "right": (0.1, 0.5)}), lambda: None)
    assert (notes[0]["kind"], notes[0]["status"], notes[0]["source"]) == ("UNRELATED", "IGNORED", "AI")
    assert (notes[1]["kind"], notes[1]["holdCode"]) == ("UNKNOWN", "AI_DISAGREE")
    assert (notes[2]["kind"], notes[2]["holdCode"]) == ("UNKNOWN", "AI_NO_EVIDENCE")
    assert all(n["terminal"] is None for n in notes)

    notes = [note(1)]
    routing = Route(TimeoutError(), {"notes": [response(1, "EXISTING_CONNECTION")]})
    jobs.suggest_pipe_notes(job, notes, (pipe_notes.MODULE, routing),
                            Budget(10, 60, 1.0, {"left": (0.1, 0.5), "right": (0.1, 0.5)}), lambda: None)
    assert notes[0]["status"] == "HELD" and notes[0]["holdCode"] == "AI_NO_RESPONSE"
    assert notes[0]["terminal"] is None

    notes = [dict(note(1), text="모호한 코아 문구")]
    same = {"notes": [response(1, "FLOOR_TRANSFER", "모호한 코아 문구")]}
    routing = Route(same, same)
    jobs.suggest_pipe_notes(job, notes, (pipe_notes.MODULE, routing),
                            Budget(10, 60, 1.0, {"left": (0.1, 0.5), "right": (0.1, 0.5)}), lambda: None)
    assert notes[0]["status"] == "HELD" and notes[0]["holdCode"] == "AI_NO_EVIDENCE"
    notes = [dict(note(1), text="실외기 철거 후 장비기초 재사용")]
    same = {"notes": [response(1, "DEMOLITION", "실외기 철거 후 장비기초 재사용")]}
    routing = Route(same, same)
    jobs.suggest_pipe_notes(job, notes, (pipe_notes.MODULE, routing),
                            Budget(10, 60, 1.0, {"left": (0.1, 0.5), "right": (0.1, 0.5)}), lambda: None)
    assert notes[0]["kind"] == "UNKNOWN" and notes[0]["holdCode"] == "AI_NO_EVIDENCE"


def test_conflicting_leaders_and_nested_drain_arc_are_not_cold_pipe_evidence():
    label = cad_text.Label('N', '', 'NOTE', 'ANNOTATION', 600., 100., 100., '기존 냉매배관에서 분기', 'OTHER')
    leaders = [cad_pipe_notes.Leader('A', '', 'NOTE', (20., 100.), (300., 400.)),
               cad_pipe_notes.Leader('B', '', 'NOTE', (40., 100.), (900., 400.))]
    assert cad_pipe_notes._leader_for(label, leaders) == (None, True)

    doc = ezdxf.new()
    block = doc.blocks.new('DRAIN')
    block.add_arc((0, 0), 100, 0, 90, dxfattribs={'layer': 'DRAIN'})
    doc.modelspace().add_blockref('DRAIN', (100, 100))
    paths = cad_pipe_notes._drain_paths(doc, {'DRAIN': 'DRAIN_PIPE'})
    assert len(paths) == 1
    region = {'id':'floor-1', 'floor':'1층', 'label':'1층', 'purpose':'INSTALLATION',
              'outline': [[0,0],[1000,0],[1000,1000],[0,1000],[0,0]]}
    end = {'x': 200., 'y': 100., 'handle': 'P', 'kind': 'OPEN'}
    generic = cad_text.Label('N', '', 'NOTE', 'ANNOTATION', 500., 100., 100., '기존 배관에 연결', 'OTHER')
    leader = cad_pipe_notes.Leader('A', '', 'NOTE', (300., 100.), (200., 100.))
    assert cad_pipe_notes._terminal_match(generic, {'medium':'UNKNOWN'}, leader, region,
                                          [('P-1',end)], [region], 1., [], paths) is None
    other = {**end, 'x': 201.}
    assert cad_pipe_notes._terminal_match(generic, {'medium':'UNKNOWN'}, leader, region,
                                          [('P-1',end),('P-2',other)], [region], 1., [], []) is None


def test_recommendation_removal_uses_physical_coordinate_tolerance():
    doc = ezdxf.new()
    region = {'id':'floor-1', 'floor':'1층', 'label':'1층', 'purpose':'INSTALLATION',
              'outline': [[0,0],[1,0],[1,1],[0,1],[0,0]]}
    label = cad_text.Label('N', '', 'NOTE', 'ANNOTATION', .35, .1, .1, '기존 냉매배관에서 분기', 'OTHER')
    end = {'x': .35, 'y': .1, 'handle': 'P', 'kind': 'OPEN'}
    suggestion = {'candidate':'GAP-example', 'from':[.35/.001,.1/.001], 'to':[900.,900.]}
    graph = {'terminals':[end], 'pipes':[], 'candidates':[], 'suggestions':[suggestion]}
    notes=cad_pipe_notes.collect(doc, {'NOTE':'ANNOTATION'}, [label], [{'key':'P-1','graph':graph}],
                                 [region], {(0,0,1,1):'newPlan'}, 1000.)
    assert notes[0]['status'] == 'ATTACHED'
    assert graph['suggestions'] == []


def test_worker_completes_analysis_when_one_note_model_fails(tmp_path, monkeypatch):
    from worker import jobs
    from worker.gateway.providers.fake import FakeProvider
    from worker.gateway.routing import Routing
    from worker.tests.test_skeleton_worker import AI_JOB, FakeDb, FakeStorage

    doc = ezdxf.new()
    doc.modelspace().add_line((0, 0), (100, 100))
    doc.modelspace().add_text('코아작업(2EA)', dxfattribs={'insert':(100, 100), 'height':10})
    source = tmp_path/'drawing.dxf'
    doc.saveas(source)
    monkeypatch.setenv('OPENAI_API_KEY', '시험값')
    monkeypatch.setenv('ANTHROPIC_API_KEY', '시험값')
    primary = FakeProvider([TimeoutError()], 'gpt-6-luna')
    verifier = FakeProvider([{'notes':[{'id':'note-1','kind':'UNKNOWN','quote':'코아작업(2EA)'}]}], 'claude-haiku-5-5')
    monkeypatch.setattr(Routing, 'provider', lambda self, role, provider=None, effort_key='effort': verifier if provider == 'haiku' else primary)
    db = FakeDb(analysis={**AI_JOB, 'input_json': {'layerRoles': {}}})
    assert jobs.run_once(db, FakeStorage(source))
    assert db.calls[-1][0] == 'finish_analysis'
    assert db.ai_config['L1_NOTE']['verifier'] == {'model': 'claude-haiku-5-5', 'effort': 'low'}
    notes = db.calls[-1][3]['pipeNotes']
    assert len(notes) == 1 and notes[0]['status'] == 'HELD'
    assert notes[0]['terminal'] is None and notes[0]['holdCode'] == 'AI_NO_RESPONSE'


def test_note_plan_requires_both_model_keys(monkeypatch):
    from worker import jobs

    monkeypatch.setenv('OPENAI_API_KEY', '시험값')
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    assert jobs.ai_plan(True, 'L1_NOTE') is None
