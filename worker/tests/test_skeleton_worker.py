"""MS 골격 워커: S2 레이어 요약, 고정 계통 출력, 작업 한 건 처리의 성공과 실패 (개발 계획 v1.0 PR 6B)."""
import hashlib
import shutil
import uuid
from pathlib import Path

import ezdxf
import pytest

from worker import jobs, model_match
from worker.cad import layer_summary, read_dxf, to_dxf
from worker.cad_text import ScheduleRow
from worker.export import skeleton
from worker.export.catalog import load_export_catalog
from worker.export.shd_archive import read_shd, write_shd
from worker.export.shd_tree import build_tree
from worker.gateway.providers.fake import FakeProvider
from worker.gateway.routing import Routing


@pytest.fixture
def dxf(tmp_path):
    doc = ezdxf.new()
    msp = doc.modelspace()
    doc.layers.add("DVM_PIPE")
    doc.layers.add("빈 레이어")
    for _ in range(2):
        msp.add_lwpolyline([(0, 0), (1, 1)], dxfattribs={"layer": "DVM_PIPE"})
    msp.add_text("RNW0721C2S", dxfattribs={"layer": "DVM_PIPE"})
    msp.add_text("RNW0721C2S", dxfattribs={"layer": "DVM_PIPE"})       # 같은 글자는 한 번만
    for i in range(12):
        msp.add_mtext(f"실{i}", dxfattribs={"layer": "ROOM"})
    path = tmp_path / "input.dxf"
    doc.saveas(path)
    return path


def by_name(layers):
    return {layer["name"]: layer for layer in layers}


def test_layer_summary_counts_entities_and_samples_text(dxf):
    layers = by_name(layer_summary(read_dxf(dxf)))
    assert layers["DVM_PIPE"]["entityCounts"] == {"LWPOLYLINE": 2, "TEXT": 2}
    assert layers["DVM_PIPE"]["textSamples"] == ["RNW0721C2S"]
    assert layers["ROOM"]["entityCounts"] == {"MTEXT": 12}
    assert len(layers["ROOM"]["textSamples"]) == 10                  # 계약 1.2: 최대 10개
    assert layers["빈 레이어"] == {"name": "빈 레이어", "entityCounts": {}, "textSamples": []}


def test_layer_summary_counts_block_contents_once_per_definition(tmp_path):
    """시연 도면(도면 A)은 배관, 장비 개체가 층 블록 안에만 있다. 블록 안 개체도 자기 레이어로 센다(PR 11A)"""
    doc = ezdxf.new()
    floor = doc.blocks.new("FLOOR_1")
    floor.add_lwpolyline([(0, 0), (1, 0)], dxfattribs={"layer": "DVM_PIPE"})
    floor.add_text("Ø9.52", dxfattribs={"layer": "DVM_PIPE"})
    floor.add_blockref("UNIT", (0, 0), dxfattribs={"layer": "DVM_INDOOR"})      # 블록 안의 블록
    doc.blocks.new("UNIT").add_circle((0, 0), 1, dxfattribs={"layer": "DVM_INDOOR"})
    doc.blocks.new("UNUSED").add_line((0, 0), (1, 1), dxfattribs={"layer": "안 쓰는 블록"})
    msp = doc.modelspace()
    for x in (0, 100):                                   # 같은 블록을 두 번 넣어도 정의는 한 번 센다
        msp.add_blockref("FLOOR_1", (x, 0), dxfattribs={"layer": "0"})
    path = tmp_path / "blocks.dxf"
    doc.saveas(path)
    layers = by_name(layer_summary(read_dxf(path)))
    assert layers["DVM_PIPE"] == {"name": "DVM_PIPE", "entityCounts": {"LWPOLYLINE": 1, "TEXT": 1}, "textSamples": ["Ø9.52"]}
    assert layers["DVM_INDOOR"]["entityCounts"] == {"INSERT": 1, "CIRCLE": 1}
    assert layers["0"]["entityCounts"] == {"INSERT": 2}
    assert "안 쓰는 블록" not in layers


def test_layer_summary_reads_block_attributes(tmp_path):
    """관경 기호, 실명, 구간 길이가 블록 속성 값으로만 있는 도면이 있다(L1-ACCURACY). 속성은 자기 레이어로 센다.
    0번 레이어 속성은 붙은 INSERT 레이어로, 숨김 속성은 빼고, TEXT가 글자 예시 앞자리를 먼저 차지한다.
    바깥 INSERT의 속성은 넣은 횟수만큼, 블록 정의 안 INSERT의 속성은 정의마다 한 번 센다"""
    doc = ezdxf.new("R2018")                      # 여러 줄 속성은 R2018부터 저장된다
    tag = doc.blocks.new("TAG")
    for name in ("NAME", "ID", "ZERO", "LONG"):
        tag.add_attdef(name, (0, 0))
    floor = doc.blocks.new("FLOOR")
    inner = floor.add_blockref("TAG", (0, 0), dxfattribs={"layer": "INNER_MARK"})
    inner.add_attrib("NAME", "N1", dxfattribs={"layer": "INNER_MARK"})
    msp = doc.modelspace()
    msp.add_text("회의실", dxfattribs={"layer": "ROOM_NAME"})
    for x in (0, 100):                                   # 바깥 INSERT 두 번, 블록 FLOOR 정의는 한 번
        msp.add_blockref("FLOOR", (x, 0))
        mark = msp.add_blockref("TAG", (x, 0), dxfattribs={"layer": "ROOM_MARK"})
        mark.add_attrib("NAME", "로비", dxfattribs={"layer": "ROOM_NAME"})
        mark.add_attrib("ID", "H-1", dxfattribs={"layer": "ROOM_NAME"}).is_invisible = True
        mark.add_attrib("ZERO", f"Z{x}", dxfattribs={"layer": "0"})
    long = msp.add_blockref("TAG", (0, 0), dxfattribs={"layer": "LONG"})
    for i in range(12):
        long.add_attrib("LONG", f"L{i % 11}", dxfattribs={"layer": "LONG"})   # 11종 12개
    msp.add_text("긴글", dxfattribs={"layer": "LONG"})        # 속성 뒤에 넣은 TEXT도 앞자리를 차지한다
    multi = msp.add_blockref("TAG", (0, 0), dxfattribs={"layer": "MULTI"}).add_attrib("NAME", "", dxfattribs={"layer": "MULTI"})
    text = msp.add_mtext("2층\\P로비")
    multi.embed_mtext(text)
    msp.delete_entity(text)
    path = tmp_path / "attribs.dxf"
    doc.saveas(path)
    layers = by_name(layer_summary(read_dxf(path)))
    assert layers["ROOM_NAME"] == {"name": "ROOM_NAME", "entityCounts": {"TEXT": 1, "ATTRIB": 2}, "textSamples": ["회의실", "로비"]}
    assert layers["ROOM_MARK"] == {"name": "ROOM_MARK", "entityCounts": {"INSERT": 2, "ATTRIB": 2}, "textSamples": ["Z0", "Z100"]}
    assert layers["INNER_MARK"] == {"name": "INNER_MARK", "entityCounts": {"INSERT": 1, "ATTRIB": 1}, "textSamples": ["N1"]}
    assert layers["LONG"]["entityCounts"] == {"INSERT": 1, "ATTRIB": 12, "TEXT": 1}
    assert layers["LONG"]["textSamples"] == ["긴글"] + [f"L{i}" for i in range(9)]   # 최대 10개, 중복 제거
    assert layers["MULTI"]["textSamples"] == ["2층\n로비"]                         # 여러 줄 속성도 통째로
    assert "ATTRIB" not in layers["0"]["entityCounts"]
    plain = by_name(layer_summary(read_dxf(path), attribs=False))
    assert plain["ROOM_NAME"] == {"name": "ROOM_NAME", "entityCounts": {"TEXT": 1}, "textSamples": ["회의실"]}


def test_layer_summary_follows_dimension_blocks_and_keeps_distinct_block_names(tmp_path):
    """치수의 익명 블록도 쓰인 블록이다. ezdxf가 구별하는 블록 이름(Maße, MASSE)은 따로 센다(PR 11A 버그 검토 10, 11번)"""
    doc = ezdxf.new()
    msp = doc.modelspace()
    dim = msp.add_linear_dim(base=(0, 5), p1=(0, 0), p2=(10, 0), dxfattribs={"layer": "DIM"})
    dim.render()
    geometry = dim.dimension.dxf.geometry
    for e in doc.blocks[geometry]:
        e.dxf.layer = "DIM_TEXT"
    for name, layer in (("Maße", "A"), ("MASSE", "B")):
        doc.blocks.new(name).add_line((0, 0), (1, 0), dxfattribs={"layer": layer})
        msp.add_blockref(name, (0, 0))
    path = tmp_path / "dim.dxf"
    doc.saveas(path)
    layers = by_name(layer_summary(read_dxf(path)))
    assert layers["DIM"]["entityCounts"] == {"DIMENSION": 1}
    assert layers["DIM_TEXT"]["entityCounts"].get("MTEXT") == 1
    if len({doc.blocks.get("Maße").block_record_handle, doc.blocks.get("MASSE").block_record_handle}) == 2:
        assert (layers["A"]["entityCounts"], layers["B"]["entityCounts"]) == ({"LINE": 1}, {"LINE": 1})


