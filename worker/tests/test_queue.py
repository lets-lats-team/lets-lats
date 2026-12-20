"""분석 큐 선점, lease, 실행 번호 조건 저장, 시도 소진 정리, 재사용 키 (PR 10, DB 설계 2.4와 4장, T16).

SQL은 실제 PostgreSQL로 확인한다. docker로 빈 포트에 컨테이너를 띄우고 API의 Flyway 마이그레이션을 차례로 적용한다.
docker가 없으면 로컬에서는 건너뛰고 CI(환경 변수 CI)에서는 실패한다.
"""
import json
import os
import shutil
import subprocess
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import ezdxf
import psycopg
import pytest
from psycopg.rows import dict_row

from worker import jobs

# routing.json의 DDL 검사 이미지와 같다
IMAGE = "postgres:17.12@sha256:87c8b42f423b45d5247e6aa8fdb2e7762fec164c68a50fe3eb07e7bfcaf4dbcf"
MIGRATIONS = Path(__file__).resolve().parents[2] / "api" / "src" / "main" / "resources" / "db" / "migration"
SEED_USER = "00000000-0000-0000-0000-000000000001"


@pytest.fixture(scope="module")
def conninfo():
    if shutil.which("docker") is None:
        if os.environ.get("CI"):
            pytest.fail("CI에는 docker가 있어야 큐 시험이 돈다")
        pytest.skip("docker 없음")
    name = f"latser-queue-test-{uuid.uuid4().hex[:8]}"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-e", "POSTGRES_PASSWORD=queue-test",
                    "-p", "127.0.0.1::5432", IMAGE], check=True, capture_output=True)
    try:
        port = subprocess.run(["docker", "port", name, "5432"], check=True, capture_output=True, text=True)
        host_port = port.stdout.splitlines()[0].rsplit(":", 1)[1]
        info = f"host=127.0.0.1 port={host_port} user=postgres password=queue-test dbname=postgres"
        deadline = time.monotonic() + 60
        while True:
            try:
                with psycopg.connect(info, autocommit=True) as conn:
                    conn.execute("SELECT 1")
                break
            except psycopg.OperationalError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.5)
        with psycopg.connect(info, autocommit=True) as conn:
            for sql in sorted(MIGRATIONS.glob("V*__*.sql"), key=lambda p: int(p.name[1:].split("__")[0])):
                conn.execute(sql.read_text(encoding="utf-8"))
        yield info
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


@pytest.fixture
def db(conninfo):
    database = jobs.Db(conninfo)
    with database.conn.transaction():
        database.conn.execute("UPDATE analysis SET state = 'FAILED', lease_until = NULL WHERE state IN ('QUEUED', 'RUNNING')")
        database.conn.execute("UPDATE export_run SET state = 'FAILED', lease_until = NULL WHERE state IN ('QUEUED', 'RUNNING')")
    yield database
    database.conn.close()


@pytest.fixture
def raw(conninfo):
    """시험이 직접 행을 넣고 고치는 연결"""
    with psycopg.connect(conninfo, autocommit=True, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture
def dxf(tmp_path):
    doc = ezdxf.new()
    doc.layers.add("공조배관")
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "공조배관"})
    path = tmp_path / "input.dxf"
    doc.saveas(path)
    return path


class Storage:
    def __init__(self, source: Path | None = None, error: Exception | None = None,
                 upload_error: Exception | None = None, on_upload=None):
        self.source, self.error = source, error
        self.upload_error, self.on_upload = upload_error, on_upload
        self.uploaded: dict[str, bytes] = {}
        self.upload_calls = 0

    def download(self, key, path):
        if self.error is not None:
            raise self.error
        path.write_bytes(self.source.read_bytes())

    def upload(self, key, data):
        self.upload_calls += 1
        if self.on_upload is not None:
            self.on_upload(key, data)
        if self.upload_error is not None:
            raise self.upload_error
        self.uploaded[key] = data

    def delete_prefix(self, prefix: str):
        for k in [k for k in self.uploaded if k.startswith(prefix)]:
            del self.uploaded[k]


def queued(raw, input_json=None, sha256=None, ai_enabled=False, ext="dxf"):
    project, document, analysis = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    raw.execute("INSERT INTO project (id, owner_id, name, ai_enabled) VALUES (%s, %s, '큐 시험', %s)",
                (project, SEED_USER, ai_enabled))
    raw.execute("""INSERT INTO document (id, project_id, role, object_key, file_name, file_size, sha256, request_id, request_hash)
                   VALUES (%s, %s, 'DRAWING', %s, 'a.dxf', 10, %s, %s, 'h')""",
                (document, project, f"projects/{project}/uploads/{document}.{ext}", sha256, uuid.uuid4()))
    raw.execute("""INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                   VALUES (%s, %s, %s, %s, %s, 'h', 'QUEUED')""",
                (analysis, project, document, json.dumps(input_json or {"drawingId": str(document)}, ensure_ascii=False),
                 uuid.uuid4()))
    return analysis, document


def row(raw, analysis):
    return raw.execute("""SELECT state, stage, error_code, attempt_no, lease_until, lease_until - now() AS lease_left,
                                 finished_at, parser_version, ai_config_json, reuse_key, suggested_inputs_json,
                                 topology_meta_json FROM analysis WHERE id = %s""",
                       (analysis,)).fetchone()


def expire_lease(raw, analysis):
    raw.execute("UPDATE analysis SET lease_until = now() WHERE id = %s", (analysis,))


def counts(raw, analysis):
    return (raw.execute("SELECT count(*) AS n FROM drawing_layer WHERE analysis_id = %s", (analysis,)).fetchone()["n"],
            raw.execute("SELECT count(*) AS n FROM system_graph WHERE analysis_id = %s", (analysis,)).fetchone()["n"])


def test_claim_sets_running_attempt_and_lease(db, raw):
    analysis, document = queued(raw)
    job = db.claim_analysis()
    assert (job["id"], job["attempt"], job["document_id"], job["ai_enabled"]) == (analysis, 1, document, False)
    r = row(raw, analysis)
    assert (r["state"], r["attempt_no"]) == ("RUNNING", 1)
    assert 590 <= r["lease_left"].total_seconds() <= 600


def test_second_claimer_skips_row_locked_by_first(db, raw, conninfo):
    queued(raw)
    other = jobs.Db(conninfo)
    try:
        with db.conn.transaction():
            # 첫 워커가 선점 문장을 실행하고 아직 커밋하지 않았다
            first = db.conn.execute(jobs.Db.CLAIM_ANALYSIS).fetchone()
            assert first is not None
            started = time.monotonic()
            assert other.claim_analysis() is None
            assert time.monotonic() - started < 2           # 잠금을 기다리지 않는다
        assert other.claim_analysis() is None               # 커밋 뒤에는 RUNNING이고 lease가 남아 있다
    finally:
        other.conn.close()


def test_expired_lease_is_claimed_again_but_live_lease_and_third_attempt_are_not(db, raw):
    analysis, _ = queued(raw)
    db.claim_analysis()
    assert db.claim_analysis() is None
    expire_lease(raw, analysis)
    assert db.claim_analysis()["attempt"] == 2
    raw.execute("UPDATE analysis SET attempt_no = 3, lease_until = now() WHERE id = %s", (analysis,))
    assert db.claim_analysis() is None


def test_stale_run_writes_nothing(db, raw, dxf):
    """T16: 실행 1이 늦게 끝나도 실행 2의 상태와 결과를 덮어쓰지 못한다"""
    analysis, document = queued(raw)
    old = db.claim_analysis()
    expire_lease(raw, analysis)
    new = db.claim_analysis()
    assert new["attempt"] == 2
    before = row(raw, analysis)

    assert db.record_source(analysis, 1, document, "ab" * 32, "p", {"aiEnabled": False}, "k") is False
    assert db.finish_analysis(analysis, 1, [{"name": "L", "entityCounts": {}, "textSamples": []}],
                              {"floorCount": {"value": 9, "evidenceText": "9F"}}, jobs.SKELETON_GRAPH) is False
    assert db.fail_analysis(analysis, 1, "DXF_READ_FAILED") is False
    assert db.release_analysis(analysis, 1, "WORKER_ERROR") is False
    after = row(raw, analysis)
    assert {**after, "lease_left": None} == {**before, "lease_left": None}     # lease_until(시각)까지 그대로다
    assert counts(raw, analysis) == (0, 0)
    assert raw.execute("SELECT sha256 FROM document WHERE id = %s", (document,)).fetchone()["sha256"] is None

    jobs.handle_analysis(db, Storage(dxf), new)
    r = row(raw, analysis)
    assert (r["state"], r["attempt_no"], r["lease_until"]) == ("REVIEW", 2, None)
    assert r["finished_at"] is not None
    layers, systems = counts(raw, analysis)
    assert layers >= 1 and systems == 1
    assert old["attempt"] == 1


