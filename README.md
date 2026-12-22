<div align="center">
  <h1>Let's LATS</h1>
  <p><strong>도면에서 LATS까지, 설계의 흐름을 연결하다.</strong></p>
  <p>CAD 도면의 냉매 배관과 장비를 판독하고 담당자의 검토를 거쳐 LATS 설계 초안을 만드는 공조 설계 지원 AI 서비스</p>
  <p>LG AX SCHOOL | TEAM 03</p>
  <a href="https://letslats.lat/"><img src="https://img.shields.io/badge/Live%20Service-LET%27S%20LATS-B0003F?style=flat-square" alt="운영 사이트"></a>
  <a href="https://github.com/lets-lats-team/lets-lats/actions/workflows/ci.yml"><img src="https://github.com/lets-lats-team/lets-lats/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <br>
  <img src="https://img.shields.io/badge/React-18-61DAFB?style=flat-square&logo=react&logoColor=black" alt="React 18">
  <img src="https://img.shields.io/badge/Spring%20Boot-4.2-6DB33F?style=flat-square&logo=springboot&logoColor=white" alt="Spring Boot 4.2">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL 17">
  <img src="https://img.shields.io/badge/Flutter-Android-02569B?style=flat-square&logo=flutter&logoColor=white" alt="Flutter Android">
  <img src="https://img.shields.io/badge/AWS-EC2%20%2B%20S3-FF9900?style=flat-square" alt="AWS EC2 and S3">
  <p><a href="https://letslats.lat/"><strong>서비스 바로가기</strong></a> | <a href="#주요-기능">주요 기능</a> | <a href="#시스템-구조">시스템 구조</a> | <a href="#검증-결과">검증 결과</a> | <a href="#로컬-실행">로컬 실행</a></p>
</div>