def test_dxf_input_is_used_as_is(dxf, tmp_path):
    assert to_dxf(dxf, tmp_path) == dxf


def test_unknown_extension_is_rejected(tmp_path):
    src = tmp_path / "input.pdf"
    src.write_bytes(b"%PDF")
    with pytest.raises(jobs.JobError, match="UNSUPPORTED_DRAWING"):
        to_dxf(src, tmp_path)


def test_render_export_matches_fixed_snapshot():
    data = jobs.render_export(skeleton.SNAPSHOT)
    assert data == write_shd(build_tree(skeleton.SNAPSHOT, **load_export_catalog().build_kwargs("RPUW082X9V")))
    read_shd(data)


def test_render_export_fails_when_readback_differs(monkeypatch):
    monkeypatch.setattr(jobs, "read_shd", lambda data: (_ for _ in ()).throw(ValueError("잘림")))
    with pytest.raises(jobs.JobError, match="SHD_READBACK_MISMATCH"):
        jobs.render_export(skeleton.SNAPSHOT)


class FakeDb:
    def __init__(self, analysis=None, export=None, lease_ok=True):
        self.analysis, self.export, self.calls, self.lease_ok = analysis, export, [], lease_ok

    def expire_analyses(self):
        pass

    def expire_exports(self):
        pass

    def claim_analysis(self):
        job, self.analysis = self.analysis, None
        return job and {"attempt": 1, "document_id": "d1", "file_name": "도면.dxf", "input_json": {}, "ai_enabled": False, **job}

    def claim_export(self):
        job, self.export = self.export, None
        return job and {"attempt": 1, "format": "SHD", "target_version": "1.9.14.0", **job}

    def record_source(self, analysis_id, attempt, document_id, sha256, parser_version, ai_config, reuse_key):
        self.calls.append(("record_source", analysis_id, attempt, sha256))
        self.ai_config = ai_config
        return True

    def extend_lease(self, analysis_id, attempt):
        self.calls.append(("extend_lease", analysis_id, attempt))
        return self.lease_ok

    def finish_analysis(self, analysis_id, attempt, layers, suggested, graph, candidates=None, roles=None, documents=None,
                        background=None):
        self.calls.append(("finish_analysis", analysis_id, layers, graph, roles))
        self.background = background
        self.suggested, self.candidates = suggested, candidates
        self.documents = documents
        return True

    def finish_export(self, export_id, attempt, object_key, sha256, module_version, upload):
        if not self.lease_ok:
            return False
        upload()
        self.calls.append(("finish_export", export_id, attempt, object_key, sha256, module_version))
        return True

    def fail_analysis(self, analysis_id, attempt, code):
        self.calls.append(("fail_analysis", analysis_id, attempt, code))

    def release_analysis(self, analysis_id, attempt, code):
        self.calls.append(("release_analysis", analysis_id, attempt, code))

    def fail_export(self, job_id, attempt, code):
        self.calls.append(("fail_export", job_id, attempt, code))

    def release_export(self, job_id, attempt, code):
        self.calls.append(("release_export", job_id, attempt, code))


class FakeStorage:
    def __init__(self, source=None):
        self.source, self.uploaded = source, {}

    def download(self, key, path):
        if self.source is None:
            raise OSError("NoSuchKey")
        path.write_bytes(self.source.read_bytes())

    def upload(self, key, data):
        self.uploaded[key] = data


def test_analysis_job_saves_layers_and_fixed_system(dxf):
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.DXF"})
    assert jobs.run_once(db, FakeStorage(dxf)) is True
    assert db.calls[0] == ("record_source", "a1", 1, hashlib.sha256(dxf.read_bytes()).hexdigest())
    (name, analysis_id, layers, graph, roles), = db.calls[1:]
    assert (name, analysis_id, roles) == ("finish_analysis", "a1", None)
    assert graph == {"systems": [{"key": "SKELETON-1", "graph": skeleton.SNAPSHOT, "items": []}], "items": []}
    assert "DVM_PIPE" in by_name(layers)
    assert db.suggested is None             # 층 표기가 없는 도면


def test_first_analysis_uses_only_selected_pdf_and_preserves_floor_suggestion(dxf, monkeypatch):
    from uuid import uuid4

    notice, boq = uuid4(), uuid4()
    db = FakeDb(analysis={"id": "a1", "project_id": "p1", "object_key": "drawing.dxf", "ai_enabled": True,
                          "input_json": {"documentIds": [str(notice), str(boq), str(notice)]}})
    db.selected_documents = lambda project, ids: [
        {"id": notice, "role": "NOTICE", "file_name": "notice.pdf", "object_key": "notice.pdf", "scope_json": {}},
        {"id": boq, "role": "BOQ", "file_name": "boq.xlsx", "object_key": "boq.xlsx", "scope_json": {}},
    ] if project == "p1" and set(ids) == {notice, boq} else []
    storage = FakeStorage(dxf)
    downloads = []
    storage.download_optional = lambda key, path: (downloads.append(key), path.write_bytes(b"pdf"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(jobs, "suggest_inputs", lambda *_: {"floorCount": {"value": 2, "evidenceText": "1F, 2F"}})

    def fake_suggestion(docs, ctx_factory, providers, budget, verifiers, **kwargs):
        assert [doc["documentId"] for doc in docs] == [notice]
        assert docs[0]["path"].read_bytes() == b"pdf"
        assert set(providers) == {"L3"}
        return {"pipingMode": {"value": "REUSE_PIPE", "evidenceText": "기존 배관", "sourceRef": {
            "documentId": notice, "kind": "PDF", "location": {"page": 1}}}, "optionalDocFailed": False}

    monkeypatch.setattr(jobs.analysis_docs.doc_pipeline, "suggest_from_docs", fake_suggestion)
    assert jobs.run_once(db, storage)
    assert downloads == ["notice.pdf"]
    assert db.suggested["floorCount"]["value"] == 2
    assert db.documents["pipingMode"]["value"] == "REUSE_PIPE"


@pytest.mark.parametrize(("role", "suffix"), [("SPEC", ".hwp"), ("NOTICE", ".HWPX")])
def test_analysis_downloads_selected_hwp_and_keeps_document_result(dxf, tmp_path, monkeypatch, role, suffix):
    from zipfile import ZipFile

    doc_id = uuid.uuid4()
    quote = "기존 냉매배관을 재사용한다"
    source = tmp_path / f"spec{suffix}"
    with ZipFile(source, "w") as archive:
        archive.writestr("Contents/section0.xml", f"<section><p><t>1. {quote}</t></p></section>")
    db = FakeDb(analysis={"id": "a1", "project_id": "p1", "object_key": "drawing.dxf", "ai_enabled": True,
                          "input_json": {"documentIds": [str(doc_id)]}})
    db.selected_documents = lambda project, ids: [
        {"id": doc_id, "role": role, "file_name": source.name, "object_key": source.name, "scope_json": {}},
    ] if project == "p1" and ids == [doc_id] else []
    storage = FakeStorage(dxf)
    downloads = []

    def download(key, path):
        downloads.append((key, path.name))
        path.write_bytes(source.read_bytes())

    storage.download_optional = download
    provider = FakeProvider([{"task": "SPEC_RULES", "rules": [{
        "clause_no": "1.", "item": "piping", "attribute": "piping_mode", "operator": "=",
        "value": "REUSE_PIPE", "unit": "", "quote": quote,
    }]}], name="claude-haiku-5-5")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(Routing, "provider", lambda self, role, name=None: provider)
    monkeypatch.setattr(jobs, "suggest_inputs", lambda *_: None)

    assert jobs.run_once(db, storage)
    assert downloads == [(source.name, f"{doc_id}{suffix.lower()}")]
    assert db.documents["optionalDocFailed"] is False
    assert db.documents["pipingMode"]["sourceRef"] == {
        "documentId": doc_id, "kind": "HWP", "location": {"clauseNo": "1.", "section": None},
    }


def test_selected_document_without_consent_stays_off(dxf):
    from uuid import uuid4

    db = FakeDb(analysis={"id": "a1", "object_key": "drawing.dxf", "input_json": {"documentIds": [str(uuid4())]}})
    assert jobs.run_once(db, FakeStorage(dxf))
    assert db.documents is None
    assert [call[0] for call in db.calls] == ["record_source", "finish_analysis"]


@pytest.mark.parametrize("broken", [False, True])
def test_first_analysis_keeps_floors_without_usable_piping_suggestion(dxf, tmp_path, monkeypatch, broken):
    from uuid import uuid4

    from worker.roles.l3_spec.tests.l3_minipdf import write_pdf

    documents = []
    replies = []
    for i, (quote, mode) in enumerate((("Reuse existing pipe", "REUSE_PIPE"), ("Install new piping and route", "NEW_ROUTE"))):
        path = tmp_path / f"notice-{i}.pdf"
        if broken and i == 1:
            path.write_bytes(b"bad pdf")
        else:
            write_pdf(path, [["1. Work", f"1) {quote}"]])
            replies.append({"task": "SPEC_RULES", "rules": [{"clause_no": "1. 1)", "item": "piping",
                            "attribute": "piping_mode", "operator": "=", "value": mode, "unit": "", "quote": quote}]})
        documents.append({"id": uuid4(), "role": "NOTICE", "file_name": path.name, "object_key": str(path), "scope_json": {}})
    db = FakeDb(analysis={"id": "a1", "project_id": "p1", "object_key": "drawing.dxf", "ai_enabled": True,
                          "input_json": {"documentIds": [str(d["id"]) for d in documents], "pipingMode": "NEW_ROUTE"}})
    db.selected_documents = lambda project, ids: documents
    storage = FakeStorage(dxf)
    storage.download_optional = lambda key, path: path.write_bytes(Path(key).read_bytes())
    provider = FakeProvider(replies, name="claude-haiku-5-5")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(Routing, "provider", lambda self, role, name=None: provider)
    monkeypatch.setattr(jobs, "suggest_inputs", lambda *_: {"floorCount": {"value": 2, "evidenceText": "1F, 2F"}})
    assert jobs.run_once(db, storage)
    assert db.suggested == {"floorCount": {"value": 2, "evidenceText": "1F, 2F"}}
    assert db.documents["optionalDocFailed"] is broken
    assert db.documents.get("pipingMode") is None
    assert len(provider.requests) == (1 if broken else 2)


@pytest.mark.parametrize("same_scope", [False, True])
def test_scope_filter_runs_before_multiple_boq_hold(same_scope):
    from types import SimpleNamespace
    from uuid import uuid4

    first, second = uuid4(), uuid4()
    rows = [{"id": first, "role": "BOQ", "scope_json": {"building": "Ａ", "floors": ["1층", "지하1층"]}},
            {"id": second, "role": "BOQ", "scope_json": {"building": "A" if same_scope else "B", "floors": ["B1", "1F"]}}]
    db = SimpleNamespace(selected_documents=lambda project, ids: rows)
    job = {"ai_enabled": True, "project_id": "p1", "input_json": {"documentIds": [str(first), str(second)],
           "scope": {"building": "a", "floors": ["B1", "1F"]}}}
    selected, result = jobs.analysis_docs.select_documents(db, job, first=False)
    assert [row["id"] for row in selected] == ([] if same_scope else [first])
    [item] = result["items"]
    assert item["targetKey"] == ("doc-hold:boq-multiple" if same_scope else f"doc-hold:scope:{second}")
    assert not result["optionalDocFailed"]


def test_analysis_job_saves_floor_count_suggestion(tmp_path):
    doc = ezdxf.new()
    for text in ("1층 평면도", "2층 평면도", "RF"):
        doc.modelspace().add_text(text)
    doc.saveas(tmp_path / "floors.dxf")
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf"})
    jobs.run_once(db, FakeStorage(tmp_path / "floors.dxf"))
    assert db.calls[-1][0] == "finish_analysis"
    assert db.suggested == {"floorCount": {"value": 2, "evidenceText": "1층, 2층, RF"},
                            "floorHeights": [{"level": 1, "floor": "1층"}, {"level": 2, "floor": "2층"},
                                             {"level": 3, "floor": "옥상"}]}


def test_floor_count_error_does_not_fail_analysis(dxf, monkeypatch, caplog):
    def broken(doc):
        raise TypeError("층 수 버그")
    monkeypatch.setattr(jobs, "floor_count_candidate", broken)
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf"})
    jobs.run_once(db, FakeStorage(dxf))
    assert [c[0] for c in db.calls] == ["record_source", "finish_analysis"]
    assert db.suggested is None
    assert "층 수 후보 실패" in caplog.text and "TypeError" in caplog.text


def test_dwg_conversion_failure_then_dxf_of_same_revision_succeeds(dxf, tmp_path, monkeypatch):
    """T02 워커 부분: DWG 변환 실패는 바로 FAILED(DXF 안내 코드). 같은 개정본 DXF로 낸 새 분석은 끝까지 간다"""
    import subprocess
    dwg = tmp_path / "input.dwg"
    dwg.write_bytes(b"AC1032")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a[0], 1, "", "변환 실패"))
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dwg"})
    jobs.run_once(db, FakeStorage(dwg))
    assert db.calls[-1] == ("fail_analysis", "a1", 1, "DWG_CONVERSION_FAILED")
    db = FakeDb(analysis={"id": "a2", "object_key": "projects/p/uploads/u.dxf"})
    jobs.run_once(db, FakeStorage(dxf))
    assert db.calls[-1][:2] == ("finish_analysis", "a2")


