# Fintech Sandbox · 핀테크

SWAI 비즈니스 수업 프로젝트입니다. 공부하거나 일하는 개인 투자자가 관심 종목에 매수·매도 조건을 정해 두고, 조건을 새로 충족했을 때 알림을 받는 웹 앱입니다. 실제 주문은 실행하지 않습니다.

- 서비스: https://p01--fintech-sandbox--ysy2tnzg7v7f.code.run/
- 현재 실행·배포 브랜치: **classroom-live-kis** (이름은 개발 이력이며 현재 기본 시세 공급처는 Yahoo입니다.)
- 저장소: https://github.com/jd6fcmyzdb-cmd/fintech-sandbox-beta/tree/classroom-live-kis
- 이 저장소는 비공개입니다. 평가자에게 저장소 접근 권한을 먼저 제공해야 합니다. 기본 main 브랜치 대신 위 브랜치를 사용하세요.
- 아래 설명은 2026-12-07 현재 구현 기준입니다. 이전 50종목·10분 갱신 구성과 개발 경과는 [개발 이력](docs/development-history-2026-12-07.md)에 보존했습니다.

## 평가자용 빠른 실행

**로컬 실행에는 증권사 키, Gemini 키, PostgreSQL 연결 정보가 필요하지 않습니다.** Python 3.13과 Git을 준비하세요. 시세 조회 및 최초 패키지 설치에는 인터넷 연결이 필요합니다. 기본 로컬 저장소는 SQLite입니다.

### Windows PowerShell

```powershell
git clone --branch classroom-live-kis --single-branch https://github.com/jd6fcmyzdb-cmd/fintech-sandbox-beta.git
cd fintech-sandbox-beta
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app/server.py
```

브라우저에서 **http://127.0.0.1:8771/** 을 여세요. PowerShell 가상환경 활성화나 실행 정책 변경은 필요하지 않습니다. 기존 터미널에 PORT, DATABASE_URL 또는 SANDBOX_HOSTED 등 배포용 환경변수가 설정돼 있다면 아래 기본 로컬 구성과 다르게 동작할 수 있으므로, 해당 값이 없는 개발 환경에서 실행하세요.

### macOS / Linux

```bash
git clone --branch classroom-live-kis --single-branch https://github.com/jd6fcmyzdb-cmd/fintech-sandbox-beta.git
cd fintech-sandbox-beta
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app/server.py
```

서버를 종료하려면 실행 중인 터미널에서 Ctrl+C를 누르세요. 두 환경 모두 동일한 http://127.0.0.1:8771/ 주소를 사용합니다. 별도 Node 빌드 과정은 없습니다. Node.js는 프론트엔드 자동 검사를 실행할 때만 필요합니다.

### 첫 사용 및 평가 순서

1. 아이디(영문·숫자·밑줄 3~24자), 비밀번호(8~128자)를 입력하고 **회원가입**을 누르세요. 가입 직후 로그인됩니다. 기존 사용자의 아이디·비밀번호를 제출물에 공개하지 않습니다.
2. **포트폴리오 → 지원 종목에서 선택**을 열어 삼성전자 등 종목을 등록하세요. 이름·별칭·코드 검색과 국내/미국 필터, 복수 선택을 지원합니다. 기존 종목은 등록됨으로 표시됩니다.
3. 또는 계좌번호·이름 등 개인정보가 없는 PNG/JPG(8MB 이하)를 선택해 **캡처에서 종목 읽기**를 실행하세요. 브라우저 Tesseract.js가 지원 종목명만 추출하며, 확인 후 저장합니다. 일부 종목이 빠지면 **빠진 종목 추가**에서 보완하세요. 다른 사진을 선택하면 이전 인식 결과는 초기화합니다. 금액·수량·평단은 포트폴리오에 저장하지 않습니다.
4. **알림 규칙 → 새 룰 등록**에서 종목 → 매수/매도/둘 다 → 예시 또는 직접 만들기 → 지표 조절 → 최종 확인 순서로 진행하세요. 체크한 지표의 슬라이더만 표시됩니다. 복수 종목에는 공통 지표를 적용하며, 평단가 기반 조건은 단일 종목에서만 사용합니다.
5. 등록 전 **팩맨으로 현재 조건 테스트**를 실행할 수 있습니다. 저장된 최근 1년 일봉에서 과거 신호를 확인한 뒤, 같은 초안으로 돌아와 조건을 수정할 수 있습니다. 초안 테스트는 룰·매매 기록을 생성하지 않습니다.
6. **룰 등록하기**로 실제 감시를 시작하세요. 매수·매도 중 한쪽만 설정해도 알림을 받을 수 있습니다. 양쪽을 모두 설정한 룰은 원본을 유지하면서 가상 매매 시뮬레이터로 복사할 수 있습니다.
7. 등록 카드의 **과거 1년 알림 확인하기**에서 과거 신호를 재생할 수 있습니다. 룰 등록 직후 또는 과거 1년 검증을 선택하면 별로예요/보통이에요/좋아요와 선택 기능 제안을 입력하는 창이 바로 열립니다. 등록 전 미리보기에서도 평가할 수 있습니다. 설문은 건너뛰거나 닫을 수 있고, 재생 완료 때 다시 띄우지 않습니다. 평가를 직접 제출해야 저장되며 테스트 완료 여부를 의미하지 않습니다.
8. **종목·차트**에서 지원 100개 기업의 실제 저장 일봉과 지표를 확인하세요. 데이터가 아직 없으면 준비 중으로 표시합니다. 가짜 가격이나 임의 수익률로 대체하지 않습니다.

