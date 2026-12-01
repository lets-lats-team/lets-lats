"""분석 큐와 출력 큐에서 작업 한 건을 집어 처리한다 (MS 골격, 개발 계획 v1.0 PR 6B).

shortcut: 선점은 폴링과 FOR UPDATE SKIP LOCKED뿐이다. lease, 실행 번호 조건부 저장, 시도 소진 정리는 PR 10, 15에서 넣는다.
"""
import hashlib
import json
import logging
import os
import tempfile
from pathlib import Path

import ezdxf

from .cad import layer_summary, to_dxf
from .errors import JobError
from .export import skeleton
from .export.shd_archive import read_shd, write_shd
from .export.shd_tree import build_tree

log = logging.getLogger("worker")

PARSER_VERSION = f"skeleton-s2 ezdxf {ezdxf.__version__}"
MODULE_VERSION = "skeleton-s8 1"


def render_export(snapshot: dict) -> bytes:
    """스냅샷 → `.shd`. 같은 규칙으로 다시 읽지 못하면 출력하지 않는다(T13 워커 부분)."""
    data = write_shd(build_tree(snapshot))
    try:
        read_shd(data)
    except ValueError as e:
        raise JobError("SHD_READBACK_MISMATCH", str(e)) from None
    return data


def handle_analysis(db, storage, job: dict) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        # 원본 이름(한글, 공백)은 변환 도구에 넘기지 않는다
        src = Path(tmp) / ("input" + Path(job["object_key"]).suffix.lower())
        storage.download(job["object_key"], src)
        layers = layer_summary(to_dxf(src, Path(tmp)))
    db.finish_analysis(job["id"], layers, skeleton.SYSTEM_KEY, skeleton.SNAPSHOT, PARSER_VERSION)


def handle_export(db, storage, job: dict) -> None:
    data = render_export(job["snapshot_json"])
    key = f"exports/{job['id']}.shd"
    storage.upload(key, data)
    db.finish_export(job["id"], key, hashlib.sha256(data).hexdigest(), MODULE_VERSION)


def run_once(db, storage) -> bool:
    """두 큐에서 각각 최대 한 건씩 처리하고 작업이 있었으면 True. 분석이 몰려도 출력이 밀리지 않는다.

    처리 중 예외는 그 작업만 FAILED로 끝내고 다음 작업은 계속 돈다.
    shortcut: 선점 커밋 뒤 DB 연결이 끊기면 fail도 실패해 그 행은 RUNNING에 남는다. lease 만료 회수(PR 10, 15)가 거둔다
    """
    worked = False
    for table, claim, handle in (("analysis", db.claim_analysis, handle_analysis),
                                 ("export_run", db.claim_export, handle_export)):
        job = claim()
        if job is None:
            continue
        worked = True
        try:
            handle(db, storage, job)
            log.info("%s %s 끝", table, job["id"])
        except Exception as e:  # noqa: BLE001 - 어떤 실패든 행을 RUNNING에 남기지 않는다
            code = e.code if isinstance(e, JobError) else "WORKER_ERROR"
            log.exception("%s %s 실패 (%s)", table, job["id"], code)
            db.fail(table, job["id"], code)
    return worked


class Db:
    """psycopg 연결 하나. 선점은 바로 커밋해 잠금을 오래 잡지 않는다.

    접속 문자열이 비어 있으면 libpq가 PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD를 읽는다."""

    def __init__(self, conninfo: str = ""):
        import psycopg
        from psycopg.rows import dict_row
        self.conn = psycopg.connect(conninfo, row_factory=dict_row)

    def _claim(self, sql: str) -> dict | None:
        with self.conn.transaction():
            return self.conn.execute(sql).fetchone()

    def claim_analysis(self) -> dict | None:
        return self._claim("""
            UPDATE analysis a SET state = 'RUNNING', attempt_no = attempt_no + 1, started_at = now()
            WHERE a.id = (SELECT id FROM analysis WHERE state = 'QUEUED' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING a.id, (SELECT d.object_key FROM document d WHERE d.id = a.drawing_id) AS object_key""")

    def claim_export(self) -> dict | None:
        return self._claim("""
            UPDATE export_run SET state = 'RUNNING', attempt_no = attempt_no + 1, started_at = now()
            WHERE id = (SELECT id FROM export_run WHERE state = 'QUEUED' ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1)
            RETURNING id, snapshot_json""")

    def finish_analysis(self, analysis_id, layers, system_key, snapshot, parser_version) -> None:
        with self.conn.transaction():
            with self.conn.cursor() as cur:
                cur.executemany("""
                    INSERT INTO drawing_layer (analysis_id, layer_name, entity_counts, text_samples)
                    VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                    [(analysis_id, l["name"], json.dumps(l["entityCounts"]), json.dumps(l["textSamples"], ensure_ascii=False))
                     for l in layers])
            self.conn.execute("""
                INSERT INTO system_graph (id, analysis_id, system_key, graph_json)
                VALUES (gen_random_uuid(), %s, %s, %s) ON CONFLICT DO NOTHING""",
                (analysis_id, system_key, json.dumps(snapshot, ensure_ascii=False)))
            self.conn.execute("""
                UPDATE analysis SET state = 'REVIEW', stage = 'LAYER_ROLES', parser_version = %s, finished_at = now()
                WHERE id = %s""", (parser_version, analysis_id))

    def finish_export(self, export_id, object_key, sha256, module_version) -> None:
        with self.conn.transaction():
            self.conn.execute("""
                UPDATE export_run SET state = 'READY', object_key = %s, checksum_sha256 = %s, module_version = %s,
                       finished_at = now() WHERE id = %s""", (object_key, sha256, module_version, export_id))

    def fail(self, table: str, job_id, code: str) -> None:
        assert table in ("analysis", "export_run")
        self.conn.rollback()        # 실패한 트랜잭션에 이어 쓰지 않는다
        with self.conn.transaction():
            self.conn.execute(f"UPDATE {table} SET state = 'FAILED', error_code = %s, finished_at = now() WHERE id = %s",
                              (code, job_id))


class Storage:
    """S3. 로컬 MinIO는 컨테이너 안 주소(S3_ENDPOINT)와 path-style, AWS는 주소와 키를 비워 EC2 역할을 쓴다."""

    def __init__(self):
        import boto3
        from botocore.config import Config
        endpoint = os.environ.get("S3_ENDPOINT") or None
        key, secret = os.environ.get("S3_ACCESS_KEY"), os.environ.get("S3_SECRET_KEY")
        self.bucket = os.environ["S3_BUCKET"]
        self.client = boto3.client(
            "s3", endpoint_url=endpoint, region_name=os.environ.get("S3_REGION") or None,
            aws_access_key_id=key or None, aws_secret_access_key=secret or None,
            config=Config(s3={"addressing_style": "path"}) if endpoint else None)

    def download(self, key: str, path: Path) -> None:
        self.client.download_file(self.bucket, key, str(path))

    def upload(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType="application/octet-stream")
