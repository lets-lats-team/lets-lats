#!/bin/sh
# proxy 컨테이너가 시작할 때마다 인증서 유무를 보고 설정 하나를 conf.d/default.conf로 만든 뒤 Nginx 기본 진입점을 잇는다
set -eu

# 설정 파일에 그대로 들어가므로 도메인 문자만 받는다
case "${DOMAIN:-}" in
    '' | *[!a-z0-9.-]*)
        echo "select-conf: DOMAIN이 비었거나 영문 소문자, 숫자, 점, 하이픈 밖의 문자가 있다" >&2
        exit 1
        ;;
esac

live="/etc/letsencrypt/live/$DOMAIN"
# http는 인증서를 받기 전(경로가 아예 없음)에만 쓴다. 인증서가 깨졌을 때 평문 로그인으로 돌아가지 않게 시작을 멈춘다
if [ ! -e "$live" ] && [ ! -L "$live" ]; then
    mode=http
elif [ -f "$live/fullchain.pem" ] && [ -f "$live/privkey.pem" ]; then
    mode=https
else
    echo "select-conf: $live 가 있지만 fullchain.pem과 privkey.pem을 읽을 수 없다. 인증서를 다시 받거나 경로를 정리한다" >&2
    exit 1
fi

# 치환 대상을 DOMAIN으로 좁혀야 Nginx 변수($host, $scheme 등)가 지워지지 않는다
envsubst '${DOMAIN}' < "/etc/nginx/aws-templates/$mode.conf.template" > /etc/nginx/conf.d/default.conf
echo "select-conf: $mode 설정 사용 ($DOMAIN)"

exec /docker-entrypoint.sh "$@"
