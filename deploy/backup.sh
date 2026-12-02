#!/usr/bin/env bash
# DB를 하루 한 번 S3에 백업한다(D-043, D-051). EC2 호스트에서 root로 실행한다
# 순서: db 컨테이너의 pg_dump → 덤프 전체 읽기 검사 → S3 backups/에 업로드와 크기 확인 → 72시간 넘은 호스트 파일 정리
# 세션 두 테이블은 구조만 남긴다. 세션 ID가 백업 파일로 새지 않고 복구하면 모두 다시 로그인한다
#
# cron(/etc/cron.d/latser-backup, EC2 시간대 UTC 기준 한국 03:30):
#   SHELL=/bin/bash
#   PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
#   30 18 * * * root /bin/bash /opt/lets-lats/deploy/backup.sh >> /var/log/latser-backup.log 2>&1
#
# 바꿀 수 있는 값: COMPOSE_FILE, COMPOSE_ENV_FILES, COMPOSE_PROJECT_NAME(Compose 자체 변수), BACKUP_DIR
#
# 복구(저장소 루트에서). 대상은 맨 앞에서 한 번 정하고 모든 단계가 같은 값을 쓴다:
#   export COMPOSE_FILE=deploy/docker-compose.aws.yml COMPOSE_ENV_FILES=.env
#   1. bash deploy/backup.sh    지금 상태를 먼저 백업한다
#   2. docker compose stop api worker
#   3. docker compose run --rm -T --no-deps --entrypoint sh s3cli -c 'aws s3 cp "s3://$S3_BUCKET/backups/$1" -' sh <이름> > /var/backups/latser/restore.dump
#   4. 덤프를 SQL로 끝까지 바꾼 뒤에만 스키마 비우기와 복원을 한 트랜잭션으로 한다. 실패하면 지금 DB가 그대로 남는다
#      docker compose exec -T db sh -c 'pg_restore --no-owner --no-privileges -f /tmp/restore.sql && psql -1 -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" -f /tmp/restore.sql; rc=$?; rm -f /tmp/restore.sql; exit $rc' < /var/backups/latser/restore.dump
#   5. 4가 종료 코드 0일 때만 docker compose start api worker. 뒤에 api healthy와 app_user, project 행 수를 확인한다
#   백업 뒤에 올린 S3 파일은 복구한 DB에 행이 없다(시연 기간에는 앱이 S3 객체를 지우지 않는다)
set -euo pipefail
umask 077

cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")/.."
export COMPOSE_FILE="${COMPOSE_FILE:-deploy/docker-compose.aws.yml}"
export COMPOSE_ENV_FILES="${COMPOSE_ENV_FILES:-.env}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/latser}"

log() { echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) backup: $*"; }

# 실패나 중단으로 끝나도 검사하지 않은 덤프를 남기지 않는다. part는 잠금을 얻은 뒤에만 정한다
part=""
trap 'rc=$?; [ -z "${part:-}" ] || rm -f "$part"; [ "$rc" -eq 0 ] || log "실패(종료 코드 $rc)"' EXIT
trap 'exit 1' INT TERM

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
# 상대 경로를 run -v에 주면 이름 있는 볼륨으로 읽히므로 절대 경로로 바꾼다
BACKUP_DIR="$(cd "$BACKUP_DIR" && pwd -P)"
exec 9>"$BACKUP_DIR/.lock"
if ! flock -n 9; then
    log "다른 백업이 돌고 있다"
    exit 1
fi
# 잠금 뒤에 이름을 정해야 같은 초에 시작한 다른 실행이 이 파일을 지우지 않는다
name="latser-$(date -u +%Y%m%dT%H%M%SZ).dump"
part="$BACKUP_DIR/$name.part"

log "1/4 덤프 시작 ($name)"
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB" --exclude-table-data=public.spring_session --exclude-table-data=public.spring_session_attributes' > "$part"
log "1/4 덤프 끝 ($(stat -c %s "$part") 바이트)"

log "2/4 검사 시작"
# 목차만 읽는 --list는 뒤가 잘린 파일도 통과하므로 데이터까지 모두 읽어 본다
docker compose exec -T db pg_restore -f /dev/null < "$part"
# grep -q로 파이프를 일찍 닫으면 pipefail에서 실패로 보이므로 목차를 먼저 받는다
toc="$(docker compose exec -T db pg_restore --list < "$part")"
# 목차 줄은 "번호; 0 OID TABLE DATA 스키마 이름 소유자"다. 이름을 칸 단위로 정확히 맞춘다
for table in flyway_schema_history app_user project; do
    if ! awk -v t="$table" '$4 == "TABLE" && $5 == "DATA" && $6 == "public" && $7 == t { found = 1 } END { exit !found }' <<< "$toc"; then
        log "덤프에 public.$table 데이터가 없다"
        exit 1
    fi
done
mv "$part" "$BACKUP_DIR/$name"
size="$(stat -c %s "$BACKUP_DIR/$name")"
log "2/4 검사 끝"

log "3/4 업로드 시작 (backups/$name)"
# 버킷 이름은 Compose가 .env에서 s3cli 환경 변수로 채우므로 컨테이너 안에서 펼친다
remote="$(docker compose run --rm -T --no-deps --quiet-pull --entrypoint sh -v "$BACKUP_DIR:/backup:ro" s3cli -c \
    'aws s3 cp --only-show-errors "/backup/$1" "s3://$S3_BUCKET/backups/$1" && aws s3api head-object --bucket "$S3_BUCKET" --key "backups/$1" --query ContentLength --output text' \
    sh "$name")"
remote="${remote//[$'\r\n ']/}"
if [ "$remote" != "$size" ]; then
    log "S3 크기가 다르다(호스트 $size, S3 $remote)"
    exit 1
fi
log "3/4 업로드 끝 ($size 바이트)"

log "4/4 정리 시작(72시간 넘은 호스트 파일)"
find "$BACKUP_DIR" -maxdepth 1 -type f -name 'latser-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z.dump' -mmin +4320 -print -delete | sed 's/^/  지움: /'
log "4/4 정리 끝"
log "완료"