def test_worker_error_releases_lease_and_next_attempt_clears_error(db, raw, dxf):
    analysis, _ = queued(raw)
    assert jobs.run_once(db, Storage(error=OSError("S3 일시 오류"))) is True
    r = row(raw, analysis)
    assert (r["state"], r["error_code"], r["attempt_no"], r["finished_at"]) == ("RUNNING", "WORKER_ERROR", 1, None)
    assert 0 < r["lease_left"].total_seconds() <= 5
    expire_lease(raw, analysis)
    jobs.run_once(db, Storage(dxf))
    r = row(raw, analysis)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("REVIEW", None, 2, None)
    assert r["finished_at"] is not None


def test_suggested_inputs_stored_as_jsonb_or_sql_null(db, raw, dxf, tmp_path):
    """제안이 없으면 JSON null이 아니라 SQL NULL이다. A04가 칸 NULL을 suggestedInputs null로 읽는다"""
    empty, _ = queued(raw)
    jobs.run_once(db, Storage(dxf))
    doc = ezdxf.new()
    for text in ("1F", "2F"):
        doc.modelspace().add_text(text)
    doc.saveas(tmp_path / "floors.dxf")
    floors, _ = queued(raw)
    jobs.run_once(db, Storage(tmp_path / "floors.dxf"))
    read = "SELECT state, suggested_inputs_json IS NULL AS sql_null, suggested_inputs_json AS s FROM analysis WHERE id = %s"
    assert raw.execute(read, (empty,)).fetchone() == {"state": "REVIEW", "sql_null": True, "s": None}
    assert raw.execute(read, (floors,)).fetchone() == {
        "state": "REVIEW", "sql_null": False, "s": {"floorCount": {"value": 2, "evidenceText": "1F, 2F"},
                                                   "floorHeights": [{"level": 1, "floor": "1층"},
                                                                    {"level": 2, "floor": "2층"}]}}


def test_layer_change_does_not_commit_trial(db, raw, tmp_path):
    roles = {"실외기": "UNIT_LABEL", "실내기": "UNIT_LABEL", "냉매배관": "UNKNOWN"}
    analysis, _ = queued(raw, input_json={"layerRoles": roles, "pipingMode": "NEW_ROUTE"})
    doc = ezdxf.new()
    doc.units = 4
    doc.blocks.new("EQ").add_circle((0, 0), 25)
    space = doc.modelspace()
    space.add_blockref("EQ", (0, 0), dxfattribs={"layer": "실외기"})
    space.add_blockref("EQ", (3000, 0), dxfattribs={"layer": "실내기"})
    space.add_line((0, 0), (3000, 0), dxfattribs={"layer": "냉매배관"})
    for floor in ("1F", "2F"):
        space.add_text(floor)
    doc.saveas(tmp_path / "trial.dxf")
    jobs.run_once(db, Storage(tmp_path / "trial.dxf"))
    saved = row(raw, analysis)["suggested_inputs_json"]
    assert saved["floorCount"]["value"] == 2
    assert saved["layerChange"] == {"layer": "냉매배관", "role": "REFRIGERANT_PIPE", "fromRole": "UNKNOWN",
                                    "beforeTrees": 0, "afterTrees": 1, "beforeIndoor": 0, "afterIndoor": 1}
    assert raw.execute("SELECT role FROM drawing_layer WHERE analysis_id = %s AND layer_name = '냉매배관'",
                       (analysis,)).fetchone()["role"] == "UNKNOWN"
    assert not any(r["graph_json"].get("root") for r in raw.execute(
        "SELECT graph_json FROM system_graph WHERE analysis_id = %s", (analysis,)))


def test_job_error_fails_at_once(db, raw, tmp_path):
    analysis, _ = queued(raw, ext="pdf")
    pdf = tmp_path / "a.pdf"
    pdf.write_bytes(b"%PDF")
    jobs.run_once(db, Storage(pdf))
    r = row(raw, analysis)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("FAILED", "UNSUPPORTED_DRAWING", 1, None)
    assert r["finished_at"] is not None
    assert db.claim_analysis() is None


def test_exhausted_attempts_are_failed(db, raw, conninfo):
    analysis, _ = queued(raw)
    for _ in range(3):
        jobs.run_once(db, Storage(error=OSError("S3 일시 오류")))
        expire_lease(raw, analysis)
    jobs.run_once(db, Storage(error=OSError("불리면 안 됨")))
    r = row(raw, analysis)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("FAILED", "WORKER_ERROR", 3, None)
    assert r["finished_at"] is not None

    # 실패 기록 없이 lease만 지난 세 번째 실행(워커가 죽음)은 RETRY_EXHAUSTED
    silent, _ = queued(raw)
    raw.execute("UPDATE analysis SET state = 'RUNNING', attempt_no = 3, lease_until = now() WHERE id = %s", (silent,))
    locked, _ = queued(raw)
    raw.execute("UPDATE analysis SET state = 'RUNNING', attempt_no = 3, lease_until = now() WHERE id = %s", (locked,))
    with psycopg.connect(conninfo) as holder:
        holder.execute("SELECT 1 FROM analysis WHERE id = %s FOR UPDATE", (locked,))
        started = time.monotonic()
        db.expire_analyses()
        assert time.monotonic() - started < 2               # 잠긴 행은 건너뛴다
        holder.rollback()
    r = row(raw, silent)
    assert (r["state"], r["error_code"], r["lease_until"]) == ("FAILED", "RETRY_EXHAUSTED", None)
    assert r["finished_at"] is not None
    assert row(raw, locked)["state"] == "RUNNING"
    db.expire_analyses()
    assert row(raw, locked)["state"] == "FAILED"


def test_running_row_without_lease_is_recovered(db, raw):
    """PR 10 전 워커가 잡다 멈춘 행(lease 없음)도 다시 돈다"""
    analysis, _ = queued(raw)
    raw.execute("UPDATE analysis SET state = 'RUNNING', attempt_no = 1, lease_until = NULL WHERE id = %s", (analysis,))
    assert db.claim_analysis()["attempt"] == 2


def test_source_hash_and_reuse_key_are_recorded(db, raw, dxf):
    layer_roles = {"공조배관": "REFRIGERANT_PIPE"}
    first, document = queued(raw, input_json={"layerRoles": layer_roles, "pipingMode": "NEW_ROUTE"})
    jobs.run_once(db, Storage(dxf))
    r = row(raw, first)
    sha = raw.execute("SELECT sha256 FROM document WHERE id = %s", (document,)).fetchone()["sha256"]
    assert r["state"] == "REVIEW"
    assert sha == jobs.hashlib.sha256(dxf.read_bytes()).hexdigest()
    assert (r["parser_version"], r["ai_config_json"]) == (jobs.PARSER_VERSION, {"aiEnabled": False})
    assert jobs.PARSER_VERSION.startswith("s1-dwg2 s2-attrib1 ")    # 옛 형식 DWG 변환 판과 블록 속성 값을 넣은 레이어 요약 판(L1-ACCURACY)
    assert r["reuse_key"] == jobs.reuse_key(sha, jobs.PARSER_VERSION, {"pipingMode": "NEW_ROUTE", "layerRoles": layer_roles},
                                            {"aiEnabled": False})
    previous_version = f"s1-dwg2 s2-attrib1 floor1 s3s4-15 s9-4 doc3 ezdxf {ezdxf.__version__}"
    assert r["reuse_key"] != jobs.reuse_key(sha, previous_version, {"pipingMode": "NEW_ROUTE", "layerRoles": layer_roles},
                                            {"aiEnabled": False})

    # 같은 입력(키 순서만 다름)은 같은 키, 입력이나 AI 동의가 다르면 다른 키
    same, _ = queued(raw, input_json={"pipingMode": "NEW_ROUTE", "layerRoles": layer_roles})
    other_input, _ = queued(raw, input_json={"layerRoles": layer_roles, "pipingMode": "REUSE_PIPE"})
    other_ai, _ = queued(raw, input_json={"layerRoles": layer_roles, "pipingMode": "NEW_ROUTE"}, ai_enabled=True)
    for _ in range(3):
        jobs.run_once(db, Storage(dxf))
    keys = [row(raw, a)["reuse_key"] for a in (same, other_input, other_ai)]
    assert keys[0] == r["reuse_key"]
    assert len({r["reuse_key"], keys[1], keys[2]}) == 3