def test_analysis_job_failure_releases_lease():
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf"})
    jobs.run_once(db, FakeStorage(None))
    assert db.calls == [("release_analysis", "a1", 1, "WORKER_ERROR")]


def test_export_job_failure_marks_failed(monkeypatch):
    monkeypatch.setattr(jobs, "read_shd", lambda data: (_ for _ in ()).throw(ValueError("잘림")))
    db = FakeDb(export={"id": "e1", "snapshot_json": skeleton.SNAPSHOT})
    jobs.run_once(db, FakeStorage())
    assert db.calls == [("fail_export", "e1", 1, "SHD_READBACK_MISMATCH")]


def test_export_job_transient_error_releases_lease():
    class BrokenUpload(FakeStorage):
        def upload(self, key, data):
            raise OSError("S3 연결 끊김")
    db = FakeDb(export={"id": "e1", "snapshot_json": skeleton.SNAPSHOT})
    jobs.run_once(db, BrokenUpload())
    assert db.calls == [("release_export", "e1", 1, "WORKER_ERROR")]


def test_export_job_uploads_shd_and_checksum():
    db, storage = FakeDb(export={"id": "e1", "snapshot_json": skeleton.SNAPSHOT}), FakeStorage()
    assert jobs.run_once(db, storage) is True
    data = storage.uploaded["exports/e1/attempt-1.shd"]
    assert db.calls == [("finish_export", "e1", 1, "exports/e1/attempt-1.shd", hashlib.sha256(data).hexdigest(), "shd-s8 4")]


def test_idle_when_no_job():
    assert jobs.run_once(FakeDb(), FakeStorage()) is False


def test_one_pass_serves_both_queues(dxf):
    # 분석이 계속 들어와도 같은 순회에서 출력도 한 건 처리한다
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf"},
                export={"id": "e1", "snapshot_json": skeleton.SNAPSHOT})
    jobs.run_once(db, FakeStorage(dxf))
    assert [c[0] for c in db.calls] == ["record_source", "finish_analysis", "finish_export"]


def test_layer_names_merge_case_insensitively_and_drop_nul(tmp_path):
    doc = ezdxf.new()
    doc.layers.add("Pipe")
    msp = doc.modelspace()
    msp.add_line((0, 0), (1, 0), dxfattribs={"layer": "PIPE"})
    msp.add_text("RNW\x000721", dxfattribs={"layer": "pipe"})
    path = tmp_path / "case.dxf"
    doc.saveas(path)
    layers = [l for l in layer_summary(read_dxf(path)) if l["name"].casefold() == "pipe"]
    assert layers == [{"name": "Pipe", "entityCounts": {"LINE": 1, "TEXT": 1}, "textSamples": ["RNW0721"]}]


def test_unreadable_dxf_falls_back_to_recover(dxf, monkeypatch):
    def not_dxf(path):
        raise OSError("DXF 구조를 알아보지 못함")
    monkeypatch.setattr(ezdxf, "readfile", not_dxf)
    assert "DVM_PIPE" in by_name(layer_summary(read_dxf(dxf)))


def test_dwg_conversion_timeout_uses_conversion_code(tmp_path, monkeypatch):
    import subprocess
    src = tmp_path / "input.dwg"
    src.write_bytes(b"AC1032")

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 300)
    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(jobs.JobError, match="DWG_CONVERSION_FAILED"):
        to_dxf(src, tmp_path)


def capture_dwg2dxf_format(monkeypatch, src, tmp_path):
    """변환기를 실패하는 가짜로 바꿔 `--as` 뒤의 값을 돌려준다"""
    import subprocess
    argv = []

    def fake_run(cmd, **kwargs):
        argv.extend(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "변환 실패")
    monkeypatch.setattr(subprocess, "run", fake_run)
    with pytest.raises(jobs.JobError, match="DWG_CONVERSION_FAILED"):
        to_dxf(src, tmp_path)
    return argv[argv.index("--as") + 1]


@pytest.mark.parametrize("header, expected", [
    (b"AC1012", "r2000"), (b"AC1014", "r2000"), (b"AC1015", "r2000"),
    (b"AC1009", "r2018"), (b"AC1018", "r2018"), (b"AC1021", "r2018"), (b"AC1024", "r2018"),
    (b"AC1027", "r2018"), (b"AC1032", "r2018"),
    (b"", "r2018"), (b"AC1", "r2018"), (b"\x00\x01garbage", "r2018"),
])
def test_dwg_output_format_follows_source_header(tmp_path, monkeypatch, header, expected):
    """LibreDWG가 모형 공간 개체를 빠뜨리는 R13, R14, 2000 원본만 r2000으로 쓰고 나머지는 r2018이다"""
    src = tmp_path / "input.dwg"
    src.write_bytes(header + b"\x00" * 20 if len(header) == 6 else header)
    assert capture_dwg2dxf_format(monkeypatch, src, tmp_path) == expected


def test_dwg_header_read_failure_still_calls_converter_with_r2018(tmp_path, monkeypatch):
    """머리글을 못 읽어도(디렉터리라 열기 실패) 변환기는 r2018로 부르고, 실패는 변환 실패 코드로 끝난다"""
    src = tmp_path / "input.dwg"
    src.mkdir()
    assert capture_dwg2dxf_format(monkeypatch, src, tmp_path) == "r2018"


