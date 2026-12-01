# 웹 이미지. 실제 API 모드로 빌드하고 Nginx가 정적 파일과 /api/ 프록시를 맡아 같은 출처로 묶는다
FROM node:24.11-alpine@sha256:682368d8253e0c3364b803956085c456a612d738bd635926d73fa24db3ce53d7 AS build
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
# API 주소를 비우면 같은 출처의 /api/로 부른다
ARG VITE_SESSION_AUTH=false
ENV VITE_API_MODE=real VITE_API_BASE_URL= VITE_SESSION_AUTH=$VITE_SESSION_AUTH
RUN npm run build

FROM nginx:1.30.0-alpine@sha256:0272e4604ed93c1792f03695a033a6e8546840f86e0de20a884bb17d2c924883
COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
HEALTHCHECK --interval=5s --timeout=3s --retries=12 CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1/"]