def test_reuse_key_is_fixed_text_hash():
    """원본 해시, 파서 버전, 키를 정렬하고 공백 없이 한글 그대로 쓴 두 JSON을 줄바꿈으로 이은 SHA-256 (셸 sha256sum으로 계산한 값)"""
    args = ("a" * 64, "p 1", {"pipingMode": "NEW_ROUTE", "layerRoles": {"공조배관": "REFRIGERANT_PIPE"}}, {"aiEnabled": False})
    assert jobs.reuse_key(*args) == "14f6839a4215ae676bdbce6ed24cf3fc17dadd7b458feabf4a54222c2cf7ad6d"
    assert jobs.reuse_key("b" * 64, *args[1:]) != jobs.reuse_key(*args)
    assert jobs.reuse_key(args[0], "p 2", *args[2:]) != jobs.reuse_key(*args)


def test_changed_source_fails_without_reuse_key(db, raw, dxf):
    analysis, document = queued(raw, sha256="0" * 64)
    jobs.run_once(db, Storage(dxf))
    r = row(raw, analysis)
    assert (r["state"], r["error_code"], r["reuse_key"], r["parser_version"]) == ("FAILED", "SOURCE_CHANGED", None, None)
    assert raw.execute("SELECT sha256 FROM document WHERE id = %s", (document,)).fetchone()["sha256"] == "0" * 64


def test_changed_source_on_retry_clears_previous_runs_key(db, raw, dxf):
    """실행 1이 다른 원본의 해시와 키를 남기고 멈춘 뒤 실행 2가 지금 파일을 받으면 SOURCE_CHANGED이고 앞선 키는 지운다"""
    analysis, document = queued(raw)
    first = db.claim_analysis()
    assert db.record_source(analysis, 1, document, "0" * 64, "p", {"aiEnabled": False}, "old-key") is True
    expire_lease(raw, analysis)
    jobs.run_once(db, Storage(dxf))
    r = row(raw, analysis)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("FAILED", "SOURCE_CHANGED", 2, None)
    assert (r["reuse_key"], r["parser_version"], r["ai_config_json"]) == (None, None, None)
    assert r["finished_at"] is not None
    assert raw.execute("SELECT sha256 FROM document WHERE id = %s", (document,)).fetchone()["sha256"] == "0" * 64
    assert first["attempt"] == 1


def test_claim_returns_file_name_and_lease_can_be_extended_only_by_owner(db, raw):
    analysis, _ = queued(raw)
    job = db.claim_analysis()
    assert job["file_name"] == "a.dxf"                       # L1 DocumentRef에 쓴다
    raw.execute("UPDATE analysis SET lease_until = now() + interval '1 minute' WHERE id = %s", (analysis,))
    assert db.extend_lease(analysis, 1) is True
    assert 590 <= row(raw, analysis)["lease_left"].total_seconds() <= 600
    assert db.extend_lease(analysis, 2) is False             # 다른 실행 번호는 lease를 건드리지 못한다
    expire_lease(raw, analysis)
    assert db.extend_lease(analysis, 1) is False


def test_expired_analysis_cannot_finish_without_documents(db, raw):
    analysis, _ = queued(raw)
    db.claim_analysis()
    expire_lease(raw, analysis)
    assert not db.finish_analysis(analysis, 1, [], None, {"systems": [], "items": []})
    assert row(raw, analysis)["state"] == "RUNNING"


@pytest.mark.parametrize("first", [False, True])
def test_document_results_share_references_and_commit_with_analysis(db, raw, first):
    analysis, _ = queued(raw)
    _, foreign_document = queued(raw)
    document = uuid.uuid4()
    raw.execute("""INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                   SELECT %s, project_id, 'NOTICE', %s, 'notice.pdf', 1, %s, 'h' FROM analysis WHERE id = %s""",
                (document, f"notice/{document}", uuid.uuid4(), analysis))
    job = db.claim_analysis()
    assert [r["id"] for r in db.selected_documents(job["project_id"], [document, foreign_document])] == [document]
    source = {"documentId": document, "kind": "PDF", "location": {"page": 1, "clauseNo": "2"}}
    docs = {"items": [], "documentValues": [], "optionalDocFailed": not first}
    if first:
        docs["pipingMode"] = {"value": "REUSE_PIPE", "evidenceText": "기존 배관", "sourceRef": source}
    else:
        item = jobs.analysis_docs.doc_pipeline.held_comparison("compare:test", "시험 사유", source_refs=[source])
        docs["items"].append(item)
        docs["documentValues"].append({"sourceRef": source, "valueKey": "spec:capacity", "rawValue": "25 kW",
                                       "normalized": None, "condition": {"value": 25}})
    graph = {"systems": [], "items": []}
    layers = [{"name": "PIPE", "entityCounts": {}, "textSamples": []}]
    assert not db.finish_analysis(analysis, 2, layers, None, graph, roles=None if first else {}, documents=docs)
    assert counts(raw, analysis) == (0, 0)
    assert raw.execute("SELECT count(*) AS n FROM source_ref WHERE document_id = %s", (document,)).fetchone()["n"] == 0
    assert db.finish_analysis(analysis, 1, layers, {"floorCount": {"value": 2}}, graph,
                              roles=None if first else {}, documents=docs)
    outcome = row(raw, analysis)
    assert outcome["state"] == "REVIEW" and outcome["error_code"] == (None if first else "OPTIONAL_DOC_FAILED")
    assert counts(raw, analysis) == (1, 0)
    ref, = raw.execute("SELECT id, location_json FROM source_ref WHERE document_id = %s", (document,)).fetchall()
    assert ref["location_json"] == source["location"]
    if first:
        assert outcome["suggested_inputs_json"] == {"floorCount": {"value": 2}, "pipingMode": {
            "value": "REUSE_PIPE", "evidenceText": "기존 배관", "sourceRefId": str(ref["id"])}}
    else:
        item = raw.execute("SELECT * FROM review_item WHERE analysis_id = %s", (analysis,)).fetchone()
        value = raw.execute("SELECT * FROM document_value WHERE analysis_id = %s", (analysis,)).fetchone()
        assert (item["kind"], item["verdict"], item["status"]) == ("COMPARISON", "NOT_COMPARABLE", "HELD")
        assert item["system_graph_id"] is None and not item["shd_required"] and item["hold_code"] is None
        assert item["source_ref_ids"] == [str(ref["id"])] and value["source_ref_id"] == ref["id"]
        assert value["normalized_json"] is None and value["condition_json"] == {"value": 25}


def test_document_storage_error_rolls_back_preceding_reference_and_layers(db, raw):
    analysis, drawing = queued(raw)
    db.claim_analysis()
    source = {"documentId": drawing, "kind": "PDF", "location": {"page": 1}}
    invalid = {**source, "documentId": uuid.uuid4()}
    item = jobs.analysis_docs.doc_pipeline.held_comparison("compare:test", "시험 사유", source_refs=[source, invalid])
    docs = {"items": [item], "documentValues": [], "optionalDocFailed": False}

    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        db.finish_analysis(analysis, 1, [{"name": "PIPE", "entityCounts": {}, "textSamples": []}], None,
                           {"systems": [], "items": []}, roles={}, documents=docs)

    assert row(raw, analysis)["state"] == "RUNNING"
    assert counts(raw, analysis) == (0, 0)
    assert raw.execute("SELECT count(*) AS n FROM source_ref WHERE document_id = %s", (drawing,)).fetchone()["n"] == 0