@pytest.mark.skipif(not (shutil.which("dxf2dwg") and shutil.which("dwg2dxf")), reason="LibreDWG 변환기가 없음")
def test_r2000_dwg_keeps_modelspace_entities_through_conversion(tmp_path):
    """실제 변환기: 2000 형식 DWG를 r2018로 쓰면 개체가 0개가 되던 증상이 r2000 출력으로 사라진다"""
    import subprocess
    doc = ezdxf.new("R2000")
    doc.layers.add("PIPE")
    msp = doc.modelspace()
    for i in range(5):
        msp.add_line((i, 0), (i, 1), dxfattribs={"layer": "PIPE"})
    msp.add_text("EHP", dxfattribs={"layer": "PIPE"})
    src_dxf, dwg, work = tmp_path / "src.dxf", tmp_path / "src.dwg", tmp_path / "work"
    work.mkdir()
    doc.saveas(src_dxf)
    subprocess.run(["dxf2dwg", "--as", "r2000", "-y", "-o", str(dwg), str(src_dxf)], check=True, capture_output=True)
    assert dwg.read_bytes()[:6] == b"AC1015"
    layers = by_name(layer_summary(read_dxf(to_dxf(dwg, work))))
    assert layers["PIPE"]["entityCounts"] == {"LINE": 5, "TEXT": 1}


@pytest.fixture
def empty_dxf(tmp_path):
    doc = ezdxf.new("R2000")
    doc.layers.add("PIPE")                        # 레이어만 있고 개체는 없다
    path = tmp_path / "empty.dxf"
    doc.saveas(path)
    return path


@pytest.mark.parametrize("input_json", [{}, {"layerRoles": {"PIPE": "REFRIGERANT_PIPE"}}], ids=["first", "roles_confirmed"])
def test_drawing_without_entities_fails_before_suggestion_and_graph(empty_dxf, monkeypatch, fake_model, input_json):
    """개체 수 합이 0이면 AI를 켠 첫 분석과 역할 확정 분석 모두 DXF_READ_FAILED로 끝나고 하류 단계와 모델 호출로 가지 않는다"""
    def unreachable(*args, **kwargs):
        raise AssertionError("개체가 없는 도면은 여기까지 오면 안 됨")
    monkeypatch.setattr(jobs, "suggest_inputs", unreachable)
    monkeypatch.setattr(jobs.cad_graph, "build", unreachable)
    db = FakeDb(analysis={**AI_JOB, "input_json": input_json})
    jobs.run_once(db, FakeStorage(empty_dxf))
    assert db.calls[-1] == ("fail_analysis", "a1", 1, "DXF_READ_FAILED")
    assert fake_model.requests == []


# ---------- L1 레이어 역할 후보 (PR 11A, M2A) ----------

AI_JOB = {"id": "a1", "object_key": "projects/p/uploads/u.dxf", "document_id": uuid.uuid4(), "ai_enabled": True}


def unit_label(role="UNIT_LABEL", evidence=("RNW0721C2S",), sure=True, reason="시험 이유"):
    return {"task": "LAYER_ROLE", "layers": [{"name": "DVM_PIPE", "role": role, "evidence": list(evidence), "sure": sure, "reason": reason}]}


@pytest.fixture
def fake_model(monkeypatch):
    """키가 있는 것처럼 두고 실제 어댑터 대신 가짜 응답을 낸다. 받은 요청은 provider.requests에 남는다"""
    monkeypatch.setenv("OPENAI_API_KEY", "시험값")
    provider = FakeProvider([], name="gpt-6-luna")      # 예산이 단가를 모델 이름으로 찾는다
    monkeypatch.setattr(Routing, "provider", lambda self, role, name=None: provider)
    return provider


def test_ai_disabled_makes_no_model_call(dxf, monkeypatch):
    monkeypatch.setattr(jobs.registry, "discover", lambda: pytest.fail("AI를 끈 분석은 역할 모듈을 찾지 않는다"))
    monkeypatch.setattr(Routing, "provider", lambda *a: pytest.fail("어댑터를 만들면 안 된다"))
    db = FakeDb(analysis={**AI_JOB, "ai_enabled": False})
    jobs.run_once(db, FakeStorage(dxf))
    assert (db.ai_config, db.candidates) == ({"aiEnabled": False}, None)
    assert [c[0] for c in db.calls] == ["record_source", "finish_analysis"]


def test_roles_reanalysis_makes_no_model_call(dxf, fake_model, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    db = FakeDb(analysis={**AI_JOB, "input_json": {"layerRoles": {"DVM_PIPE": "REFRIGERANT_PIPE"}}})
    jobs.run_once(db, FakeStorage(dxf))
    assert (set(db.ai_config), db.candidates, fake_model.requests) == ({"aiEnabled", "L4", "L1_NOTE"}, None, [])
    assert [c[0] for c in db.calls] == ["record_source", "extend_lease", "finish_analysis"]
    _, _, _, graph, roles = db.calls[-1]
    assert roles == {"DVM_PIPE": "REFRIGERANT_PIPE"}
    assert graph["systems"] == [] and graph["stats"]["pipes"] == 2      # 실외기가 없어 계통은 없고 고정 계통도 쓰지 않는다


def test_ai_enabled_without_key_skips_l1(dxf, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(Routing, "provider", lambda *a: pytest.fail("키가 없으면 어댑터를 만들지 않는다"))
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert (db.ai_config, db.candidates) == ({"aiEnabled": True}, None)   # 돌린 분석과 재사용 키가 다르다


def saved(role="UNIT_LABEL", evidence=("RNW0721C2S",), status="SURE", reason="시험 이유", hold=None):
    return {"DVM_PIPE": {"role": role, "evidenceSamples": list(evidence), "status": status, "reason": reason,
                         "holdCode": hold, "model": "gpt-6-luna", "promptVersion": "l1-v6"}}


def test_ai_enabled_saves_candidates_with_status(dxf, fake_model):
    fake_model.responses = [unit_label()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert db.ai_config == {"aiEnabled": True, "L1": {"model": "gpt-6-luna", "promptVersion": "l1-v6", "effort": "medium"}}
    assert db.candidates == saved()
    assert [c[0] for c in db.calls] == ["record_source", "extend_lease", "finish_analysis"]
    assert "빈 레이어" not in fake_model.requests[0]["parts"][0].text      # 개체가 없는 레이어는 보내지 않는다


@pytest.mark.parametrize("fail", [False, True])
def test_equipment_evidence_is_saved_only_on_first_analysis(dxf, fake_model, fail):
    doc = read_dxf(dxf)
    for name in ("실내기_원본", "EHP-20HP"):
        doc.blocks.new(name).add_circle((0, 0), 1)
        doc.modelspace().add_blockref(name, (0, 0), dxfattribs={"layer": "DVM_PIPE"})
    for i in range(10):
        doc.modelspace().add_text(str(i), dxfattribs={"layer": "DVM_PIPE"})
    doc.modelspace().add_text("3.0HP", dxfattribs={"layer": "DVM_PIPE"})
    doc.saveas(dxf)
    fake_model.responses = [RuntimeError("호출 실패") if fail else unit_label(evidence=("3.0HP",))]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    sent = fake_model.requests[0]["parts"][0].text
    assert "equipmentHints" in sent and "3.0HP" in sent and "실내기_원본" not in sent
    stored = by_name(db.calls[-1][2])["DVM_PIPE"]
    if fail:
        assert not db.candidates
        assert stored == by_name(layer_summary(doc))["DVM_PIPE"]
        return
    assert stored["textSamples"][-1] == "3.0HP"
    assert set(stored) == {"name", "entityCounts", "textSamples"}
    for key in ("_original", "equipmentHints", "cadEvidence", "실내기_원본", "EHP-20HP"):
        assert key not in str((db.calls, db.candidates))
    assert db.candidates["DVM_PIPE"]["promptVersion"] == "l1-v6"
    assert db.candidates["DVM_PIPE"]["status"] == "SURE"
    db = FakeDb(analysis={**AI_JOB, "input_json": {"layerRoles": {}}})
    jobs.run_once(db, FakeStorage(dxf))
    assert "3.0HP" not in by_name(db.calls[-1][2])["DVM_PIPE"]["textSamples"]
    assert len(fake_model.requests) == 1


@pytest.mark.parametrize("response, expected", [
    # 모름: 역할은 미리 채울 수 있고 화면이 확인 필요로 보인다. 이유는 공백을 정리하고 80자에서 자른다
    (unit_label(role="UNKNOWN", sure=False, reason=" 이름이\t숫자 " + "가" * 100),
     saved(role="UNKNOWN", status="UNSURE", reason=("이름이 숫자 " + "가" * 100)[:80])),
    # 12종 밖 역할은 보류이고 원래 값은 남기지 않는다
    (unit_label(role="GAS_PIPE"), saved(role="UNKNOWN", status="HELD", hold="AI_OUT_OF_DOMAIN")),
    # 근거가 글자 예시에 없으면 보류. 모델이 낸 역할은 남기되 화면이 미리 채우지 않는다(계약 설명)
    (unit_label(evidence=("없는 글자",)), saved(evidence=("없는 글자",), status="HELD", hold="AI_NO_EVIDENCE")),
])
def test_unsure_and_held_candidates_are_saved_with_reason(dxf, fake_model, response, expected):
    fake_model.responses = [response]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert db.candidates == expected and db.calls[-1][0] == "finish_analysis"


def test_unstorable_characters_in_ai_answer_are_dropped(dxf, fake_model):
    """NUL과 짝 없는 대리 문자는 jsonb가 받지 않아 분석 전체가 실패한다"""
    answer = unit_label()
    answer["layers"][0].update(reason="시험\x00 이유\ud800", evidence=["RNW0721C2S\x00"])
    fake_model.responses = [answer]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    c = db.candidates["DVM_PIPE"]
    assert (c["reason"], c["evidenceSamples"]) == ("시험 이유", ["RNW0721C2S"])


def reach_dxf(tmp_path, second_pipe_reaches=False, lower_entity_layer=False):
    """실외기 OD에서 실내기 ID까지 PIPE_A가 이어지고 PIPE_B는 떨어진 선이다(second_pipe_reaches면 실내기 둘에 모두 닿는다)"""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    doc.appids.new("DVM")
    doc.blocks.new("UNITB").add_circle((0, 0), 50)
    msp = doc.modelspace()
    for kind, layer, at in (("OUTDOOR", "OD", (0, 0)), ("INDOOR", "ID", (1000, 0)), ("INDOOR", "ID", (0, 1000))):
        ref = msp.add_blockref("UNITB", at, dxfattribs={"layer": layer})
        ref.set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, kind)])
    msp.add_lwpolyline([(0, 0), (1000, 0)], dxfattribs={"layer": "PIPE_A"})
    far = [(0, 0), (0, 1000)] if second_pipe_reaches else [(5000, 5000), (6000, 5000)]
    doc.layers.add("PIPE_B")
    msp.add_lwpolyline(far, dxfattribs={"layer": "pipe_b" if lower_entity_layer else "PIPE_B"})
    for layer in ("OD", "ID", "PIPE_A", "PIPE_B"):
        msp.add_text(f"{layer}-글자", dxfattribs={"layer": layer})
    path = tmp_path / "reach.dxf"
    doc.saveas(path)
    return path