![Let's LATS 서비스 첫 화면](images/readme/overview.png)

<p align="center"><sub>서비스 첫 화면의 공조 계통 개념 시각화</sub></p>

## 프로젝트 소개

냉난방 설비를 설계할 때 담당자는 CAD 도면에 있는 실내기, 실외기, 분기와 배관 길이를 확인하고 LATS HVAC에 다시 입력합니다. 여러 층에 걸친 냉매 배관과 계통을 하나씩 대조해야 하므로 설계 검토에도 시간이 필요합니다.

Let's LATS는 도면의 구조를 읽고 계통 초안과 원본 근거를 함께 제공합니다. 담당자는 연결이 불분명한 구간과 검토가 필요한 값을 확인한 뒤 계통별 SHD 파일을 내려받아 LATS에서 검증합니다.

| 항목 | 지원 범위 |
| --- | --- |
| 입력 | DWG/DXF 설비 도면(50 MiB 이하), 선택 문서(내역서, 시방서, 공고문) |
| 판독 | 레이어 역할, 장비, 냉매 배관, 분기, 층 정보와 배관 길이 |
| 검토 | 도면 원본 위치, 판독값과 채택값, 장비 모델, 수정 이력, 문서 대조 |
| 출력 | Windows 북미판 LATS HVAC 1.9.14.0용 계통별 SHD 초안 및 확정 결과 |
| 이용 환경 | PC 웹, 모바일 웹, Flutter Android 앱 |

## 이용 흐름

```mermaid
flowchart LR
    A["1. 도면 등록"] --> B["2. AI 판독 및 레이어 확인"]
    B --> C["3. 계통 구성과 배관 잇기"]
    C --> D["4. 원본 근거 검토 및 값 확정"]
    D --> E["5. SHD 다운로드"]
    E --> F["6. LATS 실물 검증"]
    C -. "연결 수정 후 재분석" .-> B
```

## 주요 기능

> 아래 제품 화면은 2026년 12월 22일 기준 main에서 가상 교육용 도면을 사용해 촬영했습니다.

### 1. 도면 판독과 원본 근거 검토

![도면과 계통별 원본 근거 검토 화면](images/readme/review.png)

- DWG를 DXF로 변환하고 도면 개체와 레이어를 판독합니다. AI가 제안한 레이어 역할은 담당자가 확인합니다.
- 계통과 구간별로 평면 길이, 고저차, 관경, 원본 레이어와 개체 위치를 확인합니다.
- 장비 모델과 배관 문구가 불명확하면 모델 후보를 확인하며 필수 값의 누락을 검토 대상으로 남깁니다.

### 2. 층별 배관 연결과 계통 구성

![다크 모드 배관 잇기 화면](images/readme/connection.png)

- 배관 계통도와 평면도 근거가 일치하면 자동으로 연결합니다. 근거가 불충분한 배관은 추천 또는 직접 지정으로 검토합니다.
- 선택한 배관 끝과 연결 가능한 상대를 화면에서 확인합니다. 층 차이를 입력하고 지정한 연결을 적용해 다시 분석합니다.
- 좌우 패널을 접어 도면 영역을 넓힐 수 있으며 확대 및 이동과 라이트 모드, 다크 모드를 지원합니다.

### 3. SHD 출력과 작업 완료

![계통별 SHD 출력과 다운로드 확인 화면](images/readme/export.png)

- 확정한 계통의 장비와 배관 값으로 SHD 파일을 생성합니다. 출력 파일을 다시 읽어 구조와 값을 검사합니다.
- 필수 검토 항목이 남은 계통은 명시적으로 초안 출력에 동의한 뒤 파일을 만들 수 있습니다.
- 최신 도면 및 검토 버전의 완료 대상 계통이 모두 SHD 다운로드로 확인되면 작업을 완료 처리합니다. 장비가 없는 독립 배관 조각은 그 대상에서 제외합니다. 값이 변경된 계통은 다시 다운로드해야 합니다. 다운로드 확인 기록은 HTTPS 웹에서 지원합니다.

### 4. 모바일 이용

<table>
  <tr>
    <td width="32%" align="center"><img src="images/readme/mobile.png" width="300" alt="모바일 도면 검토 화면"></td>
    <td valign="middle">
      <strong>PC에서 시작한 작업을 모바일에서도 검토</strong><br><br>
      반응형 웹과 Android WebView 앱으로 도면을 확대하거나 이동하고 검토 내용을 확인할 수 있습니다. 같은 서버와 사용자 계정을 이용하며 도면 등록부터 산출물 요청까지 지원합니다. 앱에서 파일을 직접 받은 경우 완료 기록을 남기려면 HTTPS 웹 브라우저에서 다시 내려받습니다.
    </td>
  </tr>
</table>

## 시스템 구조

```mermaid
flowchart LR
    U["PC 웹 / 모바일 웹<br/>Flutter Android"] <-->|HTTPS| P
    subgraph AWS["AWS EC2 (Docker Compose)"]
        direction TB
        P["Nginx proxy<br/>TLS / 요청 분배"]
        W["Nginx web<br/>React SPA"]
        A["Spring Boot API<br/>인증 / 검토 / 요청"]
        D[("PostgreSQL<br/>데이터 / 작업 큐")]
        K["Python worker<br/>판독 / 계통 / SHD"]
        P -->|웹| W
        P -->|API| A
        A <--> D
        D <--> K
    end
    S[("Amazon S3<br/>원본 도면 / 산출물")]
    AI["OpenAI GPT-6 Luna<br/>Anthropic Claude Haiku 5.5"]
    U -. "서명 URL 업로드" .-> S
    S -. "서명 URL 직접 다운로드" .-> U
    A <-->|파일 확인 / 다운로드 / 삭제| S
    K <--> S
    K <-->|판독 요약 / 응답| AI
    U -->|"SHD 다운로드 후 가져오기"| L["Windows LATS HVAC<br/>실물 검증"]
    classDef app fill:#F8E9EE,stroke:#B0003F,color:#660027
    class U,W,A,K app
```

운영 환경은 AWS EC2 한 대에서 PostgreSQL, API, 워커, 웹, 프록시의 다섯 서비스를 Docker Compose로 실행합니다. 원본과 산출물은 Amazon S3에 보관합니다. Nginx가 HTTPS 요청을 받아 정적 웹과 API로 나눕니다. GitHub Actions에서 변경을 검증한 뒤 운영 서버에서 배포합니다.

- **비동기 작업 큐**
  오래 걸리는 도면 판독과 SHD 출력을 PostgreSQL 작업 행으로 전달합니다. 워커는 행 잠금으로 중복 획득을 막으며 실행권 만료와 재시도 횟수를 관리합니다.
- **AI와 도면 계산**
  AI는 레이어 역할, 장비 형식과 문구 분류를 지원합니다. 실제 배관 연결, 길이, 출력 데이터는 CAD 좌표와 확정된 입력으로 계산합니다.
- **파일과 권한**
  세션 인증과 작업별 접근 검사를 사용합니다. 업로드는 서명 URL을 통해 S3에 전송하며 브라우저에서 파일 해시와 다운로드 확인 기록을 대조합니다. 도면 파일 자체는 외부 AI에 보내지 않습니다.

## 기술 스택

| 영역 | 기술 | 적용 목적 |
| --- | --- | --- |
| Frontend | React 18, TypeScript, Vite, TanStack Query, Zustand | 계통 및 도면 뷰어, 검토 상태, 반응형 화면 |
| Mobile | Flutter, Dart, WebView | Android 앱에서 웹 서비스 이용 |
| Backend | Java 25, Spring Boot 4.2, Spring Security, Spring Session | 인증, 권한 및 REST API |
| Database | PostgreSQL 17.12, Flyway | 검토 데이터, 작업 큐, 스키마 이력 |
| CAD / Worker | Python 3.12, uv, LibreDWG, ezdxf | DWG 변환, DXF 개체 분석, 배관 그래프, SHD 생성 |
| AI | OpenAI GPT-6 Luna, Anthropic Claude Haiku 5.5 | 레이어와 장비 및 문서의 판독 보조 |
| Infra | AWS EC2, S3, Docker Compose, Nginx, Let's Encrypt | 서비스 배포, 파일 저장, HTTPS |
| Testing / CI | JUnit, pytest, Playwright, Flutter test, GitHub Actions | API 계약, 워커, PC 및 모바일 화면, 앱 검증 |

## 검증 결과

### 실제 도면 한 장의 AI API 비용 및 SHD 생성

2026년 12월 22일 실제 도면 3장을 제품 워커로 시험했습니다. 각 도면에서 최초 판독과 역할 확정 뒤 판독을 한 번씩 실행했으며 공급사가 반환한 사용량을 기록했습니다.

| 도면 | DXF 크기 | AI 호출 | AI 비용(USD) | SHD 초안 생성 |
| --- | ---: | ---: | ---: | ---: |
| A | 49.93 MiB | 5회 | $0.0051437 | 4/4계통 |
| B | 48.99 MiB | 2회 | $0.0036076 | 7/8계통 |
| C | 17.85 MiB | 3회 | $0.0048289 | 0/19계통 |
| 합계 | | 10회 | $0.0135802 | 11/31계통 |

**도면 A**에는 실내기 30대와 실외기 4대가 있습니다. AI 입력 17,482토큰과 출력 6,791토큰을 사용했으며 4개 계통의 SHD 초안 생성 및 역읽기 검사를 마쳤습니다. 1달러당 1,400원으로 환산한 AI 비용은 약 **7.20원**입니다. 도면 B의 1계통은 출력 조건을 충족하지 못했고 도면 C의 19계통은 지원 모델이 없어 보류했습니다.

비용은 문서 미첨부, AI 조사 기능 꺼짐, 기존 확정 입력 재사용 조건에서 로컬 제품 워커를 실행해 측정했습니다. 11개 초안 파일의 형식 검사와 역읽기를 완료했습니다. 이 비용 시험의 범위는 SHD 생성까지이며 운영 다운로드와 Windows LATS 실물 검증은 별도 시험으로 다룹니다.

공급사의 표준 요금으로 환산했으므로 실제 청구 금액은 캐시 할인과 결제 환율 등에 따라 달라질 수 있습니다. 인프라 비용과 세금도 별도입니다. 장비 형식 및 첨부 문서 처리와 재분석 시 호출량이 늘어날 수 있습니다. 분석 한 건당 AI 예산 설정은 150회, 480초, 1달러이며 SHD 생성 자체에는 AI 호출이 없습니다. [OpenAI 모델 요금](https://developers.openai.com/api/docs/models/gpt-6-luna) | [Anthropic 모델 요금](https://platform.claude.com/docs/en/models/haiku-5-5/overview)

### 운영 사이트 다운로드 검증

2026년 12월 22일 운영 사이트의 다운로드 확인 기능을 실제 도면을 등록한 작업 3개에서 시험했습니다. 15개의 SHD 초안 파일과 재다운로드 1회에서 SHA-256 해시가 모두 일치했습니다. 4계통 전부를 내려받은 작업 2개는 완료로 표시됐고 8계통 중 7계통을 내려받은 작업 1개는 확인 필요 상태로 표시됐습니다.

### LATS 실물 검증

<p align="center">
  <img src="images/readme/lats-check.png" alt="Windows LATS HVAC에서 생성한 SHD를 열고 System Check를 실행한 화면" width="850">
</p>

2026년 12월 5일 Windows PC에서 합성 계통 SHD를 LATS HVAC에 가져와 System Check를 실행했습니다. 오류 0건과 용량 조합비 경고 1건을 확인했습니다. LATS에서 SHDX로 다시 내보낸 파일은 장비 모델, 연결, 실측 길이와 엘보 수를 대조하는 데 사용했습니다.

제품에서 생성한 SHD는 설계 초안으로 활용합니다. 실제 설계에서는 대상 LATS 버전의 System Check와 최종 설계값 확인이 필요합니다. 국내판 LATS 호환성과 실무 작업 시간 절감률은 추가 검증 대상입니다.

## 저장소 구성

| 경로 | 역할 |
| --- | --- |
| [`web/`](web/) | React 웹, 사용자 검토 화면과 Playwright 시험 |
| [`app/`](app/) | Flutter Android 앱 |
| [`api/`](api/) | Spring Boot API, 인증, 파일과 프로젝트 관리, DB 마이그레이션 |
| [`worker/`](worker/) | 작업 큐, CAD 분석, AI 역할, SHD 출력과 시험 |
| [`catalog/`](catalog/) | 지원 대상 LATS 장비 모델 카탈로그 |
| [`deploy/`](deploy/) | 로컬 및 AWS Compose, Nginx, DB 백업 |
| [`eval/`](eval/) | AI 판독 평가 |
| [`.github/workflows/ci.yml`](.github/workflows/ci.yml) | 자동 빌드와 테스트 |
| [`api/openapi.json`](api/openapi.json) | API 계약 |

## 로컬 실행

Docker와 Docker Compose가 필요합니다. 저장소를 내려받은 뒤 루트 디렉터리에서 실행합니다. [환경 변수 예시](.env.example)를 복사한 환경 변수 파일에 DB, MinIO, 버킷, 가입 코드와 사용할 AI API 키를 설정합니다. 파일 이름은 `.env`입니다.

```powershell
git clone https://github.com/lets-lats-team/lets-lats.git
cd lets-lats
```

```bash
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build --wait
docker compose --env-file .env -f deploy/docker-compose.yml ps
```

| 서비스 | 접속 주소 |
| --- | --- |
| 웹 및 API | http://localhost:8080 |
| PostgreSQL | 127.0.0.1:5432 |
| MinIO API | http://127.0.0.1:9000 |
| MinIO 콘솔 | http://127.0.0.1:9001 |

AI 판독 및 교차 검증에는 OpenAI와 Anthropic API 키를 설정합니다. 해당 키가 비어 있으면 관련 AI 판독 후보가 나오지 않습니다. 가입 코드는 16자 이상으로 설정해야 회원가입할 수 있습니다. 실제 환경 변수 파일은 공개 저장소에 올리지 않습니다.

서비스를 종료할 때는 다음 명령으로 데이터 볼륨을 유지합니다.

```bash
docker compose --env-file .env -f deploy/docker-compose.yml down
```

### Android 앱 빌드

Flutter SDK와 Android SDK가 설치된 PC에서 운영 웹 주소를 포함한 APK를 만듭니다. CI의 앱 검증 환경은 Flutter 3.47.9 및 Java 17입니다.

```powershell
cd app
flutter pub get
flutter build apk --release --dart-define=WEB_URL=https://letslats.lat/
```

생성 위치는 `app/build/app/outputs/flutter-apk/app-release.apk`입니다.

## AWS 배포

EC2에 Docker Compose를 설치하고 IAM 역할, S3 버킷 및 CORS, 도메인, TLS 인증서와 운영 환경 변수를 설정합니다. 현재 Compose의 S3 리전은 ap-northeast-2(서울)입니다. DB 백업은 호스트 cron에 [백업 스크립트](deploy/backup.sh)를 등록하며 인증서 갱신은 별도로 관리합니다. 상세 설정과 최초 인증서 발급 절차는 [AWS Compose 파일](deploy/docker-compose.aws.yml)에서 확인할 수 있습니다.

최신 코드가 준비된 서버의 저장소 루트에서 실행합니다.

```bash
docker compose --env-file .env -f deploy/docker-compose.aws.yml up -d --build
docker compose --env-file .env -f deploy/docker-compose.aws.yml restart proxy
docker compose --env-file .env -f deploy/docker-compose.aws.yml ps
```

운영 환경 변수를 바꾼 경우에는 위의 Compose 파일을 지정하고 `up -d --force-recreate <서비스명>`으로 해당 서비스를 재생성합니다. 배포 후 [운영 사이트](https://letslats.lat/)에서 로그인, 도면 등록, 계통 검토와 SHD 다운로드를 확인합니다.

## 자동 검증

[GitHub Actions](.github/workflows/ci.yml)는 PR과 main 변경에서 API 계약, Java 테스트, 웹 빌드, Playwright, Flutter 분석 및 테스트, Python 워커 테스트와 이미지 빌드를 수행합니다.

<details>
<summary>개발 환경에서 직접 시험하기</summary>

각 디렉터리에서 시험합니다.

**API** (Windows PowerShell, Java 25와 실행 중인 Docker)

```powershell
cd api
.\gradlew.bat test --console=plain --no-daemon
```

**워커** (Python 3.12, uv)

```bash
cd worker
uv sync --frozen
uv run --frozen pytest
```

**웹** (Node.js 24)

```bash
cd web
npm ci
npm run build
npx playwright install chromium
npm run test:e2e -- --workers=2
```

**앱** (Flutter SDK)

```bash
cd app
flutter pub get
flutter analyze
flutter test
```

</details>