def test_concurrent_analyses_can_store_references_to_the_same_document(db, raw, conninfo):
    first, _ = queued(raw)
    second, document = uuid.uuid4(), uuid.uuid4()
    raw.execute("""INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                   SELECT %s, project_id, 'SPEC', %s, 'spec.pdf', 1, %s, 'h' FROM analysis WHERE id = %s""",
                (document, f"spec/{document}", uuid.uuid4(), first))
    raw.execute("""INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                   SELECT %s, project_id, drawing_id, input_json, %s, 'h', 'QUEUED' FROM analysis WHERE id = %s""",
                (second, uuid.uuid4(), first))
    assert {db.claim_analysis()["id"], db.claim_analysis()["id"]} == {first, second}
    source = {"documentId": document, "kind": "PDF", "location": {"page": 1}}
    item = jobs.analysis_docs.doc_pipeline.held_comparison("compare:test", "시험 사유", source_refs=[source])
    docs = {"items": [item], "documentValues": [], "optionalDocFailed": False}
    ready = threading.Barrier(2, timeout=10)

    def finish(analysis):
        worker = jobs.Db(conninfo)
        try:
            ready.wait()
            return worker.finish_analysis(analysis, 1, [], None, {"systems": [], "items": []}, roles={}, documents=docs)
        finally:
            worker.conn.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        assert list(executor.map(finish, [first, second])) == [True, True]
    rows = raw.execute("""SELECT r.analysis_id, s.document_id, s.id FROM review_item r
                          JOIN source_ref s ON s.id::text = r.source_ref_ids->>0 WHERE r.analysis_id = ANY(%s)""",
                       ([first, second],)).fetchall()
    assert {r["analysis_id"] for r in rows} == {first, second}
    assert {r["document_id"] for r in rows} == {document}
    assert len({r["id"] for r in rows}) == 2


def test_reclaimed_during_document_download_does_not_call_ai_or_finish(db, raw, dxf, monkeypatch):
    analysis, _ = queued(raw, ai_enabled=True)
    document = uuid.uuid4()
    raw.execute("""INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                   SELECT %s, project_id, 'NOTICE', %s, 'notice.pdf', 1, %s, 'h' FROM analysis WHERE id = %s""",
                (document, f"notice/{document}", uuid.uuid4(), analysis))
    raw.execute("UPDATE analysis SET input_json = %s WHERE id = %s", (json.dumps({"documentIds": [str(document)]}), analysis))
    job = db.claim_analysis()
    storage = Storage(dxf)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "시험값")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    def reclaim(key, path):
        expire_lease(raw, analysis)
        assert db.claim_analysis()["attempt"] == 2
        path.write_bytes(b"pdf")

    def unexpected(*_):
        pytest.fail("소유권을 잃은 실행이 문서 모델 호출에 진입함")

    storage.download_optional = reclaim
    monkeypatch.setattr(jobs.analysis_docs, "compare_documents", unexpected)
    jobs.handle_analysis(db, storage, job)
    outcome = row(raw, analysis)
    assert (outcome["attempt_no"], outcome["state"], outcome["error_code"]) == (2, "RUNNING", None)
    assert counts(raw, analysis) == (0, 0)


def test_layer_candidates_stored_as_jsonb_and_role_left_null(db, raw, dxf, monkeypatch):
    """L1 후보가 판단 상태, 이유와 함께 drawing_layer.ai_candidates에 jsonb로 들어가고 role은 담당자가 정하기 전까지 NULL이다(G7)"""
    from worker.gateway.providers.fake import FakeProvider
    from worker.gateway.routing import Routing

    monkeypatch.setenv("OPENAI_API_KEY", "시험값")
    provider = FakeProvider([{"task": "LAYER_ROLE", "layers": [{"name": "공조배관", "role": "REFRIGERANT_PIPE", "evidence": [], "sure": True, "reason": "시험 이유"}]}],
                            name="gpt-6-luna")
    monkeypatch.setattr(Routing, "provider", lambda self, role, name=None: provider)
    analysis, _ = queued(raw, ai_enabled=True)
    jobs.run_once(db, Storage(dxf))
    layers = {r["layer_name"]: (r["role"], r["ai_candidates"]) for r in raw.execute(
        "SELECT layer_name, role, ai_candidates FROM drawing_layer WHERE analysis_id = %s", (analysis,))}
    assert layers == {
        "0": (None, None), "Defpoints": (None, None),          # 개체가 없어 보내지 않은 레이어는 SQL NULL
        "공조배관": (None, {"role": "REFRIGERANT_PIPE", "evidenceSamples": [], "status": "SURE", "reason": "시험 이유",
                         "holdCode": None, "model": "gpt-6-luna", "promptVersion": "l1-v6"})}
    assert row(raw, analysis)["ai_config_json"] == {"aiEnabled": True, "L1": {"model": "gpt-6-luna", "promptVersion": "l1-v6",
                                                                              "effort": "medium"}}


@pytest.mark.parametrize("status", ["NO_RESPONSE", "BUDGET", "STOPPED"])
def test_investigation_failure_still_finishes_analysis(db, raw, tmp_path, monkeypatch, status):
    from worker.gateway.routing import Routing
    from worker.tests.test_cad_graph import ROLES, blank, line, unit
    from worker.tests.test_investigation_gateway import Model, call

    doc = blank()
    space = doc.modelspace()
    unit(space, (0, 0), "OUTDOOR")
    unit(space, (3000, 0))
    line(space, (1600, 0), (3000, 0))
    path = tmp_path / "open.dxf"
    doc.saveas(path)
    routing = Routing()
    if status == "NO_RESPONSE":
        actions = [None]
    elif status == "BUDGET":
        routing.config["budgetPerAnalysis"]["calls"] = 1
        actions = [call("nearby_text", targets=["P1"])]
    else:
        actions = [call("unknown"), call("try_link", pairs=[{"a": 1, "b": "P2"}]),
                   call("propose_link", proposals=[{"trial": "T999", "evidence": ["E999"]}]),
                   call("stop", target="all", reason="NO_EVIDENCE", finish=True)]
    model = Model(actions)
    model.name = routing.model(routing.primary("INVESTIGATION"))
    monkeypatch.setattr(routing, "provider", lambda *_: model)
    monkeypatch.setattr(jobs, "ai_plan", lambda *_: None)
    monkeypatch.setattr(jobs, "investigation_routing", lambda enabled: routing if enabled else None)
    real_build = jobs.cad_graph.build

    def graph_with_confirmed_floor(*args, **kwargs):
        graph = real_build(*args, **kwargs)
        graph["planFrames"] = ((-1000, -1000, 4000, 1000),)
        for system in graph["systems"]:
            for item in (*system["graph"]["terminals"], *system["graph"]["candidates"]):
                item.update(floor="1층", level=1)
        return graph

    monkeypatch.setattr(jobs.cad_graph, "build", graph_with_confirmed_floor)
    analysis, _ = queued(raw, input_json={"layerRoles": ROLES, "pipingMode": "NEW_ROUTE"}, ai_enabled=True)
    jobs.run_once(db, Storage(path))
    outcome = row(raw, analysis)
    assert outcome["state"] == "REVIEW" and outcome["error_code"] is None
    report = outcome["suggested_inputs_json"]["investigation"]
    assert report["status"] == status and report["linkProposals"] == []
    assert model.requests
    graphs = list(raw.execute("SELECT graph_json FROM system_graph WHERE analysis_id = %s", (analysis,)))
    assert graphs and all(not g["graph_json"].get("root") for g in graphs)


def test_background_flag_is_saved_only_after_upload(db, raw, tmp_path):
    """A04A: 파일을 올린 분석만 topology_meta_json.background에 올린 파일의 키가 들어간다. 올리기에 실패해도 분석은 REVIEW로 끝난다"""
    doc = ezdxf.new()
    doc.units = 4
    doc.layers.add("ARCH")
    doc.modelspace().add_line((0, 0), (5000, 0), dxfattribs={"layer": "ARCH"})
    path = tmp_path / "plan.dxf"
    doc.saveas(path)
    inputs = {"layerRoles": {"ARCH": "ARCH_BACKGROUND"}, "pipingMode": "NEW_ROUTE"}
    meta = {"unmatchedLinkHints": 0, "unmatchedUnitHints": 0}

    uploaded, _ = queued(raw, input_json=inputs)
    storage = Storage(path)
    jobs.run_once(db, storage)
    assert row(raw, uploaded)["topology_meta_json"] == {**meta, "background": f"analyses/{uploaded}/background-1.json"}
    assert list(storage.uploaded) == [f"analyses/{uploaded}/background-1.json"]

    failed, _ = queued(raw, input_json=inputs)
    jobs.run_once(db, Storage(path, upload_error=OSError("S3 끊김")))
    assert row(raw, failed)["state"] == "REVIEW"
    assert row(raw, failed)["topology_meta_json"] == meta


