"""워커 실행 진입점: `python -m worker`. 분석 큐와 출력 큐를 1초마다 본다."""
import logging
import os
import time
from pathlib import Path

from .jobs import Db, Storage, run_once

# DB 폴링이 성공할 때만 갱신한다. healthcheck는 변환 한도 300초와 AI 상한 480초를 더한 것보다 조금 긴 840초 안에 갱신됐는지 본다
ALIVE = Path("/tmp/worker.alive")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    log = logging.getLogger("worker")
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
