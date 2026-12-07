# 워커 이미지. LibreDWG(dwg2dxf)는 Debian 패키지가 없어 빌드 단계에서 원본으로 만들고 실행 단계에는 결과만 복사한다
ARG PYTHON_IMAGE=python:3.12-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

FROM ${PYTHON_IMAGE} AS libredwg
# 원본은 GNU 배포본이다. 서명은 관리자 키로 확인했고 여기서는 그 파일의 SHA-256을 대조한다
ARG LIBREDWG_VERSION=0.15
ARG LIBREDWG_SHA256=0be320387464f1ef272cd0fdfe89ef3cebe2f9e01de53371a98e4baf6e7784ac
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential pkg-config curl ca-certificates xz-utils
WORKDIR /src
RUN curl -fsSLO "https://ftp.gnu.org/gnu/libredwg/libredwg-${LIBREDWG_VERSION}.tar.xz" \
 && echo "${LIBREDWG_SHA256}  libredwg-${LIBREDWG_VERSION}.tar.xz" | sha256sum -c - \
 && tar xf "libredwg-${LIBREDWG_VERSION}.tar.xz"
WORKDIR /src/libredwg-${LIBREDWG_VERSION}
RUN ./configure --prefix=/opt/libredwg --disable-bindings --disable-docs --disable-static
RUN make -j"$(nproc)"
RUN make install

FROM ghcr.io/astral-sh/uv:0.13.10@sha256:a3ea1357342c1a4bf9a0c53a3deb1b55379aefa037338d8113d5771efa01774f AS uv

FROM ${PYTHON_IMAGE}
# Python이 /usr/local에 있어 LibreDWG는 /opt에 따로 둔다
COPY --from=libredwg /opt/libredwg /opt/libredwg
RUN echo /opt/libredwg/lib > /etc/ld.so.conf.d/libredwg.conf && ldconfig
# 의존성은 잠금 파일 그대로 /opt/venv에 깔고 앱 코드는 그 뒤에 복사해 코드만 바뀌면 이 층을 다시 쓰지 않는다
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/worker
COPY pyproject.toml uv.lock ./
RUN UV_PROJECT_ENVIRONMENT=/opt/venv uv sync --frozen --no-dev --no-install-project
ENV PATH=/opt/venv/bin:/opt/libredwg/bin:$PATH
COPY . .
# 모델 카탈로그는 저장소 루트에 있어 이름 붙인 빌드 컨텍스트로 받는다
COPY --from=catalog . /app/catalog
# python -m worker는 /app을 기준으로 worker 패키지를 찾는다
WORKDIR /app
# 폴링이 성공할 때만 갱신하는 파일을 본다. 분석 1건이 변환 한도 300초와 AI 상한 480초를 다 써도 되게 840초를 허용한다
HEALTHCHECK --interval=5s --timeout=3s --retries=6   CMD python -c "import os, sys, time; sys.exit(time.time() - os.path.getmtime('/tmp/worker.alive') > 840)"
CMD ["python", "-m", "worker"]