def test_roles_analysis_stores_systems_and_review_items(db, raw, tmp_path):
    """역할을 확정한 분석: 도면의 계통과 검토 항목을 쓰고 stage는 NULL, role은 확정값이다. 기호표 항목은 계통 없이 들어간다(PR 12)"""
    from .test_cad_graph import ROLES, drawing

    path = tmp_path / "graph.dxf"
    drawing().saveas(path)
    roles = {**{k.lower(): v for k, v in ROLES.items()}, "drain": "레이어 역할 아님"}     # 대소문자만 다른 이름도 같은 레이어다
    analysis, _ = queued(raw, input_json={"layerRoles": roles, "pipingMode": "NEW_ROUTE", "floorHeightM": 3.0})
    jobs.run_once(db, Storage(path))
    assert (row(raw, analysis)["state"], row(raw, analysis)["stage"]) == ("REVIEW", None)
    stored = {r["layer_name"]: r["role"] for r in raw.execute("SELECT layer_name, role FROM drawing_layer WHERE analysis_id = %s", (analysis,))}
    assert (stored["PIPE"], stored["LEG"], stored["DRAIN"], stored["0"]) == ("REFRIGERANT_PIPE", "LEGEND_TABLE", None, None)
    graph, = raw.execute("SELECT id, system_key, graph_json FROM system_graph WHERE analysis_id = %s", (analysis,))
    assert graph["system_key"] == "ODU-1" and len(graph["graph_json"]["segments"]) == 5
    items = raw.execute("""SELECT system_graph_id, target_key, kind, status, hold_code, shd_required, original_json, source_ref_ids
                           FROM review_item WHERE analysis_id = %s""", (analysis,)).fetchall()
    assert len(items) == 20 + 3
    assert {i["system_graph_id"] for i in items if i["kind"] == "CAD_VALUE"} == {graph["id"]}
    assert [i["system_graph_id"] for i in items if i["kind"] == "LEGEND"] == [None] * 3
    assert {i["status"] for i in items} == {"PENDING"}
    # 장비 4대와 구간 5개가 도면 근거를 하나씩 쓰고 한 구간의 세 항목은 같은 근거를 가리킨다. 단위와 기호표는 근거가 없다
    ref = {i["target_key"]: i["source_ref_ids"] for i in items}
    assert len({r for ids in ref.values() for r in ids}) == 9 and ref["ODU-1:unit"] == ref["legend:B"] == []
    assert ref["ODU-1:seg-1:length"] == ref["ODU-1:seg-1:height"] == ref["ODU-1:seg-1:diameter"]
    stored = raw.execute("""SELECT s.kind, s.location_json, s.document_id = a.drawing_id AS of_drawing
                            FROM source_ref s, analysis a WHERE s.id = %s AND a.id = %s""", (ref["ODU-1:odu"][0], analysis)).fetchone()
    assert stored["of_drawing"] and stored["kind"] == "CAD"
    assert stored["location_json"] == {**{k: graph["graph_json"]["nodes"][0][k] for k in ("handle", "layer", "x", "y")}, "unit": "mm"}
    seg1 = next(i for i in items if i["target_key"] == "ODU-1:seg-1:length")
    assert (seg1["shd_required"], seg1["original_json"]["lengthKind"]) == (True, "FIELD_INPUT")
    assert row(raw, analysis)["topology_meta_json"] == {"unmatchedLinkHints": 0, "unmatchedUnitHints": 0}
    assert row(raw, analysis)["parser_version"] == jobs.PARSER_VERSION


def test_topology_meta_stores_unmatched_hints_and_is_null_on_first_analysis(db, raw, tmp_path):
    """첫 분석은 topology_meta_json이 NULL이고, 역할 확정 분석은 미매칭 힌트 수를 저장한다"""
    from .test_cad_graph import ROLES, drawing

    path = tmp_path / "meta.dxf"
    drawing().saveas(path)
    first, _ = queued(raw, input_json={})
    jobs.run_once(db, Storage(path))
    assert row(raw, first)["topology_meta_json"] is None

    second, _ = queued(raw, input_json={
        "layerRoles": ROLES,
        "topologyHints": {
            "units": [{"x": 999999.0, "y": 999999.0, "kind": "OUTDOOR"}],
            "links": [{"from": [999999.0, 999999.0], "to": [888888.0, 888888.0], "floors": 1}],
        },
    })
    jobs.run_once(db, Storage(path))
    assert row(raw, second)["topology_meta_json"] == {"unmatchedLinkHints": 1, "unmatchedUnitHints": 1}


# ---------- 출력 큐 (PR 15, DB 설계 2.4와 4장, T13, T16) ----------

def queued_export(raw, snapshot=None, fmt="SHD", target_version="1.9.14.0"):
    from worker.export import skeleton
    project, document, analysis, system, export_id = (uuid.uuid4() for _ in range(5))
    snap = skeleton.SNAPSHOT if snapshot is None else snapshot
    raw.execute("INSERT INTO project (id, owner_id, name) VALUES (%s, %s, '출력 큐 시험')", (project, SEED_USER))
    raw.execute("""INSERT INTO document (id, project_id, role, object_key, file_name, file_size, request_id, request_hash)
                   VALUES (%s, %s, 'DRAWING', %s, 'a.dxf', 10, %s, 'h')""",
                (document, project, f"projects/{project}/uploads/{document}.dxf", uuid.uuid4()))
    raw.execute("""INSERT INTO analysis (id, project_id, drawing_id, input_json, request_id, request_hash, state)
                   VALUES (%s, %s, %s, '{}', %s, 'h', 'REVIEW')""",
                (analysis, project, document, uuid.uuid4()))
    raw.execute("INSERT INTO system_graph (id, analysis_id, system_key, graph_json) VALUES (%s, %s, 'ODU-1', '{}')",
                (system, analysis))
    raw.execute("""INSERT INTO export_run (id, analysis_id, system_graph_id, review_version, request_id, request_hash,
                                           format, state, snapshot_json, target_version)
                   VALUES (%s, %s, %s, 1, %s, 'h', %s, 'QUEUED', %s, %s)""",
                (export_id, analysis, system, uuid.uuid4(), fmt, json.dumps(snap, ensure_ascii=False), target_version))
    return export_id, project, analysis


def export_row(raw, export_id):
    return raw.execute("""SELECT state, error_code, attempt_no, lease_until, lease_until - now() AS lease_left,
                                 object_key, checksum_sha256, module_version, started_at, finished_at
                          FROM export_run WHERE id = %s""", (export_id,)).fetchone()


def expire_export_lease(raw, export_id):
    raw.execute("UPDATE export_run SET lease_until = now() WHERE id = %s", (export_id,))


def test_export_claim_sets_running_attempt_and_lease(db, raw):
    export_id, _, _ = queued_export(raw)
    job = db.claim_export()
    assert (job["id"], job["attempt"], job["format"], job["target_version"]) == (export_id, 1, "SHD", "1.9.14.0")
    assert isinstance(job["snapshot_json"], dict)
    r = export_row(raw, export_id)
    assert (r["state"], r["attempt_no"]) == ("RUNNING", 1)
    assert r["started_at"] is not None
    assert 590 <= r["lease_left"].total_seconds() <= 600


def test_export_second_claimer_skips_row_locked_by_first(db, raw, conninfo):
    """T16: 두 연결이 같은 출력을 함께 잡지 못한다"""
    queued_export(raw)
    other = jobs.Db(conninfo)
    try:
        with other.conn.transaction():
            other.conn.execute("SET lock_timeout = '1s'")
        with db.conn.transaction():
            first = db.conn.execute(jobs.Db.CLAIM_EXPORT).fetchone()
            assert first is not None
            started = time.monotonic()
            assert other.claim_export() is None
            assert time.monotonic() - started < 2
        assert other.claim_export() is None
    finally:
        other.conn.close()


def test_export_expired_lease_is_reclaimed_up_to_third_attempt(db, raw):
    export_id, _, _ = queued_export(raw)
    assert db.claim_export()["attempt"] == 1
    assert db.claim_export() is None
    expire_export_lease(raw, export_id)
    assert db.claim_export()["attempt"] == 2
    raw.execute("UPDATE export_run SET attempt_no = 3, lease_until = now() WHERE id = %s", (export_id,))
    assert db.claim_export() is None