def reach_answer(**roles):
    return {"task": "LAYER_ROLE", "layers": [{"name": n, "role": r, "evidence": [f"{n}-글자"], "sure": True, "reason": "시험"}
                                             for n, r in ({"OD": "UNIT_LABEL", "ID": "UNIT_LABEL", "PIPE_A": "REFRIGERANT_PIPE",
                                                          "PIPE_B": "REFRIGERANT_PIPE"} | roles).items()]}


UNREACHED = "AI 후보는 냉매 배관이지만 이 레이어의 선은 실내기와 하나도 이어지지 않습니다"


@pytest.mark.parametrize("name", [
    "도시가스", "의료용 가스", "연료가스관", "LNG_RG", "LPG_RL", "REFRIGERANT-MEDICAL_GAS",
    "gas", "GAS-PIPE", "가스관", "ＧＡＳ", "CITY_GASLINE_RG", "의료용 GASPIPE_RG",
])
def test_gas_pipe_is_held_even_when_it_reaches_equipment(name):
    row = {"name": name, "entityCounts": {"LINE": 1}, "textSamples": []}
    candidate = {"role": "REFRIGERANT_PIPE", "status": "SURE", "holdCode": None}
    jobs.hold_gas_pipe(row, candidate)
    assert (candidate["role"], candidate["status"]) == ("UNKNOWN", "HELD")
    assert "가스" in candidate["reason"]


@pytest.mark.parametrize("name", [
    "RG", "RG-GAS", "냉매 가스관", "가스관_R410A", "REFRIGERANT GAS", "GASKET", "VEGAS", "의료용 GASKET",
])
def test_refrigerant_gas_and_unrelated_names_keep_their_role(name):
    row = {"name": name, "entityCounts": {"LINE": 1}, "textSamples": []}
    candidate = {"role": "REFRIGERANT_PIPE", "status": "SURE"}
    jobs.hold_gas_pipe(row, candidate)
    assert candidate == {"role": "REFRIGERANT_PIPE", "status": "SURE"}


def test_gas_line_with_no_identified_role_needs_confirmation():
    row = {"name": "GAS", "entityCounts": {"LINE": 1}, "textSamples": []}
    candidate = {"role": "UNKNOWN", "status": "SURE"}
    jobs.hold_gas_pipe(row, candidate)
    assert candidate["role"] == "UNKNOWN" and candidate["status"] == "HELD"


def test_gas_disagreement_keeps_the_other_choice():
    row = {"name": "PIPE", "entityCounts": {"LINE": 1}, "textSamples": ["도시가스 배관"]}
    candidate = {"role": "DRAIN_PIPE", "status": "HELD", "holdCode": "AI_DISAGREE",
                 "disagreedRoles": ["REFRIGERANT_PIPE", "DRAIN_PIPE"]}
    jobs.hold_gas_pipe(row, candidate)
    assert candidate["disagreedRoles"] == ["DRAIN_PIPE"]
    assert candidate["role"] == "DRAIN_PIPE" and candidate["status"] == "HELD"


@pytest.mark.parametrize("equipment", [False, True])
def test_gas_text_blocks_a_reached_pipe_candidate(tmp_path, fake_model, equipment):
    path = reach_dxf(tmp_path, second_pipe_reaches=True)
    doc = ezdxf.readfile(path)
    if equipment:
        for name in ("실내기_원본", "EHP-20HP"):
            doc.blocks.new(name).add_circle((0, 0), 1)
            doc.modelspace().add_blockref(name, (0, 0), dxfattribs={"layer": "PIPE_B"})
        for i in range(8):
            doc.modelspace().add_text(str(i), dxfattribs={"layer": "PIPE_B"})
    doc.modelspace().add_text("도시가스", dxfattribs={"layer": "PIPE_B"})
    if equipment:
        doc.modelspace().add_text("3.0HP", dxfattribs={"layer": "PIPE_B"})
        layer = by_name(layer_summary(doc, equipment=True))["PIPE_B"]
        assert "도시가스" in layer["_original"]["textSamples"] and "도시가스" not in layer["textSamples"]
    doc.saveas(path)
    fake_model.responses = [reach_answer()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(path))
    assert db.candidates["PIPE_A"]["status"] == "SURE"
    held = db.candidates["PIPE_B"]
    assert (held["role"], held["status"]) == ("UNKNOWN", "HELD")


def test_refrigerant_layer_not_reaching_indoor_unit_is_held(tmp_path, fake_model):
    fake_model.responses = [reach_answer()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path)))
    a, b = db.candidates["PIPE_A"], db.candidates["PIPE_B"]
    assert (a["role"], a["status"], a["reason"]) == ("REFRIGERANT_PIPE", "SURE", "시험")
    assert (b["role"], b["status"], b["holdCode"], b["reason"], b["evidenceSamples"]) == (
        "REFRIGERANT_PIPE", "HELD", "CAD_NO_INDOOR_LINK", UNREACHED, ["PIPE_B-글자"])
    assert a["holdCode"] is None
    assert db.candidates["OD"]["role"] == "UNIT_LABEL"


def test_refrigerant_layers_reaching_indoor_units_stay(tmp_path, fake_model):
    fake_model.responses = [reach_answer()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path, second_pipe_reaches=True)))
    assert {n: db.candidates[n]["role"] for n in ("PIPE_A", "PIPE_B")} == {"PIPE_A": "REFRIGERANT_PIPE", "PIPE_B": "REFRIGERANT_PIPE"}


def test_layer_name_case_difference_between_table_and_lines_does_not_hold_a_reached_layer(tmp_path, fake_model):
    fake_model.responses = [reach_answer()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path, second_pipe_reaches=True, lower_entity_layer=True)))
    assert db.candidates["PIPE_B"]["status"] == "SURE"


def test_held_indoor_layer_candidate_does_not_decide_which_pipe_layers_are_reached(tmp_path, fake_model):
    answer = reach_answer()
    answer["layers"][1]["evidence"] = ["없는 글자"]               # 실내기 레이어 후보가 보류
    fake_model.responses = [answer]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path)))
    assert db.candidates["ID"]["status"] == "HELD"
    assert (db.candidates["PIPE_A"]["status"], db.candidates["PIPE_B"]["status"]) == ("SURE", "SURE")


def test_layer_reached_only_without_the_held_candidate_is_not_held(monkeypatch):
    # 보류 후보를 넣었을 때만 닿지 않게 된 배관은 보류 대상이 아니다
    def build(doc, roles, inp, **kwargs):
        assert inp["layerRoles"] == roles
        return {"indoorPipeLayers": [] if roles.get("ID") == "UNIT_LABEL" else ["pipe_a"]}
    monkeypatch.setattr(jobs.cad_graph, "build", build)
    candidates = {"PIPE_A": {"role": "REFRIGERANT_PIPE", "status": "SURE"}, "PIPE_B": {"role": "REFRIGERANT_PIPE", "status": "SURE"},
                  "ID": {"role": "UNIT_LABEL", "status": "HELD"}}
    jobs.drop_unreached_pipe_layers("t", None, candidates, {})
    assert (candidates["PIPE_A"]["status"], candidates["PIPE_B"]["status"]) == ("SURE", "HELD")