## 휴대폰 실제 푸시 확인

휴대폰 푸시의 전체 검증에는 공개 HTTPS 서비스와 푸시 서버의 네트워크 접근이 필요합니다. 위 운영 주소를 이용하는 것이 가장 간단합니다. 기본 로컬 실행은 별도 푸시 키를 자동 생성하지 않으므로, 로컬에서 알림이 실제로 발송되지 않는 것은 정상입니다.

- iPhone: iOS 16.4 이상, Safari에서 홈 화면에 추가한 **핀테크** 앱으로 열고 로그인하세요.
- Android: Chrome에서 홈 화면에 추가/앱 설치 후 열고 로그인하세요.
- **알림·시세 → 휴대폰 푸시 알림 켜기 → 허용 → 알림 수신 확인** 순서로 확인합니다. OS 알림 설정도 허용돼 있어야 합니다.
- 동일 계정의 유효한 구독 기기에 알림을 발송합니다. 발송 서버의 접수 성공과 실제 기기 수신은 구분됩니다.
- 과거 알림 테스트는 기본적으로 화면에서만 재생합니다. **연결된 기기에 실제 푸시도 보내기**를 선택했을 때만 날짜가 명시된 테스트 푸시를 전송합니다. 현재 매매 신호와 구별되는 테스트 문구가 붙습니다.

## 실제 데이터 처리와 한계

현재 지원 범위는 **국내 50개 + 미국 50개 = 100개 선정 기업**입니다. 목록은 `app/catalog.py`에 있으며 시가총액 순위나 투자 추천이 아닙니다.

- 백엔드가 yfinance/Yahoo Finance 데이터를 받아 공유 저장소를 갱신합니다. 사용자의 화면 조작은 저장된 데이터를 읽으며, 사용자마다 외부 시세를 별도로 조회하지 않습니다.
- 정규장 중 가격 확인은 종목별 **약 60분 간격**입니다. 공급처 가격은 지연될 수 있으며, 앱에 가격 기준 시각과 서버 수신 시각을 구분해 표시합니다.
- RSI·이동평균선·거래량·ADX/DI 등의 기술지표는 **완료된 일봉**을 사용합니다. 장중 매 순간 계산하는 실시간 지표가 아닙니다. 일봉은 장 마감 후 갱신합니다.
- 최초 100종목의 가격·과거 일봉 준비는 호출을 나눠 진행하므로 시간이 걸립니다. 외부 공급처 제한·실패 시 마지막 정상 데이터나 준비 중 상태를 표시하고 재시도합니다. 시장이 닫혔거나 시세가 오래되면 새 판단을 보류합니다.
- 과거 테스트는 최근 1년과 이전 워밍업 구간을 이용하며, 각 날짜까지의 자료로 판단합니다. 매수·매도 조건이 모두 있을 때 기본 가상 금액, 신호일 종가·소수점 거래·비용 0의 단순 가정으로 자산 변동을 계산합니다. 실제 운용 시 체결 가격·세금·수수료·지연과 차이가 있습니다.
- 백그라운드 가상 매매는 저장된 신호와 이후 이용 가능한 가격으로 별도 기록합니다. 과거 재생 결과와 실제 누적 운용 기록을 구분합니다.
- 예시 투자룰은 수정 가능한 기술적 분석 예시이며, 수익률이나 통계적 예측력이 입증된 최적 전략이 아닙니다. Yahoo 데이터의 공개 재배포 이용 범위는 별도 검토가 필요합니다.

## 소프트웨어 구성

