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

FROM ${PYTHON_IMAGE}
# Python이 /usr/local에 있어 LibreDWG는 /opt에 따로 둔다
COPY --from=libredwg /opt/libredwg /opt/libredwg
RUN echo /opt/libredwg/lib > /etc/ld.so.conf.d/libredwg.conf && ldconfig
ENV PATH=/opt/libredwg/bin:$PATH
CMD ["dwg2dxf", "--version"]