def test_no_change_when_no_refrigerant_layer_reaches_indoor_unit(tmp_path, fake_model):
    fake_model.responses = [reach_answer(PIPE_A="UNKNOWN")]      # 닿는 냉매 배관 레이어가 없으면 도면을 읽은 결과를 믿지 않는다
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path)))
    assert (db.candidates["PIPE_B"]["role"], db.candidates["PIPE_B"]["reason"]) == ("REFRIGERANT_PIPE", "시험")


def test_pipe_preview_does_not_compare_different_plan_ranges(monkeypatch):
    def build(doc, roles, inp, **kwargs):
        return {"indoorPipeLayers": ["pipe_a"], "planFrames": () if roles.get("ID") == "UNIT_LABEL" else ((0, 0, 1, 1),)}
    monkeypatch.setattr(jobs.cad_graph, "build", build)
    candidates = {"PIPE_A": {"role": "REFRIGERANT_PIPE", "status": "SURE"},
                  "PIPE_B": {"role": "REFRIGERANT_PIPE", "status": "SURE"},
                  "ID": {"role": "UNIT_LABEL", "status": "HELD"}}
    jobs.drop_unreached_pipe_layers("t", None, candidates, {})
    assert candidates["PIPE_B"]["status"] == "SURE"


def test_held_refrigerant_candidate_is_left_for_the_user(tmp_path, fake_model):
    answer = reach_answer()
    answer["layers"][3]["evidence"] = ["없는 글자"]               # 근거가 샘플에 없어 보류
    fake_model.responses = [answer]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path)))
    b = db.candidates["PIPE_B"]
    assert (b["role"], b["status"], b["holdCode"]) == ("REFRIGERANT_PIPE", "HELD", "AI_NO_EVIDENCE")


def test_preview_failure_keeps_candidates_and_analysis_continues(tmp_path, fake_model, monkeypatch):
    monkeypatch.setattr(jobs.cad_graph, "build", lambda *a, **k: 1 / 0)
    fake_model.responses = [reach_answer()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(reach_dxf(tmp_path)))
    assert db.calls[-1][0] == "finish_analysis" and db.candidates["PIPE_B"]["role"] == "REFRIGERANT_PIPE"


def far_dxf(tmp_path, b_indoors=1, outdoor=True, b_joins=False):
    """PIPE_A는 실외기 OD에서 실내기 둘로 이어지고, PIPE_B는 실외기 없이 따로 실내기 b_indoors대를 잇는다.
    b_joins면 PIPE_B 선 하나가 A의 실외기 성분에도 걸친다. outdoor가 False면 실외기 기호가 없다"""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    doc.appids.new("DVM")
    doc.blocks.new("UNITB").add_circle((0, 0), 50)
    msp = doc.modelspace()
    units = [("OUTDOOR" if outdoor else "INDOOR", "OD", (0, 0)), ("INDOOR", "ID", (1000, 0)), ("INDOOR", "ID", (0, 1000))]
    units += [("INDOOR", "ID", (5000 + 1000 * i, 5000)) for i in range(b_indoors)]
    for kind, layer, at in units:
        msp.add_blockref("UNITB", at, dxfattribs={"layer": layer}).set_xdata("DVM", [(1000, "OBJECT_TYPE"), (1000, kind)])
    for end in ((1000, 0), (0, 1000)):
        msp.add_lwpolyline([(0, 0), end], dxfattribs={"layer": "PIPE_A"})
    for i in range(b_indoors - 1):
        msp.add_lwpolyline([(5000 + 1000 * i, 5000), (6000 + 1000 * i, 5000)], dxfattribs={"layer": "PIPE_B"})
    if b_joins:
        msp.add_lwpolyline([(1000, 0), (2000, 0)], dxfattribs={"layer": "PIPE_B"})
    for layer in ("OD", "ID", "PIPE_A", "PIPE_B"):
        msp.add_text(f"{layer}-글자", dxfattribs={"layer": layer})
    path = tmp_path / "far.dxf"
    doc.saveas(path)
    return path


def plan_dxf(tmp_path, units, pipes, owner=None):
    """실외기 OD에서 실내기 둘로 PIPE_A가 이어진 도면에 units(종류, 위치)와 pipes(레이어, 두 끝)를 더한다.
    owner는 (위치, 계통 번호) 목록으로, 그 위치의 장비에 같은 계통 번호를 준다"""
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    doc.appids.new("DVM")
    doc.blocks.new("UNITB").add_circle((0, 0), 50)
    msp = doc.modelspace()
    owners = dict(owner or ())
    for kind, at in (("OUTDOOR", (0, 0)), ("INDOOR", (1000, 0)), ("INDOOR", (0, 1000))) + tuple(units):
        tags = [(1000, "OBJECT_TYPE"), (1000, kind)] + ([(1000, "SYSTEM_ID"), (1000, owners[at])] if at in owners else [])
        msp.add_blockref("UNITB", at, dxfattribs={"layer": "OD" if kind == "OUTDOOR" else "ID"}).set_xdata("DVM", tags)
    for layer, a, b in (("PIPE_A", (0, 0), (1000, 0)), ("PIPE_A", (0, 0), (0, 1000))) + tuple(pipes):
        msp.add_lwpolyline([a, b], dxfattribs={"layer": layer})
    for layer in ("OD", "ID", "PIPE_A", "PIPE_B", "PIPE_C"):
        msp.add_text(f"{layer}-글자", dxfattribs={"layer": layer})
    path = tmp_path / "plan.dxf"
    doc.saveas(path)
    return path


def run_plan(tmp_path, fake_model, answer=None, **plan):
    fake_model.responses = [answer or reach_answer(PIPE_C="REFRIGERANT_PIPE")]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(plan_dxf(tmp_path, **plan)))
    return {n: (c["status"], c["holdCode"]) for n, c in db.candidates.items() if n.startswith("PIPE")}


B2 = (("INDOOR", (5000, 5000)), ("INDOOR", (6000, 5000))), (("PIPE_B", (5000, 5000), (6000, 5000)),)


def test_layer_reaching_outdoor_unit_only_through_a_held_candidate_is_not_held(tmp_path, fake_model):
    # PIPE_C는 근거가 없어 보류인데 PIPE_B는 이 레이어를 거쳐야만 실외기에 닿는다
    answer = reach_answer(PIPE_C="REFRIGERANT_PIPE")
    answer["layers"][4]["evidence"] = ["없는 글자"]
    units, pipes = B2
    got = run_plan(tmp_path, fake_model, answer, units=units, pipes=pipes + (("PIPE_C", (1000, 0), (5000, 5000)),))
    assert got["PIPE_C"] == ("HELD", "AI_NO_EVIDENCE") and got["PIPE_B"] == ("SURE", None)


def test_detached_pipe_with_the_same_system_id_as_the_outdoor_unit_is_not_held(tmp_path, fake_model):
    # 실외기 계통이 보류 사유(이진 분기 아님)를 갖고, 같은 계통 번호의 떨어진 배관 B는 그 계통에 합쳐진다
    units, pipes = B2
    got = run_plan(tmp_path, fake_model, units=units, pipes=pipes,
                   owner=(((0, 0), "7"), ((5000, 5000), "7")))
    assert got["PIPE_B"] == ("SURE", None)


def test_layers_sharing_an_indoor_unit_are_not_held_when_together_they_exceed_the_outdoor_component(tmp_path, fake_model):
    # B와 C는 실내기 하나를 공유하고 각각 실내기 하나짜리 선이 따로 있다. 레이어마다 2대로 세면 A의 2대를 넘지 않지만 실제로는 3대다
    units = (("INDOOR", (5000, 5000)), ("INDOOR", (8000, 5000)), ("INDOOR", (8000, 8000)))
    pipes = (("PIPE_B", (5000, 5000), (5500, 5000)), ("PIPE_C", (5000, 5000), (5000, 5500)),
             ("PIPE_B", (8000, 5000), (9000, 5000)), ("PIPE_C", (8000, 8000), (9000, 8000)))
    got = run_plan(tmp_path, fake_model, units=units, pipes=pipes)
    assert (got["PIPE_B"], got["PIPE_C"]) == (("SURE", None), ("SURE", None))


def test_layers_sharing_an_indoor_unit_are_held_together_when_the_total_fits(tmp_path, fake_model):
    units = (("INDOOR", (5000, 5000)),)
    pipes = (("PIPE_B", (5000, 5000), (5500, 5000)), ("PIPE_C", (5000, 5000), (5000, 5500)))
    got = run_plan(tmp_path, fake_model, units=units, pipes=pipes)
    assert (got["PIPE_B"], got["PIPE_C"]) == (("HELD", "CAD_NO_OUTDOOR_LINK"), ("HELD", "CAD_NO_OUTDOOR_LINK"))


def run_far(tmp_path, fake_model, answer=None, **options):
    fake_model.responses = [answer or reach_answer()]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(far_dxf(tmp_path, **options)))
    return db.candidates


def test_refrigerant_layer_not_reaching_outdoor_unit_is_held(tmp_path, fake_model):
    a, b = (run_far(tmp_path, fake_model, b_indoors=2)[n] for n in ("PIPE_A", "PIPE_B"))
    assert (a["status"], a["holdCode"]) == ("SURE", None)
    assert (b["role"], b["status"], b["holdCode"], b["evidenceSamples"]) == ("REFRIGERANT_PIPE", "HELD", "CAD_NO_OUTDOOR_LINK", ["PIPE_B-글자"])
    assert "실외기에 하나도 닿지 않습니다(실내기 2대)" in b["reason"]