def test_export_running_row_without_lease_is_recovered_or_expired(db, raw):
    """PR 15 전 워커가 잡다 멈춘 행(lease 없음)도 구버전 종료 뒤 복구 또는 정리된다"""
    recover_id, _, _ = queued_export(raw)
    raw.execute("UPDATE export_run SET state = 'RUNNING', attempt_no = 1, lease_until = NULL WHERE id = %s", (recover_id,))
    assert db.claim_export()["attempt"] == 2

    exhausted_id, _, _ = queued_export(raw)
    raw.execute("UPDATE export_run SET state = 'RUNNING', attempt_no = 3, lease_until = NULL WHERE id = %s", (exhausted_id,))
    db.expire_exports()
    r = export_row(raw, exhausted_id)
    assert (r["state"], r["error_code"], r["lease_until"]) == ("FAILED", "RETRY_EXHAUSTED", None)
    assert r["finished_at"] is not None


def test_export_stale_run_and_short_lease_write_nothing(db, raw):
    """T16: 오래된 실행은 업로드도 DB 갱신도 못 하고, 남은 lease가 1분 이하인 실행도 업로드를 거부한다"""
    export_id, _, _ = queued_export(raw)
    old = db.claim_export()
    expire_export_lease(raw, export_id)
    new = db.claim_export()
    assert (old["attempt"], new["attempt"]) == (1, 2)
    before = export_row(raw, export_id)

    uploads = []
    assert db.finish_export(export_id, 1, f"exports/{export_id}/attempt-1.shd", "ab" * 32, jobs.MODULE_VERSION,
                            lambda: uploads.append(1)) is False
    assert uploads == []
    assert db.fail_export(export_id, 1, "SHD_READBACK_MISMATCH") is False
    assert db.release_export(export_id, 1, "WORKER_ERROR") is False
    after = export_row(raw, export_id)
    assert {**after, "lease_left": None} == {**before, "lease_left": None}

    storage = Storage()
    jobs.handle_export(db, storage, new)
    r = export_row(raw, export_id)
    expected_key = f"exports/{export_id}/attempt-2.shd"
    assert (r["state"], r["attempt_no"], r["lease_until"], r["error_code"]) == ("READY", 2, None, None)
    assert (r["object_key"], r["module_version"]) == (expected_key, "shd-s8 4")
    assert r["checksum_sha256"] == jobs.hashlib.sha256(storage.uploaded[expected_key]).hexdigest()

    # 실행 2가 READY로 끝낸 뒤 실행 1이 늦게 handle_export를 돌려도 S3 업로드 0건, DB 그대로
    jobs.handle_export(db, storage, old)
    assert list(storage.uploaded) == [expected_key]
    assert export_row(raw, export_id)["object_key"] == expected_key
    assert export_row(raw, export_id)["checksum_sha256"] == r["checksum_sha256"]

    # 남은 lease가 1분 이하(30초)이면 finish_export가 업로드 콜백을 부르지 않고 False
    tight_id, _, _ = queued_export(raw)
    tight = db.claim_export()
    raw.execute("UPDATE export_run SET lease_until = now() + interval '30 seconds' WHERE id = %s", (tight_id,))
    tight_storage = Storage()
    jobs.handle_export(db, tight_storage, tight)
    assert tight_storage.upload_calls == 0
    assert export_row(raw, tight_id)["state"] == "RUNNING"


def test_export_stale_worker_after_project_delete_uploads_nothing(db, raw):
    """A16 삭제 뒤 오래된 워커가 재개돼도 S3에 좀비 파일을 만들지 않는다"""
    export_id, project_id, _ = queued_export(raw)
    old = db.claim_export()
    expire_export_lease(raw, export_id)
    new = db.claim_export()

    storage = Storage()
    jobs.handle_export(db, storage, new)
    prefix = f"exports/{export_id}"
    assert [k for k in storage.uploaded if k.startswith(prefix)] == [f"{prefix}/attempt-2.shd"]

    # A16 삭제(행 삭제 + S3 exports/{id} 접두어 삭제)
    raw.execute("DELETE FROM export_run WHERE id = %s", (export_id,))
    raw.execute("DELETE FROM system_graph WHERE analysis_id IN (SELECT id FROM analysis WHERE project_id = %s)", (project_id,))
    raw.execute("DELETE FROM analysis WHERE project_id = %s", (project_id,))
    raw.execute("DELETE FROM document WHERE project_id = %s", (project_id,))
    raw.execute("DELETE FROM project WHERE id = %s", (project_id,))
    storage.delete_prefix(prefix)
    assert [k for k in storage.uploaded if k.startswith(prefix)] == []

    before_calls = storage.upload_calls
    jobs.handle_export(db, storage, old)
    assert storage.upload_calls == before_calls
    assert [k for k in storage.uploaded if k.startswith(prefix)] == []