```text
브라우저 / 설치형 PWA
 ├─ Tesseract.js 기기 OCR → 종목명 확인 또는 수동 목록 선택
 ├─ 단계별 룰 설정 / 실제 저장 차트 / 과거 알림 재생 / 설문
 └─ 동일 출처 HTTPS API + 세션 쿠키
        ↓
Python 백엔드
 ├─ SharedMarket → Yahoo/yfinance 공유 가격·일봉 캐시
 ├─ signals / indicators → 사용자 조건 평가
 ├─ paper / tranches → 가상 신호·체결·자산 기록
 ├─ Push → 계정별 기기 구독·중복 억제·재시도
 └─ Feedback → 만족도와 기능 제안 저장
        ↓
운영: PostgreSQL / 로컬: SQLite
        ↓
Web Push 서비스 → 유효한 구독 기기
```

프론트엔드는 HTML/CSS/JavaScript, SVG/Canvas, Service Worker, Web App Manifest로 구현했습니다. 별도 프론트엔드 프레임워크가 필요하지 않습니다. 운영 서버·PostgreSQL은 Northflank에서 사용합니다. 프론트엔드도 같은 서버가 제공하여 세션 쿠키·Origin 검사를 같은 출처에서 처리합니다.

핵심 파일:

| 파일 | 역할 |
| --- | --- |
| `app/server.py` | HTTP API, 계정별 앱 구성, 백그라운드 작업 |
| `app/catalog.py`, `yahoo.py`, `shared_market.py`, `market_schedule.py` | 지원 종목, 공급처 조회, 공유 저장, 장 시간 |
| `app/capture.js`, `app/assets/ocr/6.0.1/` | 브라우저 OCR, 종목명 후보 확인 |
| `app/signals.py`, `indicators.py` | RSI·SMA·거래량·ADX/DI 등 지표와 조건 판단 |
| `app/paper.py`, `tranches.py`, `rule_replay.py` | 규칙·분할 가상 매매·과거 재생 |
| `app/push.py`, `sw.js`, `push_recovery.js` | 기기 구독·발송·수신·연결 복구 |
| `app/database.py`, `accounts.py`, `feedback.py` | 저장소·인증·만족도 응답 |
| `app/index.html`, `charts.js`, `rule_replay.js` | 화면·차트·도트 재생 |
| `app/backup.py` | 운영자용 암호화 백업 및 별도 복원 검증 |

## 환경변수

### 로컬 평가 실행

기본값으로 실행할 수 있으며 비밀 Credential이 필요하지 않습니다. 선택 값은 다음과 같습니다.

| 변수 | 기본값 / 용도 |
| --- | --- |
| `MARKET_PROVIDER` | `yahoo` |
| `SANDBOX_PORT` | `8771`; `PORT`가 있으면 그 값을 우선 사용 |
| `SANDBOX_BIND_HOST` | 로컬 기본 `127.0.0.1` |
| `SANDBOX_DATA_DIR` | `app/data` |
| `DATABASE_URL` | 미설정 시 로컬 SQLite. 운영 DB 문자열을 로컬 평가용으로 공유하지 마세요. |

### 별도 HTTPS 운영 배포

루트 Dockerfile, 컨테이너 HTTP 포트 8080, 상태 검사 `/healthz`를 사용합니다. 이미지에 없는 비밀 값은 호스팅 Runtime Secret으로 주입합니다.

| 변수 | 설정 |
| --- | --- |
| `SANDBOX_PUBLIC_ORIGIN` | 운영 서비스의 정확한 HTTPS 출처 |
| `DATABASE_URL` | 내부 TLS PostgreSQL 연결 문자열, 비공개 Secret |
| `SANDBOX_HOSTED` | Docker 기본 `1` |
| `SANDBOX_REQUIRE_DATABASE` | Docker 기본 `1`; DB 누락·실패 시 임시 DB로 대체하지 않음 |
| `MARKET_PROVIDER` | Docker 기본 `yahoo` |
| `SANDBOX_AUTO_PUSH` | Docker 기본 `1`; VAPID 발송 키를 최초 생성해 DB에 보관 |
| `VAPID_PRIVATE_KEY`, `VAPID_SUBJECT` | 기존 키를 별도 공급할 때 사용하는 선택 Secret |
| `GEMINI_API_KEY` | 선택 기능. 동의한 종목명 후보 보정에만 사용하며 기본 실행에 불필요 |

Gemini 보정은 선택 보조 경로이며 원본 이미지·전체 OCR·금액·수량·평단·수익률을 보내지 않습니다. 동의한 종목명 후보만 서버를 거쳐 보내며, 키를 프론트엔드에 넣지 않습니다. 기본 한도는 계정당 하루 3회이며 연결되지 않았거나 사용할 수 없으면 기기 OCR/수동 등록을 이용합니다.