def test_nothing_changes_when_no_layer_reaches_an_outdoor_unit(tmp_path, fake_model):
    assert run_far(tmp_path, fake_model, outdoor=False, b_indoors=2)["PIPE_B"]["status"] == "SURE"


def test_held_candidate_keeps_its_hold_code_when_not_reaching_outdoor_unit(tmp_path, fake_model):
    answer = reach_answer()
    answer["layers"][3]["evidence"] = ["없는 글자"]
    b = run_far(tmp_path, fake_model, answer, b_indoors=2)["PIPE_B"]
    assert (b["status"], b["holdCode"]) == ("HELD", "AI_NO_EVIDENCE")


def test_layer_used_in_the_outdoor_component_is_not_held(tmp_path, fake_model):
    assert run_far(tmp_path, fake_model, b_indoors=2, b_joins=True)["PIPE_B"]["status"] == "SURE"


def test_layer_with_more_indoor_units_than_the_outdoor_component_is_not_held(tmp_path, fake_model):
    assert run_far(tmp_path, fake_model, b_indoors=3)["PIPE_B"]["status"] == "SURE"


def mixed_layers(**counts):
    return [{"name": n, "entityCounts": c, "textSamples": []} for n, c in counts.items()]


def legend(role="LEGEND_TABLE", status="SURE", **extra):
    return {"role": role, "status": status, "reason": "시험", "evidenceSamples": ["글자"], "holdCode": None, **extra}


@pytest.mark.parametrize("entities, held", [
    ({"LINE": 999, "TEXT": 500}, False),                          # 선 999개이고 비율 0.67
    ({"LINE": 1000, "TEXT": 500}, True),                          # 선 1000개
    ({"LINE": 600, "LWPOLYLINE": 400}, True),                     # 선 종류를 합쳐서 센다
    ({"LINE": 400, "TEXT": 100}, True),                           # 비율 0.8, 선 1000개 미만
    ({"LINE": 99, "TEXT": 1}, False),                             # 비율은 넘지만 선이 100개 미만
    ({"LINE": 100, "TEXT": 26}, False),                           # 선 100개이지만 비율 0.79
    ({"LINE": 100, "TEXT": 25}, True),
    ({"TEXT": 5000}, False),                                      # 선이 없으면 개체가 많아도 아니다
    ({}, False),                                                  # 개체 0개는 보지 않는다
])
def test_legend_candidate_with_many_lines_is_held_as_mixed_layer(entities, held):
    candidates = {"L": legend()}
    jobs.hold_mixed_legend_layers("t", mixed_layers(L=entities), candidates)
    c = candidates["L"]
    assert (c["status"], c["holdCode"]) == (("HELD", "CAD_MIXED_LAYER") if held else ("SURE", None))
    assert (c["reason"], c["evidenceSamples"]) == ("시험", ["글자"])


def test_mixed_layer_check_looks_only_at_legend_role_and_ignores_layer_name():
    candidates = {"PIPE": legend(role="REFRIGERANT_PIPE"), "표": legend(), "없음": legend(role="UNKNOWN", status="UNSURE")}
    layers = mixed_layers(PIPE={"LINE": 5000}, **{"표": {"LINE": 5000}, "없음": {"LINE": 5000}})
    jobs.hold_mixed_legend_layers("t", layers, candidates)
    assert [c["holdCode"] for c in candidates.values()] == [None, "CAD_MIXED_LAYER", None]


def test_layer_name_match_ignores_case_and_skips_unknown_names():
    candidates = {"Legend": legend(), "없는 레이어": legend()}
    jobs.hold_mixed_legend_layers("t", mixed_layers(LEGEND={"LINE": 1000}), candidates)
    assert [c["status"] for c in candidates.values()] == ["HELD", "SURE"]


def test_already_held_legend_candidate_is_left_as_is():
    candidates = {"L": legend(status="HELD", holdCode="AI_DISAGREE", disagreedRoles=["LEGEND_TABLE", "UNIT_LABEL"])}
    jobs.hold_mixed_legend_layers("t", mixed_layers(L={"LINE": 1000}), candidates)
    assert (candidates["L"]["status"], candidates["L"]["holdCode"], candidates["L"]["disagreedRoles"]) == (
        "HELD", "AI_DISAGREE", ["LEGEND_TABLE", "UNIT_LABEL"])


def test_unsure_legend_candidate_with_many_lines_is_held_as_mixed_layer():
    candidates = {"L": legend(status="UNSURE")}
    jobs.hold_mixed_legend_layers("t", mixed_layers(L={"LINE": 1000}), candidates)
    assert (candidates["L"]["status"], candidates["L"]["holdCode"]) == ("HELD", "CAD_MIXED_LAYER")


def test_malformed_entity_counts_do_not_stop_the_check_or_change_candidates():
    candidates = {"A": legend(), "B": legend()}
    jobs.hold_mixed_legend_layers("t", mixed_layers(A={"LINE": 1000}, B={"LINE": "1000"}), candidates)
    assert [c["status"] for c in candidates.values()] == ["SURE", "SURE"]


@pytest.fixture
def mixed_dxf(tmp_path):
    """선 1000개와 글자 하나가 한 레이어에 든 도면"""
    doc = ezdxf.new()
    msp = doc.modelspace()
    for i in range(1000):
        msp.add_line((i, 0), (i, 1), dxfattribs={"layer": "DVM_PIPE"})
    msp.add_text("RNW0721C2S", dxfattribs={"layer": "DVM_PIPE"})
    path = tmp_path / "mixed.dxf"
    doc.saveas(path)
    return path


def test_legend_layer_with_many_lines_is_saved_held_as_mixed_layer(mixed_dxf, fake_model):
    fake_model.responses = [unit_label(role="LEGEND_TABLE")]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(mixed_dxf))
    assert db.candidates == saved(role="LEGEND_TABLE", status="HELD", hold="CAD_MIXED_LAYER")


def test_mixed_layer_is_held_before_pipe_pre_build(mixed_dxf, fake_model, monkeypatch):
    seen = {}
    monkeypatch.setattr(jobs, "drop_unreached_pipe_layers", lambda job_id, doc, candidates, inp, layers: seen.update(
        {n: c["status"] for n, c in candidates.items()}))
    fake_model.responses = [unit_label(role="LEGEND_TABLE")]
    jobs.run_once(FakeDb(analysis=AI_JOB), FakeStorage(mixed_dxf))
    assert seen == {"DVM_PIPE": "HELD"}


def test_two_models_disagreeing_on_a_mixed_layer_stay_ai_disagree(mixed_dxf, two_models):
    two_models[0].responses, two_models[1].responses = [unit_label(role="LEGEND_TABLE")], [unit_label(role="UNIT_LABEL")]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(mixed_dxf))
    c = db.candidates["DVM_PIPE"]
    assert (c["status"], c["holdCode"], c["disagreedRoles"]) == ("HELD", "AI_DISAGREE", ["LEGEND_TABLE", "UNIT_LABEL"])


@pytest.fixture
def two_models(monkeypatch):
    """L1에 확인 모델을 켠 설정. (주 모델, 확인 모델) 가짜 어댑터"""
    monkeypatch.setenv("OPENAI_API_KEY", "시험값")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    models = {None: FakeProvider([], name="gpt-6-luna"), "haiku": FakeProvider([], name="claude-haiku-5-5")}
    load = Routing.__init__

    def with_verifier(self, config=None):
        load(self, config)
        self.config["roles"]["L1"]["verifier"] = "haiku"
    monkeypatch.setattr(Routing, "__init__", with_verifier)
    monkeypatch.setattr(Routing, "provider", lambda self, role, name=None, effort_key="effort": models[name])
    return models[None], models["haiku"]


@pytest.mark.parametrize("second, expected", [
    (unit_label(), saved()),
    (unit_label(role="REFRIGERANT_PIPE"),
     {"DVM_PIPE": {**saved(status="HELD", hold="AI_DISAGREE")["DVM_PIPE"], "disagreedRoles": ["UNIT_LABEL", "REFRIGERANT_PIPE"]}}),
    # 12종 밖 값은 도면 글자일 수 있어 남기지 않는다. 검사에 걸린 코드가 불일치보다 먼저다
    (unit_label(role="GAS_PIPE"), saved(status="HELD", hold="AI_OUT_OF_DOMAIN")),
])
def test_two_models_save_agreed_or_held_candidate(dxf, two_models, second, expected):
    two_models[0].responses, two_models[1].responses = [unit_label()], [second]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert db.candidates == expected
    assert db.ai_config["L1"]["verifier"] == {"model": "claude-haiku-5-5", "effort": None}


# ---------- S9 LG 모델 후보와 L4 형식 (D-077, D-078) ----------