def test_export_finish_holds_for_update_lock_during_upload_and_checks_clock_timestamp(db, raw, conninfo):
    """실제 업로드 동안 FOR UPDATE 잠금이 유지되고 A16 성공/실패/DB 단절과 잠금 대기 1분 경계가 설계대로 동작한다"""
    # 1) 업로드 성공 분기: 업로드 중 NOWAIT 실패, SKIP LOCKED 즉시 None, A16은 대기 후 READY 보고 삭제
    export_id, _, _ = queued_export(raw)
    job = db.claim_export()
    entered, proceed = threading.Event(), threading.Event()
    storage = Storage(on_upload=lambda k, d: (entered.set(), proceed.wait(timeout=10)))
    worker_thread = threading.Thread(target=jobs.handle_export, args=(db, storage, job))
    worker_thread.start()
    assert entered.wait(timeout=5)

    a16_result = {}
    a16_started = threading.Event()

    def run_a16():
        with psycopg.connect(conninfo, row_factory=dict_row) as c:
            with c.transaction():
                a16_started.set()
                c.execute("SELECT id FROM export_run WHERE id = %s FOR UPDATE", (export_id,)).fetchone()
                busy = c.execute("SELECT EXISTS (SELECT 1 FROM export_run WHERE id = %s AND state IN ('QUEUED', 'RUNNING')) AS b",
                                 (export_id,)).fetchone()["b"]
                a16_result["busy"] = busy
                if not busy:
                    c.execute("DELETE FROM export_run WHERE id = %s", (export_id,))
                    a16_result["deleted"] = True

    with psycopg.connect(conninfo, autocommit=True, row_factory=dict_row) as probe:
        with pytest.raises(psycopg.errors.LockNotAvailable):
            probe.execute("SELECT id FROM export_run WHERE id = %s FOR UPDATE NOWAIT", (export_id,))
        t0 = time.monotonic()
        assert probe.execute("SELECT id FROM export_run WHERE id = %s FOR UPDATE SKIP LOCKED", (export_id,)).fetchone() is None
        assert time.monotonic() - t0 < 2

    a16_thread = threading.Thread(target=run_a16)
    a16_thread.start()
    assert a16_started.wait(timeout=5)
    a16_thread.join(timeout=0.3)
    assert a16_thread.is_alive()                         # 업로드가 끝날 때까지 A16이 행 잠금에서 대기한다
    proceed.set()
    worker_thread.join(timeout=5)
    a16_thread.join(timeout=5)
    assert a16_result == {"busy": False, "deleted": True}

    # 2) 업로드 실패 분기: 예외 시 잠금이 롤백되고 RUNNING 유지 → A16 진행 중 검사 참(409)
    fail_id, _, _ = queued_export(raw)
    fail_job = db.claim_export()
    entered2, proceed2 = threading.Event(), threading.Event()
    fail_storage = Storage(upload_error=OSError("S3 일시 오류"),
                           on_upload=lambda k, d: (entered2.set(), proceed2.wait(timeout=10)))
    err_holder = []

    def run_fail():
        try:
            jobs.handle_export(db, fail_storage, fail_job)
        except Exception as exc:  # noqa: BLE001
            err_holder.append(exc)

    t_fail = threading.Thread(target=run_fail)
    t_fail.start()
    assert entered2.wait(timeout=5)
    a16_busy = {}

    def check_a16_busy():
        with psycopg.connect(conninfo, row_factory=dict_row) as c:
            with c.transaction():
                c.execute("SELECT id FROM export_run WHERE id = %s FOR UPDATE", (fail_id,)).fetchone()
                a16_busy["busy"] = c.execute(
                    "SELECT EXISTS (SELECT 1 FROM export_run WHERE id = %s AND state IN ('QUEUED', 'RUNNING')) AS b",
                    (fail_id,)).fetchone()["b"]

    t_a16_2 = threading.Thread(target=check_a16_busy)
    t_a16_2.start()
    t_a16_2.join(timeout=0.3)
    assert t_a16_2.is_alive()
    proceed2.set()
    t_fail.join(timeout=5)
    t_a16_2.join(timeout=5)
    assert len(err_holder) == 1 and isinstance(err_holder[0], OSError)
    assert a16_busy == {"busy": True}
    assert export_row(raw, fail_id)["state"] == "RUNNING"

    # 3) 업로드 중 DB 세션 강제 종료: 1회차와 마지막 3회차 모두 커밋된 lease가 재선점, 소진 정리, A16을 차단한다
    for target_attempt in (1, 3):
        drop_id, _, _ = queued_export(raw)
        if target_attempt == 3:
            raw.execute("UPDATE export_run SET state = 'RUNNING', attempt_no = 2, lease_until = now() WHERE id = %s",
                        (drop_id,))
        drop_db = jobs.Db(conninfo)
        try:
            drop_job = drop_db.claim_export()
            assert (drop_job["id"], drop_job["attempt"]) == (drop_id, target_attempt)
            with drop_db.conn.transaction():
                pid = drop_db.conn.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
            entered3, proceed3 = threading.Event(), threading.Event()
            drop_err = []

            def run_drop(ddb=drop_db, djob=drop_job, ev_in=entered3, ev_go=proceed3, errs=drop_err):
                try:
                    jobs.handle_export(ddb, Storage(on_upload=lambda k, d: (ev_in.set(), ev_go.wait(timeout=10))), djob)
                except Exception as exc:  # noqa: BLE001
                    errs.append(exc)

            t_drop = threading.Thread(target=run_drop)
            t_drop.start()
            assert entered3.wait(timeout=5)
            terminated = raw.execute("SELECT pg_terminate_backend(%s, 5000) AS ok", (pid,)).fetchone()["ok"]
            assert terminated is True
            other = jobs.Db(conninfo)
            try:
                assert other.claim_export() is None
                other.expire_exports()
                assert export_row(raw, drop_id)["state"] == "RUNNING"
                busy = raw.execute("SELECT EXISTS (SELECT 1 FROM export_run WHERE id = %s AND state IN ('QUEUED', 'RUNNING')) AS b",
                                   (drop_id,)).fetchone()["b"]
                assert busy is True
            finally:
                other.conn.close()
            proceed3.set()
            t_drop.join(timeout=5)
            assert not t_drop.is_alive()
            assert drop_err and isinstance(drop_err[0], psycopg.OperationalError)
            assert export_row(raw, drop_id)["state"] == "RUNNING"
            if target_attempt == 3:
                expire_export_lease(raw, drop_id)
                db.expire_exports()
                assert (export_row(raw, drop_id)["state"], export_row(raw, drop_id)["error_code"]) == ("FAILED", "RETRY_EXHAUSTED")
        finally:
            drop_db.conn.close()

    # 4) 잠금 대기 중 1분 경계 초과: 트랜잭션 시작(now)은 60초 초과, 잠금 해제 시점(clock_timestamp)은 60초 이하
    wait_id, _, _ = queued_export(raw)
    wait_job = db.claim_export()
    with db.conn.transaction():
        db_pid = db.conn.execute("SELECT pg_backend_pid() AS pid").fetchone()["pid"]
    wait_storage = Storage()
    wait_result: dict[str, object] = {}
    wait_errors: list[Exception] = []

    def run_finish():
        try:
            key = f"exports/{wait_id}/attempt-{wait_job['attempt']}.shd"
            wait_result["ok"] = db.finish_export(
                wait_id,
                wait_job["attempt"],
                key,
                "ab" * 32,
                jobs.MODULE_VERSION,
                lambda: wait_storage.upload(key, b"shd"),
            )
        except Exception as exc:  # noqa: BLE001
            wait_errors.append(exc)

    with psycopg.connect(conninfo) as holder:
        raw.execute("UPDATE export_run SET lease_until = clock_timestamp() + interval '62 seconds' WHERE id = %s", (wait_id,))
        holder.execute("SELECT 1 FROM export_run WHERE id = %s FOR UPDATE", (wait_id,))
        t_wait = threading.Thread(target=run_finish)
        t_wait.start()
        deadline = time.monotonic() + 5.0
        waiting = False
        while time.monotonic() < deadline:
            row = raw.execute("SELECT wait_event_type FROM pg_stat_activity WHERE pid = %s", (db_pid,)).fetchone()
            if row and row["wait_event_type"] == "Lock":
                waiting = True
                break
            time.sleep(0.02)
        assert waiting is True
        timing = raw.execute("""SELECT EXTRACT(EPOCH FROM e.lease_until - a.xact_start) AS left_at_start,
                                       EXTRACT(EPOCH FROM e.lease_until - clock_timestamp()) AS left_now
                                FROM export_run e, pg_stat_activity a
                                WHERE e.id = %s AND a.pid = %s""", (wait_id, db_pid)).fetchone()
        assert timing["left_at_start"] > 60.0            # now() 기준으로는 아직 1분 초과였다
        while raw.execute("SELECT EXTRACT(EPOCH FROM lease_until - clock_timestamp()) AS s FROM export_run WHERE id = %s",
                          (wait_id,)).fetchone()["s"] > 59.8:
            time.sleep(0.05)
        left_on_release = raw.execute("SELECT EXTRACT(EPOCH FROM lease_until - clock_timestamp()) AS s FROM export_run WHERE id = %s",
                                      (wait_id,)).fetchone()["s"]
        assert left_on_release <= 60.0                   # 잠금 해제 시점에는 1분 이하다
        holder.rollback()
        t_wait.join(timeout=5)
    assert not t_wait.is_alive()
    assert wait_errors == []
    assert wait_result == {"ok": False}
    assert wait_storage.upload_calls == 0
    assert export_row(raw, wait_id)["state"] == "RUNNING"


def test_export_worker_error_releases_lease_and_next_attempt_clears_error(db, raw):
    export_id, _, _ = queued_export(raw)
    assert jobs.run_once(db, Storage(upload_error=OSError("S3 일시 오류"))) is True
    r = export_row(raw, export_id)
    assert (r["state"], r["error_code"], r["attempt_no"], r["finished_at"]) == ("RUNNING", "WORKER_ERROR", 1, None)
    assert 0 < r["lease_left"].total_seconds() <= 5
    expire_export_lease(raw, export_id)

    storage = Storage()
    assert jobs.run_once(db, storage) is True
    r = export_row(raw, export_id)
    key = f"exports/{export_id}/attempt-2.shd"
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("READY", None, 2, None)
    assert (r["object_key"], r["module_version"]) == (key, "shd-s8 4")
    assert r["checksum_sha256"] == jobs.hashlib.sha256(storage.uploaded[key]).hexdigest()
    assert r["finished_at"] is not None


def test_export_exhausted_attempts_are_failed_and_unlock_project_delete(db, raw, conninfo):
    export_id, _, _ = queued_export(raw)
    for _ in range(3):
        jobs.run_once(db, Storage(upload_error=OSError("S3 일시 오류")))
        expire_export_lease(raw, export_id)
    jobs.run_once(db, Storage(upload_error=OSError("불리면 안 됨")))
    r = export_row(raw, export_id)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("FAILED", "WORKER_ERROR", 3, None)
    assert (r["object_key"], r["checksum_sha256"]) == (None, None)
    assert r["finished_at"] is not None

    # 실패 기록 없이 lease만 지난 3회차(워커 죽음) → RETRY_EXHAUSTED, 삭제 차단 해제
    silent, _, _ = queued_export(raw)
    raw.execute("UPDATE export_run SET state = 'RUNNING', attempt_no = 3, lease_until = now() WHERE id = %s", (silent,))
    locked, _, _ = queued_export(raw)
    raw.execute("UPDATE export_run SET state = 'RUNNING', attempt_no = 3, lease_until = now() WHERE id = %s", (locked,))
    with psycopg.connect(conninfo) as holder:
        holder.execute("SELECT 1 FROM export_run WHERE id = %s FOR UPDATE", (locked,))
        with db.conn.transaction():
            db.conn.execute("SET lock_timeout = '1s'")
        try:
            started = time.monotonic()
            db.expire_exports()
            assert time.monotonic() - started < 2
        finally:
            with db.conn.transaction():
                db.conn.execute("RESET lock_timeout")
        holder.rollback()
    r = export_row(raw, silent)
    assert (r["state"], r["error_code"], r["lease_until"]) == ("FAILED", "RETRY_EXHAUSTED", None)
    assert r["finished_at"] is not None
    # ProjectDeletion의 진행 중 검사(state IN ('QUEUED', 'RUNNING'))가 거짓이 된다
    busy = raw.execute("SELECT EXISTS (SELECT 1 FROM export_run WHERE id = %s AND state IN ('QUEUED', 'RUNNING')) AS b",
                       (silent,)).fetchone()["b"]
    assert busy is False
    assert export_row(raw, locked)["state"] == "RUNNING"
    db.expire_exports()
    assert export_row(raw, locked)["state"] == "FAILED"