기존 KIS 대안 경로는 남아 있지만 현재 운영의 필수 구성은 아닙니다. `KIS_APP_KEY`·`KIS_APP_SECRET`을 제출하거나 설정하지 않아도 현재 버전을 실행할 수 있습니다.

## 보안·보존

### Google Sheets 이용 집계 연동

`앱_이용현황` 탭은 운영 DB의 회원 아이디·실행 횟수·평가 횟수와 분포·최근 평가를 약 5분마다 반영하는 조회용 사본입니다. 기존 4개 랜딩페이지 실험 탭과 운영 거래 기록은 변경하지 않습니다. 기존 평가는 포함하며, 실행 횟수는 기능 배포 이후부터 집계합니다. 0은 과거에 이용하지 않았다는 뜻이 아닙니다.

로그인한 화면의 최초 로드(새로고침 포함), 또는 30분 이상 백그라운드에 있다가 돌아오는 시점을 실행 1회로 셉니다. 12초 상태 갱신·시세 감시·푸시 수신은 포함하지 않습니다. 같은 요청의 네트워크 재시도는 UUID로 중복 제거합니다. 사용자별 실행 횟수는 기기를 합산한 수치이며 사람 수·고유 방문자 수와 다릅니다.

서버 런타임에 `SHEETS_SYNC_URL`(Apps Script 웹 앱 `/exec` 주소), `SHEETS_SYNC_SECRET`(32자 이상 무작위 비밀값)을 설정합니다. 동일한 비밀값을 Apps Script의 스크립트 속성에 저장하고 `scripts/app_sheet_sync.gs`를 배포합니다. 비밀값은 저장소나 클라이언트 코드에 넣지 않습니다. 기존 범용 `doGet`을 함께 사용하는 경우 `앱_이용현황` 탭에 대한 모든 요청을 차단해야 합니다. 요청 HMAC-SHA256 서명·5분 유효시간·오래된 스냅샷 검사를 수행합니다.

이름·이메일·비밀번호·세션·푸시 주소·등록 종목·자유 입력 의견은 이 사본에 보내지 않습니다. 공개 시트이므로 회원가입 안내에 아이디와 집계값의 공개 범위를 표시했습니다. SQL DB가 원본이며 연동 실패는 별도 작업에서 재시도하므로 시세 감시·푸시의 상태 검사에 영향을 주지 않습니다. 스프레드시트 값을 수정해도 앱 원본으로 역수입하지 않습니다.

비밀번호는 PBKDF2 해시로 저장하고 세션 토큰은 서버에 해시만 보관합니다. 운영 쿠키에 Secure/HttpOnly/SameSite를 적용하며, 개인 데이터는 인증된 사용자 ID 범위에서만 처리합니다. 요청 크기·횟수·동시 실행을 제한하고, 사용자 값은 매개변수 바인딩으로 SQL에 전달합니다. 원격 DB에는 TLS를 요구합니다.

룰·시뮬레이터 삭제는 복원 가능한 휴지통 방식이며, 거래 기록을 영구 삭제하지 않습니다. 휴지통은 등록 목록 아래에 있습니다. 복원 후에는 감시가 중지된 상태로 남습니다. 기능 제안·만족도는 해당 계정의 룰·종목·평가값·작성 시각과 함께 저장합니다. 등록 전 평가는 룰을 새로 만들지 않고 별도 `rule_preview_feedback` 테이블에 보관하며 Google Sheets 평가 집계에는 함께 반영합니다.

이 구성은 모든 공격의 차단을 보장하지 않습니다. 플랫폼 앞단의 대규모 DDoS 대응, 의존성 취약점 검사와 운영자 권한 관리는 별도 점검 대상입니다. 현재 비밀번호 분실 복구·회원 탈퇴 UI는 제공하지 않습니다.

## 자동 검사

Windows:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
Get-ChildItem tests/test*.js | ForEach-Object { node $_.FullName; if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } }
```

macOS/Linux:

```bash
.venv/bin/python -m unittest discover -s tests
for test_file in tests/test*.js; do node "$test_file" || exit 1; done
```

2026-12-08 확인: Python 190개 검사 중 170개 통과, 20개 환경 의존 통합 검사 제외. JavaScript 전체 검사도 통과했습니다. 별도 PostgreSQL·실기기·외부 네트워크 조건이 필요한 검사는 테스트 파일의 skip 조건을 참고하세요. 테스트 통과와 실제 수익성·서비스 수요 입증은 다른 의미입니다.