def fit(two_models=None, *answers, model=None, type_text="처음 보는 형식"):
    """모델이 없는 실내기의 일람표 한 줄과 두 모델이 고른 형식 이름을 사용한다."""
    item = {"original": {"valueType": "EQUIPMENT", "elementKind": "INDOOR_UNIT", "tag": None, "model": model, "capacityKw": None}}
    graph = {"systems": [{"items": [item, {"original": {"valueType": "SEGMENT_HEIGHT", "heightDiffM": None}}]}],
             "schedule": [ScheduleRow("INDOOR_UNIT", None, model, type_text, 7.2, 1)]}
    if model is None:
        item["evidence"] = {"handle": "1"}
        graph["planEquipment"] = {"1": graph["schedule"][0]}
    plan = None
    if two_models:
        for provider, name in zip(two_models, answers):
            provider.responses = [{"task": "UNIT_TYPE", "units": [{"no": 1, "type": name}]}]
        plan = jobs.ai_plan(True, "L4")
    jobs.fit_models({**AI_JOB, "file_name": "u.dxf"}, graph, plan)
    assert "modelCandidates" not in graph["systems"][0]["items"][1]["original"]
    return item["original"]


def test_models_from_schedule_keep_drawing_model(two_models):
    value = fit(two_models, model="XQ72", type_text="4WAY 카세트")
    assert (value["model"], value["capacityKw"], value["typeText"]) == ("XQ72", 7.2, "4WAY 카세트")
    assert value["modelCandidates"] == [] and two_models[0].requests == []
    assert fit(two_models, type_text="4WAY 카세트")["modelCandidates"][0]["model"] == "RNW072QT2S"


def test_optional_reading_failure_still_saves_systems(dxf, monkeypatch):
    """일람표 판독, 글자 복구, 모델 후보가 실패해도 계통을 저장한다"""
    def broken(*args):
        raise RuntimeError("처음 보는 도면")
    monkeypatch.setattr("worker.cad_text.equipment_schedule", broken)
    monkeypatch.setattr("worker.cad._recover_doc", broken)
    monkeypatch.setattr(jobs, "fit_models", broken)
    db = FakeDb(analysis={**AI_JOB, "ai_enabled": False, "input_json": {"layerRoles": {"DVM_PIPE": "REFRIGERANT_PIPE"}}})
    jobs.run_once(db, FakeStorage(dxf))
    assert db.calls[-1][0] == "finish_analysis" and db.calls[-1][3]["stats"]["pipes"] == 2


def test_unit_missing_from_schedule_has_no_candidates():
    value = {"valueType": "EQUIPMENT", "elementKind": "INDOOR_UNIT", "model": "없는 모델"}
    jobs.fit_models({}, {"systems": [{"items": [{"original": value}]}], "schedule": []}, None)
    assert (value["capacityKw"], value["modelCandidates"]) == (None, [])


def test_unknown_type_without_ai_lists_one_per_type():
    assert {c["reason"] for c in fit()["modelCandidates"]} == {"TYPE_UNKNOWN"}


def test_ai_type_applies_only_to_indoor_units_of_unknown_type(monkeypatch):
    """같은 형식 글자를 쓰는 실외기와 LG 모델이 정해진 실내기의 후보는 그대로 둔다"""
    kinds = {"XQ72": "INDOOR_UNIT", "XO28": "OUTDOOR_UNIT", "RNW072QT2S": "INDOOR_UNIT"}
    items = [{"original": {"valueType": "EQUIPMENT", "elementKind": k, "tag": None, "model": m, "capacityKw": None}} for m, k in kinds.items()]
    rows = [ScheduleRow(k, None, m, "시스템에어컨", 28.0 if k == "OUTDOOR_UNIT" else 7.2, 1) for m, k in kinds.items()]
    from dataclasses import replace
    for i in range(2):
        items[i]["original"]["model"] = None
        items[i]["evidence"] = {"handle": str(i)}
        rows[i] = replace(rows[i], model=None)
    chosen = next(t for t in model_match.indoor_types() if model_match.candidates("INDOOR_UNIT", t, 7.2))
    empty = next(t for t in model_match.indoor_types() if not model_match.candidates("INDOOR_UNIT", t, 7.2))
    for name in (chosen, empty):
        monkeypatch.setattr(jobs, "suggest_types", lambda job, texts, *plan: {t: ([name], True) for t in texts})
        jobs.fit_models({}, {"systems": [{"items": items}], "schedule": rows,
                             "planEquipment": {"0": rows[0], "1": rows[1]}}, (None, None))
        unknown, outdoor, exact = [i["original"]["modelCandidates"] for i in items]
        assert {c["aiType"] for c in unknown} == ({chosen} if name == chosen else set())   # 맞는 용량이 없으면 비운다
        assert outdoor and all("aiType" not in c for c in outdoor)
        assert [c["reason"] for c in exact] == ["EXACT_MODEL"]


def test_two_models_pick_type_and_both_show_when_they_differ(two_models):
    a, b = [t for t in model_match.indoor_types() if model_match.candidates("INDOOR_UNIT", t, 7.2)][:2]
    same = fit(two_models, a, a)["modelCandidates"]
    assert same and {(c["aiType"], c["aiAgreed"]) for c in same} == {(a, True)} and all(c["reason"] != "TYPE_UNKNOWN" for c in same)
    two_models[0].requests.clear()
    assert {(c["aiType"], c["aiAgreed"]) for c in fit(two_models, a, b)["modelCandidates"]} == {(a, False), (b, False)}
    # 한 모델만 형식을 골랐을 때도 엇갈렸다고 표시한다
    assert {(c["aiType"], c["aiAgreed"]) for c in fit(two_models, a, "UNKNOWN")["modelCandidates"]} == {(a, False)}
    assert "처음 보는 형식" in two_models[0].requests[0]["parts"][0].text


def test_unusable_type_answer_keeps_candidates_without_type(two_models):
    for answers in (("UNKNOWN", "UNKNOWN"), ("없는 형식", "없는 형식")):
        assert {c["reason"] for c in fit(two_models, *answers)["modelCandidates"]} == {"TYPE_UNKNOWN"}
    two_models[0].responses = two_models[1].responses = [RuntimeError("연결 오류")]
    assert jobs.suggest_types({**AI_JOB, "file_name": "u.dxf"}, ["가"], *jobs.ai_plan(True, "L4")) == {}


def test_same_layer_twice_is_held_without_picking_one(dxf, fake_model):
    """한 응답에 같은 레이어가 둘이면 순서와 상관없이 역할 UNKNOWN, 이유 없음, HELD다"""
    two = unit_label()     # 첫 항목은 근거가 맞고 둘째 항목은 근거가 글자 예시에 없다(엔진 보류 코드가 항목마다 다르다)
    two["layers"].append({**two["layers"][0], "role": "REFRIGERANT_PIPE", "evidence": ["없는 글자"], "reason": "다른 이유"})
    for response in (two, {**two, "layers": two["layers"][::-1]}):
        fake_model.responses = [response]
        db = FakeDb(analysis=AI_JOB)
        jobs.run_once(db, FakeStorage(dxf))
        assert db.candidates == saved(role="UNKNOWN", evidence=(), status="HELD", reason=None, hold="AI_OUT_OF_DOMAIN")


def test_l1_failure_still_finishes_analysis(dxf, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "시험값")
    monkeypatch.setattr(Routing, "provider", lambda *a: (_ for _ in ()).throw(RuntimeError("SDK 생성 실패")))
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert db.candidates is None and db.calls[-1][0] == "finish_analysis"


def test_no_response_still_finishes_analysis(dxf, fake_model):
    fake_model.responses = [RuntimeError("연결 오류")]
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert db.candidates == {} and db.calls[-1][0] == "finish_analysis"


def test_stale_run_stops_before_l1(dxf, fake_model):
    db = FakeDb(analysis=AI_JOB, lease_ok=False)
    jobs.run_once(db, FakeStorage(dxf))
    assert [c[0] for c in db.calls] == ["record_source", "extend_lease"] and fake_model.requests == []


def test_l1_setup_error_still_finishes_analysis(dxf, monkeypatch):
    """설정 파일을 읽지 못해도 L1만 빠지고 분석은 끝난다(PR 11A 버그 검토 1번)"""
    def missing(self, config=None):
        raise FileNotFoundError("ai_routing.json")
    monkeypatch.setattr(Routing, "__init__", missing)
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert (db.ai_config, db.candidates) == ({"aiEnabled": True}, None) and db.calls[-1][0] == "finish_analysis"


def test_l1_bad_provider_config_still_finishes_analysis(dxf, monkeypatch):
    """설정에 주 모델 공급사 항목이 없어도 L1만 빠진다(최종 승인 검토 1번)"""
    monkeypatch.setenv("OPENAI_API_KEY", "시험값")
    broken = Routing.__init__

    def no_providers(self, config=None):
        broken(self, config)
        self.config = {**self.config, "providers": {}}
    monkeypatch.setattr(Routing, "__init__", no_providers)
    db = FakeDb(analysis=AI_JOB)
    jobs.run_once(db, FakeStorage(dxf))
    assert (db.ai_config, db.candidates) == ({"aiEnabled": True}, None) and db.calls[-1][0] == "finish_analysis"


def test_empty_l1_answer_is_still_logged(dxf, fake_model, caplog):
    """후보 0건 응답도 워커 로그에 호출이 남는다(버그 검토 12번)"""
    fake_model.responses = [{"task": "LAYER_ROLE", "layers": []}]
    caplog.set_level("INFO")
    jobs.run_once(FakeDb(analysis=AI_JOB), FakeStorage(dxf))
    assert "L1 호출 [('gpt-6-luna'" in caplog.text
