"""MS 골격 워커: S2 레이어 요약, 고정 계통 출력, 작업 한 건 처리의 성공과 실패 (개발 계획 v1.0 PR 6B)."""
import hashlib

import ezdxf
import pytest

from worker import jobs
from worker.cad import layer_summary, to_dxf
from worker.export import skeleton
from worker.export.shd_archive import read_shd, write_shd
from worker.export.shd_tree import build_tree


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
    layers = by_name(layer_summary(dxf))
    assert layers["DVM_PIPE"]["entityCounts"] == {"LWPOLYLINE": 2, "TEXT": 2}
    assert layers["DVM_PIPE"]["textSamples"] == ["RNW0721C2S"]
    assert layers["ROOM"]["entityCounts"] == {"MTEXT": 12}
    assert len(layers["ROOM"]["textSamples"]) == 10                  # 계약 1.2: 최대 10개
    assert layers["빈 레이어"] == {"name": "빈 레이어", "entityCounts": {}, "textSamples": []}


def test_dxf_input_is_used_as_is(dxf, tmp_path):
    assert to_dxf(dxf, tmp_path) == dxf


def test_unknown_extension_is_rejected(tmp_path):
    src = tmp_path / "input.pdf"
    src.write_bytes(b"%PDF")
    with pytest.raises(jobs.JobError, match="UNSUPPORTED_DRAWING"):
        to_dxf(src, tmp_path)


def test_render_export_matches_fixed_snapshot():
    data = jobs.render_export(skeleton.SNAPSHOT)
    assert data == write_shd(build_tree(skeleton.SNAPSHOT))
    read_shd(data)


def test_render_export_fails_when_readback_differs(monkeypatch):
    monkeypatch.setattr(jobs, "read_shd", lambda data: (_ for _ in ()).throw(ValueError("잘림")))
    with pytest.raises(jobs.JobError, match="SHD_READBACK_MISMATCH"):
        jobs.render_export(skeleton.SNAPSHOT)


class FakeDb:
    def __init__(self, analysis=None, export=None):
        self.analysis, self.export, self.calls = analysis, export, []

    def expire_analyses(self):
        pass

    def claim_analysis(self):
        job, self.analysis = self.analysis, None
        return job and {"attempt": 1, "document_id": "d1", "input_json": {}, "ai_enabled": False, **job}

    def claim_export(self):
        job, self.export = self.export, None
        return job

    def record_source(self, analysis_id, attempt, document_id, sha256, parser_version, ai_config, reuse_key):
        self.calls.append(("record_source", analysis_id, attempt, sha256))
        return True

    def finish_analysis(self, analysis_id, attempt, layers, system_key, snapshot):
        self.calls.append(("finish_analysis", analysis_id, layers, system_key, snapshot))
        return True

    def finish_export(self, export_id, object_key, sha256, module_version):
        self.calls.append(("finish_export", export_id, object_key, sha256))

    def fail_analysis(self, analysis_id, attempt, code):
        self.calls.append(("fail_analysis", analysis_id, attempt, code))

    def release_analysis(self, analysis_id, attempt, code):
        self.calls.append(("release_analysis", analysis_id, attempt, code))

    def fail_export(self, job_id, code):
        self.calls.append(("fail_export", job_id, code))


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
    (name, analysis_id, layers, system_key, snapshot), = db.calls[1:]
    assert (name, analysis_id, system_key) == ("finish_analysis", "a1", "SKELETON-1")
    assert snapshot == skeleton.SNAPSHOT
    assert "DVM_PIPE" in by_name(layers)


def test_analysis_job_failure_releases_lease():
    db = FakeDb(analysis={"id": "a1", "object_key": "projects/p/uploads/u.dxf"})
    jobs.run_once(db, FakeStorage(None))
    assert db.calls == [("release_analysis", "a1", 1, "WORKER_ERROR")]


def test_export_job_failure_marks_failed(monkeypatch):
    monkeypatch.setattr(jobs, "read_shd", lambda data: (_ for _ in ()).throw(ValueError("잘림")))
    db = FakeDb(export={"id": "e1", "snapshot_json": skeleton.SNAPSHOT})
    jobs.run_once(db, FakeStorage())
    assert db.calls == [("fail_export", "e1", "SHD_READBACK_MISMATCH")]


def test_export_job_uploads_shd_and_checksum():
    db, storage = FakeDb(export={"id": "e1", "snapshot_json": skeleton.SNAPSHOT}), FakeStorage()
    assert jobs.run_once(db, storage) is True
    data = storage.uploaded["exports/e1.shd"]
    assert db.calls == [("finish_export", "e1", "exports/e1.shd", hashlib.sha256(data).hexdigest())]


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
    layers = [l for l in layer_summary(path) if l["name"].casefold() == "pipe"]
    assert layers == [{"name": "Pipe", "entityCounts": {"LINE": 1, "TEXT": 1}, "textSamples": ["RNW0721"]}]


def test_unreadable_dxf_falls_back_to_recover(dxf, monkeypatch):
    def not_dxf(path):
        raise OSError("DXF 구조를 알아보지 못함")
    monkeypatch.setattr(ezdxf, "readfile", not_dxf)
    assert "DVM_PIPE" in by_name(layer_summary(dxf))


def test_dwg_conversion_timeout_uses_conversion_code(tmp_path, monkeypatch):
    import subprocess
    src = tmp_path / "input.dwg"
    src.write_bytes(b"AC1032")

    def slow(*args, **kwargs):
        raise subprocess.TimeoutExpired(args[0], 300)
    monkeypatch.setattr(subprocess, "run", slow)
    with pytest.raises(jobs.JobError, match="DWG_CONVERSION_FAILED"):
        to_dxf(src, tmp_path)