def test_export_deterministic_failures_mark_failed_immediately_with_stage_logs(db, raw, monkeypatch, caplog):
    from worker.export import shd_archive, shd_tree, skeleton
    caplog.set_level("ERROR")

    def run_and_check(snap, expected_code, *, fmt="SHD", target_version="1.9.14.0"):
        eid, _, _ = queued_export(raw, snapshot=snap, fmt=fmt, target_version=target_version)
        storage = Storage()
        jobs.run_once(db, storage)
        r = export_row(raw, eid)
        assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("FAILED", expected_code, 1, None)
        assert (r["object_key"], r["checksum_sha256"]) == (None, None)
        assert r["finished_at"] is not None
        assert storage.upload_calls == 0
        assert db.claim_export() is None
        return eid

    # 1) 카탈로그 밖 모델, 종류 불일치
    bad_model = {"system_name": "ODU-1", "outdoor": {"model": "UNKNOWN_ODU"},
                 "root": {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 3.0, "elbows": 0}}}
    run_and_check(bad_model, "SHD_MODEL_UNSUPPORTED")
    swapped_kind = {"system_name": "ODU-1", "outdoor": {"model": "RNW072PA2S"},
                    "root": {"type": "INDOOR", "model": "RPUW082X9V", "pipe": {"real_m": 3.0, "elbows": 0}}}
    run_and_check(swapped_kind, "SHD_MODEL_UNSUPPORTED")

    # 2) 스냅샷 구조/값 결함(2c SnapshotError 포함)
    run_and_check({"system_name": "ODU-1", "outdoor": {"model": 123},
                   "root": {"type": "INDOOR", "model": "RNW072PA2S", "pipe": {"real_m": 3.0, "elbows": 0}}}, "SHD_INVALID_SNAPSHOT")
    run_and_check({"system_name": "ODU-1", "outdoor": {"model": "RPUW082X9V"},
                   "root": {"type": "INDOOR", "model": "RNW072PA2S", "children": None, "pipe": {"real_m": 3.0, "elbows": 0}}},
                  "SHD_INVALID_SNAPSHOT")
    branch = skeleton.SNAPSHOT["root"]
    run_and_check(skeleton.SNAPSHOT | {"root": branch | {"children": branch["children"][:1]}},
                  "SHD_INVALID_SNAPSHOT")

    # 3) 대상 버전 불일치, 미지원 형식
    run_and_check(skeleton.SNAPSHOT, "TARGET_VERSION_MISMATCH", target_version="1.9.13.0")
    run_and_check(skeleton.SNAPSHOT, "UNSUPPORTED_EXPORT_FORMAT", fmt="CSV", target_version=None)

    # 4) 역읽기 형식 확인 실패(JSON, BOM JSON, .shdx) → 로그에 '형식 확인'
    for bad in (b'{"a": 1}', b'\xef\xbb\xbf{"a": 1}', shd_archive.write_shdx(shd_tree.build_tree(skeleton.SNAPSHOT))):
        caplog.clear()
        with monkeypatch.context() as mp:
            mp.setattr(jobs, "write_shd", lambda tree, b=bad: b)
            eid = run_and_check(skeleton.SNAPSHOT, "SHD_READBACK_MISMATCH")
        assert str(eid) in caplog.text and "형식 확인" in caplog.text

    # 5) 역읽기 값 대조 실패(유효 .shd지만 값 다름, 또는 비문자열 계통 키) → 1회차에 즉시 FAILED, 로그에 '값 대조'
    diff_tree = shd_tree.build_tree(skeleton.SNAPSHOT)
    diff_tree["000_Multi V 1"]["UnitObject"]["m_strUnitModelName"] = "RPUW102X9V"
    diff_bytes = shd_archive.write_shd(diff_tree)
    caplog.clear()
    with monkeypatch.context() as mp:
        mp.setattr(jobs, "write_shd", lambda tree: diff_bytes)
        eid = run_and_check(skeleton.SNAPSHOT, "SHD_READBACK_MISMATCH")
    assert str(eid) in caplog.text and "값 대조" in caplog.text

    real_read = shd_archive.read_shd

    def int_key_read(data):
        back = real_read(data)
        back[0] = back.pop("000_Multi V 1")
        return back

    caplog.clear()
    with monkeypatch.context() as mp:
        mp.setattr(jobs, "read_shd", int_key_read)
        eid = run_and_check(skeleton.SNAPSHOT, "SHD_READBACK_MISMATCH")
    assert str(eid) in caplog.text and "값 대조" in caplog.text


def test_export_broken_catalog_retries_as_worker_error_and_recovers(db, raw, tmp_path, monkeypatch):
    """배포 잘못(카탈로그 누락/빈 목록/계열 누락/버전 불일치)은 WORKER_ERROR로 재시도하고 같은 경로 복구 뒤 READY가 된다"""
    from worker.export import catalog as export_catalog
    real_text = export_catalog.CATALOG_PATH.read_text(encoding="utf-8")
    cat_path = tmp_path / "lats-1.9.14.0-models.json"
    monkeypatch.setattr(export_catalog, "CATALOG_PATH", cat_path)

    # 1) 파일 누락(1회차) → 빈 목록(2회차) → 같은 경로 복구(3회차 READY)
    export_id, _, _ = queued_export(raw)
    jobs.run_once(db, Storage())
    r = export_row(raw, export_id)
    assert (r["state"], r["error_code"], r["attempt_no"]) == ("RUNNING", "WORKER_ERROR", 1)
    assert 0 < r["lease_left"].total_seconds() <= 5

    cat_path.write_text('{"latsVersion": "1.9.14.0", "series": "S", "models": []}', encoding="utf-8")
    expire_export_lease(raw, export_id)
    jobs.run_once(db, Storage())
    r = export_row(raw, export_id)
    assert (r["state"], r["error_code"], r["attempt_no"]) == ("RUNNING", "WORKER_ERROR", 2)

    cat_path.write_text(real_text, encoding="utf-8")
    expire_export_lease(raw, export_id)
    storage = Storage()
    jobs.run_once(db, storage)
    r = export_row(raw, export_id)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("READY", None, 3, None)
    assert r["object_key"] == f"exports/{export_id}/attempt-3.shd"

    # 2) 계열 누락(1회차) → 버전 불일치(2회차) → 같은 경로 복구(3회차 READY)
    export_id2, _, _ = queued_export(raw)
    cat_path.write_text('{"latsVersion": "1.9.14.0", "models": [{"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT"}]}', encoding="utf-8")
    jobs.run_once(db, Storage())
    r = export_row(raw, export_id2)
    assert (r["state"], r["error_code"], r["attempt_no"]) == ("RUNNING", "WORKER_ERROR", 1)

    cat_path.write_text('{"latsVersion": "1.9.13.0", "series": "S", "models": [{"model": "RPUW082X9V", "kind": "OUTDOOR_UNIT"}]}',
                        encoding="utf-8")
    expire_export_lease(raw, export_id2)
    jobs.run_once(db, Storage())
    r = export_row(raw, export_id2)
    assert (r["state"], r["error_code"], r["attempt_no"]) == ("RUNNING", "WORKER_ERROR", 2)

    cat_path.write_text(real_text, encoding="utf-8")
    expire_export_lease(raw, export_id2)
    storage2 = Storage()
    jobs.run_once(db, storage2)
    r = export_row(raw, export_id2)
    assert (r["state"], r["error_code"], r["attempt_no"], r["lease_until"]) == ("READY", None, 3, None)
    assert r["object_key"] == f"exports/{export_id2}/attempt-3.shd"
