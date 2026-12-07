"""분석 큐 선점, lease, 실행 번호 조건 저장, 시도 소진 정리, 재사용 키 (PR 10, DB 설계 2.4와 4장, T16).

SQL은 실제 PostgreSQL로 확인한다. docker로 빈 포트에 컨테이너를 띄우고 API의 Flyway 마이그레이션을 차례로 적용한다.
docker가 없으면 로컬에서는 건너뛰고 CI(환경 변수 CI)에서는 실패한다.
"""
import json
import os
import shutil
import subprocess
import time
import uuid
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
    def __init__(self, source: Path | None = None, error: Exception | None = None):
        self.source, self.error = source, error

    def download(self, key, path):
        if self.error is not None:
            raise self.error
        path.write_bytes(self.source.read_bytes())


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
                                 finished_at, parser_version, ai_config_json, reuse_key, suggested_inputs_json FROM analysis WHERE id = %s""",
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
        "state": "REVIEW", "sql_null": False, "s": {"floorCount": {"value": 2, "evidenceText": "1F, 2F"}}}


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
    assert jobs.PARSER_VERSION.startswith("s2-attrib1 ")          # 레이어 요약에 블록 속성 값을 넣은 판(L1-ACCURACY)
    assert r["reuse_key"] == jobs.reuse_key(sha, jobs.PARSER_VERSION, {"pipingMode": "NEW_ROUTE", "layerRoles": layer_roles},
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
                         "holdCode": None, "model": "gpt-6-luna", "promptVersion": "l1-v3"})}
    assert row(raw, analysis)["ai_config_json"] == {"aiEnabled": True, "L1": {"model": "gpt-6-luna", "promptVersion": "l1-v3",
                                                                              "effort": "medium"}}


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
