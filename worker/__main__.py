"""워커 실행 진입점: `python -m worker`. 분석 큐와 출력 큐를 1초마다 본다."""
import logging
import os
import time
from pathlib import Path

from .export.catalog import load_export_catalog
from .gateway.routing import key_problems
from .jobs import Db, Storage, run_once

# DB 폴링이 성공할 때만 갱신한다. healthcheck는 변환 한도 300초와 AI 상한 480초를 더한 것보다 조금 긴 840초 안에 갱신됐는지 본다
ALIVE = Path("/tmp/worker.alive")


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # SDK 디버그 환경 변수와 HTTP 클라이언트 INFO 로그는 요청 본문과 응답 상태 문구를 남긴다. SDK를 먼저 불러왔어도 수준이 같도록 직접 정한다
    os.environ.pop("ANTHROPIC_LOG", None)
    os.environ.pop("OPENAI_LOG", None)
    for name, level in (("httpx2", logging.WARNING), ("anthropic", logging.INFO), ("openai", logging.INFO)):
        logging.getLogger(name).setLevel(level)


def main() -> None:
    setup_logging()
    log = logging.getLogger("worker")
    for name, kind in key_problems():      # 키가 깨져 있어도 AI를 쓰지 않는 분석과 출력은 돌아야 하므로 멈추지 않는다
        log.error("%s 값 형식 문제(%s)로 AI 호출이 실패합니다", name, kind)
    try:
        load_export_catalog()       # 카탈로그가 깨졌으면 요청을 선점하기 전에 멈춘다
    except Exception:
        log.exception("출력 카탈로그를 읽지 못해 워커를 시작하지 않음")
        raise
    storage = Storage()
    db = None
    while True:
        try:
            db = db or Db(os.environ.get("DATABASE_URL", ""))
            worked = run_once(db, storage)
            ALIVE.touch()
            if not worked:
                time.sleep(1)
        except Exception:  # noqa: BLE001 - DB가 끊기면 다시 연결하고 계속 돈다
            log.exception("큐 확인 실패, 5초 뒤 다시 연결")
            db = None
            time.sleep(5)


if __name__ == "__main__":
    main()
