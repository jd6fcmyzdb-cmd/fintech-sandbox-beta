# Fintech Sandbox

SWAI 비즈니스 수업용 포트폴리오 알림 앱입니다. 보유 종목 캡처에서 글자를 읽고, 사용자가 확인한 종목에 가격 조건을 설정합니다.

## 화면 구성

로그인 후 포트폴리오·알림 규칙·알림/시세·지원 종목을 메뉴로 전환합니다. 위의 종목 수·감시 중인 규칙 수·기기 푸시 연결 상태는 실제 계정 데이터로 표시합니다. 종목 검색과 시장 필터는 이미 받은 50개 목록 안에서만 동작합니다.

디자인은 [TailAdmin Finance](https://demo.tailadmin.com/finance)의 카드 배치, [Tabler](https://preview.tabler.io/)의 표와 폼, [Linear의 인터페이스 개선 원칙](https://linear.app/now/behind-the-latest-design-refresh)의 정보 위계를 참고해 직접 구현했습니다. 외부 템플릿 코드·이미지·런타임을 가져오지 않으며, 별도 UI 라이브러리나 외부 폰트 요청 없이 동작합니다. 아이콘은 앱 내부 SVG를 사용합니다. 로그인 화면의 알림 카드는 실제 수신 내역과 구분되는 예시입니다.

## 실행

Python 3을 준비한 후 저장소 폴더에서 다음을 실행합니다. 캡처 OCR은 브라우저에서 실행하므로 Windows OCR이나 외부 AI 키가 필요하지 않습니다.

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python app/server.py
```

http://127.0.0.1:8771/ 에 접속해 아이디와 비밀번호로 회원가입합니다. 가입 직후 로그인됩니다. 아이디는 영문·숫자·밑줄 3~24자, 비밀번호는 8~128자입니다. 종목을 등록하고 목표가·손절·익절 조건을 설정해 실제 Yahoo 가격과 비교할 수 있습니다.

로컬 실행은 계정과 세션을 `app/data/accounts.sqlite3`, 투자 데이터를 계정별 SQLite 파일에 저장합니다. 서버 환경에 `DATABASE_URL`이 있으면 같은 기능을 PostgreSQL에 저장하며, 연결 실패 시 로컬 파일로 대체하지 않습니다. 기존 SQLite 데이터는 자동으로 가져오지 않습니다. 별도의 로컬 서버와 데이터 경로가 필요하면 `SANDBOX_PORT`와 `SANDBOX_DATA_DIR`를 설정하세요.

## Yahoo 실제 시세

기본 시세 공급처는 `yfinance`입니다. 증권사 키 없이 실제 가격과 과거 차트를 조회합니다. Windows에서는 다음 명령으로 http://127.0.0.1:8773/ 에서 실행할 수 있습니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-yahoo.ps1
```

국내 25개·미국 25개, 총 50개 기업을 지원합니다. 정확한 목록은 아래와 `app/catalog.py`, 앱의 **지원 종목 50개**에서 확인합니다. 현재가 판정에는 최근 5거래일의 5분봉 종가, 과거 미리 보기에는 최근 3개월의 완료된 일봉을 사용합니다. 가격 기준 시각은 5분봉 시작 시각이며, 정확한 체결 시각과 차이가 있습니다.

서버는 사용자 등록 여부와 관계없이 50개 종목을 공유 DB에 등록합니다. 최초 시세는 10초씩 나누어 준비하고, 이후 각 시장의 정규장 시간에 종목별 약 10분 간격으로 갱신합니다. 미국 서머타임과 주말을 반영하며, 휴장·지연 여부는 공급처의 시각 정보로 추가 확인합니다. Yahoo 가격은 지연될 수 있으며, 30분을 넘긴 데이터나 정규장이 종료된 데이터는 표시하되 새 알림 판정을 보류합니다. 앱에 가격 기준 시각과 서버 수신 시각을 구분합니다. 룰 등록 후 받은 관측값부터 비교하며 같은 룰의 중복 알림을 방지합니다.

현재가와 일봉은 PostgreSQL에 계정 간 공유 데이터로 저장합니다. 일봉은 최초 준비 후 각 시장의 장 마감 45분 뒤 갱신합니다. 미완료 당일 봉은 제외합니다. 사용자의 새로고침과 과거 미리 보기는 DB만 읽고 외부 시세 조회를 발생시키지 않습니다. DB 작업 임대로 중복 조회를 방지하고, 외부 조회 작업 시작 간격을 서버 전체 10초 이상으로 제한합니다. 이는 앱의 자체 제한이며 공급처가 보장하는 호출 한도가 아닙니다. 실패하면 마지막 정상 가격을 유지하고 재시도하며 임의 가격으로 대체하지 않습니다. `MARKET_PROVIDER=kis`는 기존 KIS 연결용, `MARKET_PROVIDER=test`는 명시적인 로컬 테스트용입니다. 현재 50개 종목 클라우드 운영은 Yahoo 기준입니다.

### 지원 기업과 등록

| 국내 25개 | 미국 25개 |
| --- | --- |
| 삼성전자, SK하이닉스, 현대차, 기아, NAVER | 테슬라, 애플, 마이크로소프트, 엔비디아, 알파벳 A |
| 카카오, LG화학, 삼성SDI, LG에너지솔루션, 삼성바이오로직스 | 아마존, 메타, 브로드컴, AMD, 인텔 |
| 셀트리온, POSCO홀딩스, KB금융, 신한지주, 하나금융지주 | 마이크론, 팔란티어, 넷플릭스, 오라클, 세일즈포스 |
| 현대모비스, LG전자, 삼성물산, SK텔레콤, KT | 어도비, 시스코, JP모건체이스, 비자, 마스터카드 |
| LG, 두산에너빌리티, 한화에어로스페이스, HD현대중공업, 한미반도체 | 버크셔 해서웨이 B, 월마트, 코스트코, 코카콜라, 일라이릴리 |

선정 기업 목록이며 시가총액 순위나 투자 추천이 아닙니다. 수동 등록은 이 목록에서 선택합니다. 목록 밖 종목은 서버에서도 등록과 룰 설정을 거부합니다.

캡처 등록은 PNG/JPG 8MB 이하 이미지를 선택하면 기기 안에서 Tesseract.js 한국어·영어 OCR을 실행합니다. 이미지와 인식 원문을 서버·외부 AI로 전송하지 않습니다. 인식한 지원 종목명만 확인 화면에 표시하고, 사용자가 선택·확인한 종목 코드만 포트폴리오 API로 저장합니다. 금액·수량·평단·수익률은 등록하지 않습니다. 이미지 종류와 화질에 따라 오인식하거나 숫자를 비워 둘 수 있으므로 저장 전 확인이 필요합니다. 최초 사용에는 OCR 엔진 다운로드 시간이 필요합니다.

OCR 엔진과 언어 파일은 같은 서버에서 제공합니다. 버전·출처·해시는 `app/assets/ocr/6.0.1/VENDOR.json`에 기록했습니다. 재구성은 `scripts/fetch_ocr_assets.py`를 사용합니다.

yfinance 문서는 Yahoo 데이터의 개인 사용을 명시하고 있습니다. 이 구현과 별개로 공개 서비스에 사용할 권한은 확인해야 합니다.

### 쉬운 지표 조합 알림

알림 규칙의 **쉬운 지표 조합**에서 네 슬라이더를 켜고, 선택한 조건을 모두 충족하는 하나의 규칙을 등록합니다. 조건 하나만 사용하려면 하나만 켜고, 각 조건을 따로 받고 싶으면 규칙을 나눠 등록합니다. 기존 기록의 결합 방식은 보존합니다. 자연어 문장·색상 구간·키보드 조작·활용 상황 도움말·기준점 버튼을 제공합니다. RSI의 30/70 구간은 [Fidelity RSI 설명](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/RSI)을 참고했으며, 기준점은 투자 추천이 아닙니다.

서버는 Yahoo에서 2년치 완료된 일봉의 종가·고가·거래량을 받아 공유 DB에 저장합니다. 기존 일봉을 보존하며 부족한 필드만 추가합니다. 최초 업그레이드에서 50개 종목을 10초 이상 간격으로 준비하고, 이후 장 마감 45분 뒤 갱신합니다. 화면 조작과 미리 보기는 외부 시세를 추가 요청하지 않습니다.

| 지표 | 서버 계산 기준 |
| --- | --- |
| 종목 온도계 | 종가의 Wilder RSI(14거래일). 최초 14개 변화량을 평균하고 이후 1/14로 평활. 전부 횡보하면 50 |
| 거래 관심도 | 마지막 확정 거래일 거래량 / 그 이전 20거래일 평균 거래량. 당일은 분모에서 제외 |
| 52주 최고가 대비 하락률 | `(1 - 종가 / 최근 365일 최고 고가) * 100`. 1년 이상의 기록이 있어야 판정 |
| 평균가 대비 위치 | `(1 - 종가 / 당일 포함 20거래일 종가 평균) * 100`. 음수면 평균가 위 |

**지표 조합은 확정 일봉 기준으로 하루 한 번**, 기존 가격·손절·익절은 장중 약 10분 간격으로 판단합니다. 등록 후 완료된 거래일부터 비교하고 첫 충족 시 한 번 알린 뒤 종료합니다. 선택한 지표 중 하나라도 데이터가 없으면 판정을 보류하며, 이전 일봉으로 새 규칙을 소급 발송하지 않습니다. 발송 기록에 조건과 실제 지표값·기준일을 보존합니다. 장 마감 전 미완료 봉, 오래된 수신 결과, 과거·미래 시각의 부적합한 스냅샷은 발송 대상에서 제외합니다.

지표 알림의 재확인은 수신 후 30분 이내, 일봉 마감 시각부터 6시간 이내인 데이터로 제한합니다. 휴장일에 과거 일봉을 새로 내려받아도 늦은 알림을 보내지 않습니다.

공급처의 고가가 0이거나 종가보다 낮으면 없는 값으로 보관하고, 거래량 누락도 0으로 만들어 넣지 않습니다. 정상 종가는 유지해 RSI·평균가 등 계산 가능한 지표는 제공하고, 필요한 필드가 없는 지표만 보류합니다. 부분 누락은 공유 조회 간격을 지키며 5분 뒤 재시도합니다.

과거 차트는 각 날짜까지의 데이터만으로 지표를 계산하고 최근 90일 중 첫 충족 지점을 표시합니다. 판정 가능 거래일과 조건 충족 거래일 수를 구분하며, 이를 매매 횟수나 수익률로 표시하지 않습니다. `/api/indicator-state`와 `/api/indicator-preview`는 인증된 계정에 등록된 종목만 읽습니다.

## 한국투자증권 시세 및 룰 미리 보기

Windows에서는 저장소 폴더에서 아래 명령을 실행하고 App Key와 App Secret을 순서대로 입력합니다. 입력은 화면에 표시되지 않으며, 서버가 실행되는 동안에만 환경변수로 전달됩니다.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\start-kis.ps1 -Mode real
```

모의투자 키는 `-Mode paper`를 사용합니다. 실행 후 http://127.0.0.1:8772/ 에서 로그인하고 종목을 등록한 뒤 **실제 과거 시세 → 과거 차트로 미리 보기**로 연결을 확인하세요.

서버를 실행할 때 `KIS_APP_KEY`와 `KIS_APP_SECRET`을 환경변수로 전달합니다. `KIS_MODE` 기본값은 `real`이며 모의투자 키는 `paper`로 설정합니다. 서버는 토큰을 공유해 국내 주식 및 미국 나스닥 주식(예: TSLA)의 현재가를 조회합니다. 현재가 확인 시각은 서버 수신 시각입니다.

룰 입력 후 **과거 차트로 미리 보기**를 누르면 최근 90일의 완료된 일봉 종가를 오래된 날짜부터 비교하고 첫 조건 충족일을 표시합니다. 키 없이 삼성전자, SK하이닉스, 테슬라의 예제 시세로도 시연할 수 있습니다. 미리 보기 결과는 차트에만 표시됩니다.

## 수업 베타

### 컨테이너 배포

`Dockerfile`은 Python 3.13, 포트 8080, Yahoo 공급처를 사용하며 UID/GID 10001로 실행됩니다. `.dockerignore`는 앱 소스와 의존성 목록만 허용해 로컬 DB·키·로그를 빌드에서 제외합니다.

Northflank Sandbox에서 `fintech-sandbox` 서버와 PostgreSQL 17 `fintech-db`를 사용합니다. DB 생성 화면에서 Free, 0.2 shared vCPU, 512MB RAM, 6GB NVMe, TLS, Private networking only를 확인했습니다. 별도 유료 Volume이나 다른 DB 서비스는 추가하지 않습니다. 자원 확대 전에는 실제 계정의 예상 비용을 확인합니다.

서비스를 저장소의 `classroom-live-kis` 브랜치, 루트 Dockerfile로 연결하고 HTTP 공개 포트 8080과 `/healthz` 상태 확인을 설정합니다. 공개 주소는 `https://p01--fintech-sandbox--ysy2tnzg7v7f.code.run`입니다. 서버는 단일 인스턴스로 실행하고, 계정·룰·알림 대기열·푸시 발송 키는 PostgreSQL에 보관합니다. `/data`는 임시 파일용이며 영속 볼륨이 필요하지 않습니다.

DB가 Running이 된 뒤 Default 프로젝트의 **Secrets → Create secret group**에서 Runtime 변수를 생성합니다. Linked addons / Show addons에서 `fintech-db`를 선택하고, 관리자용이 아닌 내부 연결 값 **POSTGRES_URI**에 별칭 **DATABASE_URL**을 지정합니다. 적용 대상을 `fintech-sandbox` 서비스로 제한합니다. DB를 Public으로 바꾸거나 비밀번호를 코드·Git·채팅에 복사하지 않습니다. DB의 이름 `fintech-db`는 접속용 데이터베이스 이름과 다를 수 있으므로 연결 문자열을 수작업으로 조합하지 않습니다.

호스팅 환경변수는 다음과 같습니다.

| 이름 | 값 |
| --- | --- |
| `SANDBOX_PUBLIC_ORIGIN` | 플랫폼에서 발급한 정확한 HTTPS 주소 |
| `DATABASE_URL` | `fintech-db`의 내부 POSTGRES_URI를 연결한 비공개 Runtime 변수 |
| `SANDBOX_REQUIRE_DATABASE` | Docker 기본값 `1`. 누락 시 임시 SQLite로 시작하지 않고 중단 |
| `VAPID_PRIVATE_KEY` | 선택 사항. 기존 푸시 키를 유지할 때만 비공개 환경변수로 입력 |
| `VAPID_SUBJECT` | 선택 사항. 운영자 연락 이메일(`mailto:`) 또는 HTTPS 연락 주소 |

Docker 이미지는 공개 HTTPS 주소와 PostgreSQL 연결이 없으면 시작하지 않습니다. Yahoo 사용 시 증권사 키는 필요하지 않습니다. `SANDBOX_AUTO_PUSH=1`은 발송 키를 생성하고 PostgreSQL의 비공개 설정 테이블에 저장합니다. 여러 인스턴스가 동시에 시작해도 같은 키를 읽도록 트랜잭션으로 보호합니다. 로컬 SQLite 모드에서만 기존 `app/data/push-config.json`을 사용합니다. 발송자 주소는 공개 HTTPS 주소를 사용합니다.

앱은 기존 `public` 스키마 안에 `fintech_accounts_` 접두사의 계정·세션·푸시 테이블과 `fintech_user_<숫자 ID>_` 접두사의 사용자별 포트폴리오 테이블을 생성합니다. 새 스키마 생성 권한이나 관리자 접속 정보는 필요하지 않습니다. 일반 연결 계정에는 이 DB의 기존 public 스키마에 테이블을 생성할 권한이 있어야 합니다. 계정 ID는 인증된 서버 세션에서 가져오고, 모든 테이블 주소를 명시적으로 지정합니다. 앱이 소유한 테이블만 PUBLIC 권한을 회수하고 RLS를 활성화하며, 다른 테이블과 스키마의 권한은 변경하지 않습니다. 프론트엔드는 DB에 직접 연결하지 않고, 테이블 소유자인 백엔드가 계정별 접근을 제어합니다. 원격 연결에는 TLS를 요구하고, 서버 프로세스의 DB 연결은 최대 8개로 제한합니다. 기존 SQLite 파일과 이전 초기화에서 생성된 스키마는 자동 삭제·이관하지 않습니다.

배포 후 `/healthz`가 `{"ok":true,"storage":"postgresql"}`인지 확인합니다. DB에 연결하지 못하면 상태 확인이 503을 반환합니다. 휴대폰에서 회원가입·푸시 등록·확인 알림 수신을 검증하고, 서비스 재시작 후 계정·룰·공개 푸시 키 유지 여부와 클라우드에서의 실제 시세 조회를 확인합니다. 로컬 PostgreSQL 17 통합 시험에서는 서버 데이터 디렉터리를 새로 만들어 재시작해도 계정·룰·푸시 키가 유지되는지 확인합니다.

### 보안 설정과 검증

- KIS 연결은 토큰 발급과 네 가지 현재가·일봉 조회 경로만 허용하며, 외부 주소로 리다이렉트되는 응답을 따라가지 않습니다. 이 제한은 앱 코드의 요청 범위를 제한합니다. 발급받은 키 자체의 권한을 변경하지는 않습니다.
- 현재가는 종목별 30초 동안 계정 간에 공유합니다. KIS 외부 요청은 서버 프로세스 전체 분당 30회, 사용자 시세 요청은 분당 6회로 제한합니다. 실패한 현재가 요청에도 30초 대기 시간을 둡니다. 제한에 걸린 요청은 재시도가 필요합니다.
- 로그인은 서버 전체 분당 60회, 같은 아이디는 5분당 10회로 제한합니다. HTTPS 배포는 Secure·HttpOnly·SameSite 쿠키와 허용 Origin 검사를 사용합니다. 요청 시간 제한과 최대 동시 연결 32개를 적용합니다.
- 응답에 CSP 및 보안 헤더를 추가하며, 기본 HTTP 접근 로그에는 요청 경로·사용자 식별자·인증정보를 남기지 않습니다. 배포 서비스의 프록시 로그는 별도로 관리해야 합니다.
- GitHub 및 호스팅 관리자 계정에는 2단계 인증을 설정하고 키는 호스팅 환경변수에만 입력합니다. 노출이 의심되면 KIS 포털에서 폐기·재발급하고 서버 환경변수를 갱신합니다.

`python -m unittest discover -s tests -v`로 계정 간 데이터 접근, 로그아웃 세션 폐기, 요청 제한, 외부 Origin 거부, KIS 경로 제한 및 캐시 동시성을 검증합니다. 제한과 캐시는 단일 서버 프로세스 기준이며, 인스턴스를 늘릴 경우 공유 제한 저장소와 외부 방화벽을 추가해야 합니다. 실제 키 연결, 호스팅 환경 점검 및 시세 이용 범위 확인은 별도로 필요합니다.

Render의 **New → Blueprint**에서 이 GitHub 저장소와 배포할 브랜치를 연결합니다. `render.yaml`은 Yahoo 공급처를 쓰는 무료 Python 웹 서비스를 구성합니다. 대시보드에서 `VAPID_PRIVATE_KEY` 및 `VAPID_SUBJECT`를 입력합니다. 회원가입은 아이디와 비밀번호만으로 진행합니다. VAPID 키는 아래 로컬 푸시 설정 파일의 private_key 값이며 VAPID_SUBJECT는 subject 값입니다. 이 파일도 비공개로 보관하세요.

배포 후 종목을 추가하고 **과거 차트로 미리 보기**로 저장된 일봉을 확인합니다. 룰을 저장한 뒤 **저장된 시세 새로고침**으로 가격을 확인합니다.

무료 Render는 유휴 시 서버를 멈추고 SQLite 파일을 유지하지 않습니다. 현재 운영 구성은 위의 Northflank 서버와 PostgreSQL이며, 지속적인 감시에는 상시 실행 및 영속 저장소가 필요합니다.

- 본인과 초대한 친구 몇 명을 대상으로 진행합니다.
- 휴대폰 웹 푸시는 HTTPS 접속과 기기별 알림 허용이 필요합니다. iPhone 사용자는 Safari에서 홈 화면에 추가한 웹 앱으로 설정합니다.
- 캡처 OCR은 휴대폰 브라우저에서도 동작하도록 구현했습니다. 실제 증권사별 화면 인식률은 캡처 형태에 따라 추가 검증합니다.

## 휴대폰 푸시

푸시 키를 처음 한 번 생성합니다. 연락용 이메일을 본인 주소로 바꾸세요. 비밀키는 Git에서 제외된 `app/data/push-config.json`에 저장됩니다.

```powershell
.\.venv\Scripts\python app/push.py --subject mailto:you@example.com
```

설정 후 서버를 다시 실행하고 **휴대폰 푸시 알림 켜기 → 알림 수신 확인**을 사용합니다. 휴대폰에서 접속하려면 HTTPS 배포가 필요합니다.

실제 휴대폰 검증 순서입니다.

1. HTTPS 링크로 접속해 가입하고, iPhone은 홈 화면에 추가한 앱을 엽니다.
2. 푸시 알림을 켜고 알림 수신 확인 버튼을 눌러 기기에서 수신을 확인합니다.
3. 종목과 룰을 등록하고 저장된 시세 새로고침으로 가격을 확인합니다.
4. 앱을 닫은 뒤 설정한 조건이 충족되면 서버가 알림을 대기열에 넣습니다. 장중 시세 확인 간격은 종목별 약 10분입니다.

아이폰은 iOS 16.4 이상에서 Safari의 **공유 → 홈 화면에 추가**를 사용하고, 웹 앱으로 열기 옵션이 보이면 켭니다. 홈 화면 아이콘으로 앱을 열어 로그인한 다음 알림을 허용합니다. Safari 탭과 홈 화면 앱의 로그인 상태가 다를 수 있으므로, 홈 화면 앱에서 로그인 여부를 확인합니다. 설치 전에는 페이지 상단에 이 과정이 표시됩니다. 테스트 발송 상태는 해당 로그인 세션의 기기 구독을 기준으로 표시하며, 요청 접수는 실제 화면 수신 완료를 의미하지 않습니다. iPhone 알림 센터·잠금 화면에서 확인하고 집중 모드에 의해 가려지지 않았는지도 확인합니다.

알림은 등록 이후 발생한 시장 데이터 조건 충족 기록을 대상으로 합니다. 같은 룰은 한 번 충족되면 종료됩니다. 구독별 발송 상태는 서버 DB(SQLite 또는 PostgreSQL)에 저장하며 일시적인 오류는 최대 5회 재시도합니다. 15분이 지난 알림은 재발송하지 않으며, 푸시 서비스의 메시지 유효시간은 5분입니다. 서비스가 메시지를 접수해도 기기 수신을 보장하지는 않습니다. 로그아웃과 세션 만료 시 구독은 무효화됩니다. 로그인 유지 기간은 7일입니다. 다시 로그인하거나 앱으로 돌아왔을 때 이미 허용한 기기 구독이 유효하면 서버 연결을 복구합니다. 만료된 기기 구독이나 변경된 발송 키는 다시 연결 버튼으로 복구해야 합니다.

푸시에는 등록한 투자 조건과 관측 가격이 포함되어 잠금 화면에 나타날 수 있습니다. 잠금 화면의 알림 미리 보기 표시는 기기 설정에서 조정할 수 있습니다.


### 시각·수신 확인·주간 리포트

푸시에는 가격 관측 기준과 서버 조건 확인 시각을 한국 시간(KST)으로 구분합니다. Yahoo의 5분봉 시각은 봉 시작 시각이며 정확한 최초 도달 시각을 의미하지 않습니다. 일봉 지표는 확정 일자와 서버 확인 시각을 표시합니다.

테스트 알림은 버튼을 누른 로그인 세션의 구독에만 발송됩니다. 서버 접수와 실제 기기 수신을 구분하고, 실제로 알림을 받은 사용자가 ‘이 기기에서 받았어요’를 누르면 수동 수신 확인 시각을 보관합니다. 자동 수신 증명이 아닙니다. Chromium의 `jmt17.google.com`도 정확한 호스트 단위로 허용하며 HTTPS·포트·자격 증명·리다이렉트 검사는 유지합니다.

로그인 만료 전 24시간 구간에 진입하면 최근 7일의 신규 규칙·실제 조건 충족 건수, 등록 종목과 감시 중인 규칙 수를 요약합니다. 서버는 10분마다 대상 세션을 확인하고 구독별·만료 시각별로 한 번만 큐에 등록합니다. 주간 메시지는 최대 하루 또는 세션 만료까지 유효합니다. 리포트 도착 자체로 로그인 기간을 늘리지 않습니다. 앱에서 ‘로그인 7일 유지’를 직접 눌러야 유효 세션을 7일 연장하며, 이미 만료된 세션은 다시 로그인해야 합니다. 최근 7일 리포트는 앱에서도 즉시 조회할 수 있습니다.


## 푸시 연결 복구와 감시 안정성

- 기기의 기존 구독은 로그인 후와 앱 복귀 시 확인하며 최대 5분 간격으로 서버와 동기화합니다. 알림 권한을 자동 요청하거나 새로운 기기 구독을 자동 생성하지 않습니다. 명시적으로 알림을 끈 연결은 늦게 도착한 동기화로 다시 활성화하지 않습니다. 다른 계정에 연결된 같은 주소도 자동으로 옮기지 않습니다.
- 푸시 서비스의 404/410 응답은 연결 만료로 보관하고 해당 연결의 대기 작업을 실패 처리합니다. 앱은 재연결 버튼을 제공합니다. 429·5xx·통신 오류는 기존 지수 백오프로 최대 5회 재시도합니다. 유효시간이 지난 과거 알림은 재생하지 않으며 조건 충족 기록은 앱에서 확인합니다.
- 같은 계정의 유효한 기기로 다시 로그인하면 대기 작업을 보존하고 세션 연결을 갱신합니다. 이미 만료·삭제된 세션의 연결이나 명시적으로 로그아웃한 연결의 발송 기록은 계정 보안을 위해 함께 제거될 수 있습니다. 로그인 만료 24시간 전 안내와 수동 7일 연장 정책은 유지합니다.
- 발송 대기열은 DB에 저장하고 60초 임대로 작업을 점유합니다. 재시작 후 만료된 임대 작업을 이어받으며 이전 발송자의 늦은 응답은 새 작업 상태를 덮어쓰지 못합니다. 외부 서비스 접수 직후 프로세스가 중단된 경우에는 중복 접수가 가능하며 같은 알림 태그로 표시 중복을 줄입니다. 정확히 한 번 수신을 보장하지는 않습니다.
- 시세 조회·저장된 데이터 재판정·주간 리포트·푸시 발송을 별도 작업으로 실행합니다. 1분마다 저장된 유효 시세와 확정 일봉을 재판정하고, 이미 저장된 조건 충족 기록의 누락된 발송 작업을 다시 등록합니다. 한 계정의 오류가 다른 계정의 복구를 막지 않습니다. 보관되지 않은 과거 틱이나 유효시간 밖의 시세를 재구성하지는 않습니다.
- 작업의 예상치 못한 오류는 비밀정보 없는 오류 종류만 기록하고 재시도합니다. 작업이 죽거나 5분 이상 진행·정상 실행이 없으면 `/healthz`가 503을 반환합니다. Northflank에는 HTTP `/healthz`, 포트 8080의 Liveness Probe(초기 120초, 60초 간격, 타임아웃 10초, 3회 실패)를 추가해 장애 컨테이너를 재시작합니다. 기존 Readiness Probe도 유지합니다.
- 거래일 달력의 최초 생성을 직렬화해 동시에 요청이 들어와도 한국 휴일 캐시가 충돌하지 않도록 합니다. 서비스 워커의 세션 확인은 5초로 제한하고 네트워크 장애 시 투자정보가 없는 일반 알림으로 안내합니다. 실제 계정이 다르거나 로그인이 만료된 것이 확인되면 개인 알림을 표시하지 않습니다.

## 정규장 감시 및 종료된 규칙

- `exchange-calendars==4.13.3`의 XKRX/XNYS 일정으로 휴장·서머타임·조기 폐장을 반영합니다. 거래소의 임시 변경은 라이브러리 업데이트로 계속 확인해야 합니다. 제공사의 거래 상태 확인도 유지합니다.
- 시세 화면은 개장 전·정규장·장 종료·휴장과 첫 시세 대기·조회 실패·지연·판정 가능 상태를 구분하고, 가격 시각·서버 저장 시각·다음 조회 예정 시각을 한국 시간으로 표시합니다.
- 장 마감 45분 후 종목별 순차 최종 조회를 합니다. 마감 후 새로 받은 당일 정규장 마지막 30분의 시세에 한해서, 마감 1시간 이내에 지연된 조건을 판단합니다. 전일 봉·휴장일 가격으로 알림을 만들지 않습니다.
- 종료된 규칙의 **다시 감시**는 과거 규칙·충족 기록을 남기고 후속 규칙을 만듭니다. 중복 요청은 같은 후속 규칙을 반환하며 이미 확인한 봉을 재사용하지 않습니다. 기존 평단 기준 규칙은 고정 목표가 알림으로 이전하며, 다시 감시할 때도 같은 목표가를 유지합니다.
- 조건 충족 기록에는 연결별 푸시 서버 접수·발송 대기/재시도·실패 건수를 표시합니다. 서버 접수는 실제 기기 수신의 증명이 아니며, 연결 삭제로 보관된 발송 작업이 사라진 경우 기록 없음으로 표시합니다.

## 선택형 무료 AI 종목명 보정

기본 Tesseract OCR은 기기 안에서 실행됩니다. AI 보정은 원본 사진이나 전체 OCR을 보내지 않고, 지원 종목 이름과 유사한 텍스트 조각만 추려 화면에 표시합니다. 사용자가 자동 보정에 동의하면 하루 첫 3회의 캡처 읽기에서 Google Gemini로 해당 이름과 공개 50종목 사전만 보냅니다. 수량·금액·계좌번호·아이디·이미지는 모델 입력에 넣지 않습니다. 자동 필터는 완전한 개인정보 탐지기가 아니므로 사용자가 전송 전에 확인해야 합니다. 무료 Gemini의 입력·출력은 Google 서비스 개선에 쓰일 수 있습니다.

AI 결과는 등록 후보일 뿐입니다. 모델이 선택한 종목 코드도 서버 사전·원문 유사도와 다시 대조합니다. 불확실한 항목과 관련 없는 종목은 자동으로 채택하지 않으며 숫자는 모델에서 받지 않습니다. 확실한 후보는 등록 목록에 자동으로 합쳐지며, 사용자가 확인 후 저장해야 계정의 포트폴리오에 반영됩니다. OCR이 글자를 완전히 놓친 종목은 텍스트 보정만으로 복구할 수 없습니다. AI의 실제 인식률은 API 연결 후 별도로 검증해야 합니다.

### 서버 설정 (Northflank Runtime Secret)

- `GEMINI_API_KEY`: Google AI Studio의 **무료 등급, 결제 미연결 프로젝트**에서 발급한 키. 브라우저·Git·채팅에 넣지 않습니다.
- `SANDBOX_AI_ENABLED=1`: 키를 설정한 뒤 기능을 켭니다. 미설정 시 기본 OCR·직접 선택은 계속 작동하고 캡처 등록 화면에 준비 중 안내가 표시됩니다.
- `GEMINI_CAPTURE_MODEL=gemini-3.5-flash-lite`: 기본 모델. 모델 변경 시 무료 등급 제공 여부를 다시 확인합니다.
- `AI_CAPTURE_GLOBAL_DAILY_LIMIT=20`: 선택 설정. 서비스 전체 요청 상한이며 코드에서 최대 100으로 제한합니다. 계정별 3회 제한과 함께 적용됩니다.
- `AI_CAPTURE_TEST_USERNAME=85213`: 선택 설정. 서버가 지정한 테스트 계정만 하루 3회 제한에서 제외합니다. 매 요청은 전체 20회 한도에 포함되며, 다른 계정은 여전히 하루 3회입니다. 값을 비우면 예외를 해제합니다. 테스트 계정 지정은 브라우저에서 변경할 수 없습니다.

프로그램은 결제를 연결하거나 유료 모델로 우회하거나 자동 재시도하지 않습니다. 무료 여부는 Google 프로젝트의 실제 결제 상태에 달려 있으므로 결제 미연결 상태를 확인해야 합니다. 키와 원문·모델 응답은 로그나 DB에 저장하지 않습니다. 모델로 보낸 종목명은 Google의 처리 정책을 따릅니다.

### 하루 3회 제한

계정별 한국 시간 00:00~23:59:59에 AI 요청 3회입니다. 서버 DB `ai_usage`에 계정 ID·한국 날짜·요청 시각만 보관하며 세션이나 기기를 바꿔도 유지합니다. 같은 트랜잭션에서 계정별·전체 상한을 검사하고 예약하므로 동시 요청·서버 재시작·중첩 배포로 횟수가 중복되지 않습니다. 잘못된 입력·전송 미동의·키 미설정은 차감하지 않습니다. 외부 호출을 시작하는 요청은 응답 실패 시에도 1회로 계산합니다. 기기 내 기본 OCR은 AI 횟수와 무관하게 계속 사용할 수 있습니다.


## 종목 차트와 감시 복구

첫 설정 안내는 종목 등록·규칙 등록·기기 수신 확인의 세 단계입니다. 푸시 연결이나 발송 접수만으로 수신 확인을 완료하지 않습니다. 해당 로그인 연결에서 테스트 알림을 실제로 받은 사용자가 확인 버튼을 눌러야 마지막 단계가 완료됩니다. 필요한 다음 단계 버튼을 각 화면 상단에 표시하고, 준비가 끝나면 숨깁니다. 이미 종료된 규칙도 설정 이력으로 인정하며, 감시할 규칙이 없으면 새 규칙을 안내합니다. 가입 화면의 접힌 계정·데이터 안내에는 보관 정보와 현재 미지원인 복구·탈퇴·삭제 기능을 명시합니다.

화면에서는 종목·조건·상태·수익률과 주요 버튼을 먼저 보여주고, 세부 확인 시각·계산 근거·누적 가상 매매 및 차트 기록·긴 설명은 기본적으로 더보기에 접어 둡니다. 시세 대기와 발송 실패 등 조치가 필요한 안내, 개인정보 주의사항은 바로 표시합니다. 사용자가 연 상세 항목은 자동 새로고침 후에도 유지하며 로그아웃 시 선택을 초기화합니다.

등록한 알림 규칙에는 감시 상태·대기 이유·최근 판정에 사용한 시세 시각·최근 공유 데이터 수신·다음 조회 예정 시각을 표시합니다. 서버 작업 실패, 지연 시세, 장 종료, 필요한 지표 누락, 최신 일봉 미수신을 구분합니다. 예정 시각은 공급처와 처리 순서에 따라 지연될 수 있으며 시세 기준 시각을 실제 처리 시각으로 표현하지 않습니다.

규칙·알림·가상 투자 기록의 차트 버튼으로 개인 기준선과 실제 기록을 함께 확인할 수 있습니다. 가격·RSI 등의 수평 기준과 전략의 이동평균선을 제공하고 표시할 선을 선택합니다. 현재 설정을 과거에 비교하는 선과 실제 저장된 알림/신호/가상 매매 점을 구분하며, 등록 전 거래를 생성하지 않습니다. 미국 기록은 미국 거래일에 배치하고 상세 시각은 한국 시간으로 표시합니다. 장중 지표값을 기록하지 않은 이벤트는 그날 일봉 위치임을 명시합니다. 종류별 최근 200개 이벤트까지만 반환하고 잘림 여부를 표시합니다. 데이터는 인증된 계정의 DB에서만 읽습니다.

`종목·차트`에서 지원하는 50개 종목의 저장된 실제 일봉을 기간별로 볼 수 있습니다. 종가·20일 평균가, 거래량, RSI, 거래량 배율, 52주 최고가 대비 하락폭, 20일 평균가 대비 위치를 제공합니다. 차트 열람은 서버 DB를 읽으며 시세 공급사에 새 요청을 보내지 않습니다. 부족한 지표는 빈 구간으로 표시합니다.

일봉에 일부 고가·거래량이 빠지면 동일한 종가의 기존 정상 필드를 보존하고 공급사의 복구 조회를 재시도합니다. 복구되지 않은 지표는 판정을 보류하며 값을 임의로 채우지 않습니다. 가상 매매 대기 신호는 새 시세 수신 여부와 무관하게 유효 기간을 검사해 만료 처리합니다.

로그인한 앱을 화면에 열거나 돌아오면 유효한 로그인 기간을 7일로 연장합니다(최대 시간당 한 번). 백그라운드 조회나 푸시 수신만으로 연장하지 않습니다. 등록된 기기에는 만료 전 24시간 내에 접속 안내를 보내며, 이미 만료된 로그인은 다시 로그인해야 합니다.

## 과거 규칙 검증 이력

가격·손익 기준 및 지표 조합의 과거 검증이 서버에서 정상 완료되면, 계정별 `rule_validations`에 실행 시각·종목·조건·공급처·기간·판정 가능 일수·충족 일수·최초 충족일·전체 차트 결과를 누적 저장합니다. 조건 불충족 결과나 지표 데이터가 부족한 완료 결과도 구분해 저장합니다. 입력 오류·조회 실패로 결과가 완성되지 않은 요청은 완료 기록으로 집계하지 않습니다. 저장 도입 전 실행 이력은 복원하지 않습니다.

규칙 화면의 **과거 검증 기록**에서 최근 20건씩 이전 기록을 더 불러오고, 당시 결과를 다시 볼 수 있습니다. 페이지 이동과 결과 재열람은 실행 횟수를 늘리지 않습니다. 같은 조건으로 다시 검증한 정상 요청은 새 실행으로 집계합니다. 검증 기록은 알림 규칙 등록·실제 조건 충족·수익률과 별개입니다. 검증 당시의 결과 스냅샷을 보관하므로 시세 갱신·평단 변경·서버 재시작 후에도 당시 결과가 유지됩니다.

DB 조회는 인증된 사용자 영역에만 접근하며 프론트엔드가 보낸 사용자 ID를 사용하지 않습니다. 전체 차트는 개별 기록 조회 시에만 읽고 목록은 ID 커서로 나눠 읽습니다. 자동 삭제 제한 없이 누적하며, 공개 서비스 확대 전 보관 기간·계정 삭제 정책을 정해야 합니다.

## 계정별 매수·매도 시그널과 가상 운용

규칙 화면에서 종목을 한 번 체크하고 **매수·매도 전략**을 선택합니다. 모든 계정에서 최대 6개 전략을 동시에 운용할 수 있으며 전략마다 체크한 종목에 같은 모델을 적용합니다. 화면에서는 전문 용어 대신 주가 온도·평균 가격·가상 투자로 안내하고 각 조건에 뜻과 숫자 예시를 표시합니다. 전략 이름을 붙여 구분하고, 운용 중인 전략 목록에서 원화·달러 수익률과 종목 수를 비교하거나 전략 하나만 선택해 기록을 확인·중지할 수 있습니다. 각 전략의 가상 현금·보유분·손익·상황 기록은 독립적입니다. 종목·모델·조건·가상 금액이 같은 활성 전략은 이름만 바꿔 중복 등록할 수 없습니다. RSI 구간(예시 30 이하 매수 / 70 이상 매도), 단기·장기 단순이동평균 교차(50/200 거래일), 종가·단순이동평균 교차(20 거래일)를 제공하며 기준값을 수정할 수 있습니다. 예시는 학습용이며 수익을 보장하지 않습니다. 기존 일회성 가격·지표 알림은 별도로 유지합니다. 과거 차트 미리보기는 체크한 첫 종목을 자동으로 선택합니다.

등록 이후 마감된 거래일만 사용합니다. 거래소 달력의 실제 마감 시각에서 최소 30분이 지난 확정 일봉을 판정하고, 이후 첫 유효한 공유 시세에서 가상 체결합니다. MA 교차는 해당 일봉까지의 현재·이전 SMA를 비교하며 미래 일봉을 참조하지 않습니다. 전일 데이터 소급 매매, 같은 신호 일봉의 종가 체결, 사용자 입력 가격 체결은 하지 않습니다. 데이터가 부족하면 거래 없이 대기합니다. 미체결 신호는 다음 거래 세션 마감 후 한 시간까지 유효하며 오래된 신호로 뒤늦게 거래하지 않습니다. 감시 중단 기간의 모든 장중 체결을 재현하는 기능은 아닙니다.

종목마다 가상 투자금을 원화/달러로 따로 배정하고, 조건이 맞으면 그 금액으로 모두 사고 보유 주식을 모두 팔았다고 기록합니다. 소수점 수량을 사용하며 실제 보유 주식과 돈에는 영향을 주지 않습니다. 2026-12-01 단순화 변경부터 수수료·슬리피지를 입력받거나 앞으로의 가상 매매 계산에 반영하지 않습니다. 기존 규칙도 이후 매매는 관측 시세 그대로 계산하며, 이전 거래의 가격·수량·원가·수익·손실 기록은 수정하지 않습니다. 세금·환율·배당·유동성도 제외합니다. 원화와 달러 평가금·손익·수익률은 각각 표시합니다. 수익률은 가상 현금과 보유분의 마지막 유효 시세 평가금으로 계산합니다.

계정별 `paper_strategies`, `paper_positions`, `paper_events`에 설정·지표 스냅샷·신호 기준/서버 기록 시각·가상 체결가·수량·수수료·매매 실현손익을 보관합니다. 중지는 미체결 신호를 취소하고 마지막 평가와 기존 기록을 보존합니다. 변경하려면 중지 후 새 전략을 시작하며 이전 기록을 볼 수 있습니다. 거래 기록은 100건씩 추가 조회합니다. 활성 전략 수는 계정별 트랜잭션 잠금으로 최대 6개를 허용하고, 일봉/시세를 전략별로 중복 처리하지 않아 재시작 시 중복 체결을 방지합니다. 기존 active_slot=1 전략은 그대로 보존하며 추가 전략은 enabled 열로 구분합니다. 이 변경은 기존 기록을 삭제하거나 가상 거래를 소급 생성하지 않습니다. 새 표도 기존 암호화 백업 대상에 포함됩니다.

시그널 및 가상 체결 이벤트는 기존 푸시 재시도·복구 흐름으로 모든 유효한 등록 기기에 발송합니다. 기존 일반 알림과 충돌하지 않는 이벤트 ID와 전략 이름을 사용합니다. 최근 발송 유효 기간의 이벤트를 조회하므로 100개를 넘는 신호도 발송 대상에서 잘리지 않습니다. 모든 전략은 동일한 종목별 공유 시세를 재사용하므로 전략 개수만큼 시세 공급사 요청을 늘리지 않습니다. 같은 종목의 여러 신호는 상관관계가 있으므로 독립된 검증 표본으로 해석하면 안 됩니다. 발송 접수와 실제 기기 수신은 구분합니다. 증권사 주문 API를 호출하지 않으며 실제 주식·현금에는 영향을 주지 않습니다. 실제 배포 후 새로 도달한 시그널의 기기 수신·가상 운용 연속성은 장중 추가 확인이 필요합니다.

### 실제 과거 5분봉 재생 검증

`python tools/verify_market_replay.py CAPTURE.json --output RESULT.json`은 공급사에서 수집한 일봉·5분봉 JSON을 시간순으로 재생합니다. 임시 로컬 DB만 사용하며 운영 계정과 푸시 발송에는 접근하지 않습니다. 5분봉 시작 시각에 5분을 더해야 종가를 알 수 있고, 이후 10분 수집 지연을 가정합니다. 신호 이후 시세만 체결에 사용하는지, 현재 계산 방식의 손익·현금·수량이 맞는지, 동일 시세 재처리와 DB 재로딩으로 중복 기록이 생기지 않는지 확인합니다. **실제 장중 순방향 검증이나 전략 성과 입증과는 구분**합니다.

2026-12-01 수집한 AAPL 일봉 500개·5분봉 1,505개로 RSI 45/55 1회, SMA 3/5 1회, 가격/SMA 2일 5회의 매수→매도 사이클이 완료됐습니다. 미래 데이터를 섞지 않고 수집된 구간에서만 재생한 기능 점검 결과이며 투자 성과를 홍보하기 위한 수치가 아닙니다.


## 종목 목록만 등록 (2026-12-04)

포트폴리오는 지원하는 50개 중 룰을 적용할 종목 목록입니다. 캡처는 기기 OCR로 읽고, 선택한 종목명 후보만 무료 Gemini에 전송해 보정할 수 있습니다. 원본 이미지·수량·금액·평단·수익률은 AI로 전송하지 않습니다. 등록 API는 종목 코드만 저장하며 구버전 클라이언트가 보내는 금액도 저장하지 않습니다. AI는 계정당 한국 날짜 기준 3회, 초과 시 기존 기기 OCR로 계속 등록합니다. 85213은 서버 설정으로 계정별 제한을 제외하며 서비스 전체 한도는 적용합니다. 전송한 요청은 공급사 실패 시에도 사용 횟수에 반영합니다. 잘못된 입력·인증 실패는 횟수를 차감하지 않습니다.

사용자 요청에 따라 서버 시작 시 모든 기존 계정의 포트폴리오 평균 매수가·수량·통화·추정 여부를 지웁니다. 기존 매수가 대비 비율 알림은 등록 당시 계산해 둔 고정 목표가의 이상/이하 알림으로 바꾸므로 감시 가격과 알림 이력을 유지합니다. 가상 매매의 자금·수량·거래·수익률은 별도 시뮬레이션 데이터이며 이 정리 대상이 아닙니다. 과거 백업에는 이전 값이 남아 있을 수 있습니다. 복원 후 앱을 시작하면 같은 정리가 다시 적용됩니다.


## 캡처 시 자동 종목명 보정 (2026-12-04)

자동 보정에 동의한 계정은 캡처 읽기 한 번으로 기기 OCR → 종목명 후보 필터 → 서버의 최신 사용량 확인 → AI 보정 → 지원 종목 후보 표시까지 진행합니다. 별도의 AI 보정·후보 가져오기 버튼은 없습니다. 종목을 최종 저장하는 것은 사용자가 확인 후 수행합니다. 하루 첫 3회 AI 요청만 보정하고 이후에는 OCR만 적용합니다. 공급사 오류·서비스 전체 한도·연결 문제·동의 해제 시에도 OCR 결과를 유지하며 자동 재시도하지 않습니다. 85213의 계정별 제한 예외는 유지합니다.

동의는 이 브라우저의 계정별 localStorage에 버전과 함께 저장되며 체크를 해제하면 취소됩니다. 자동 보정 전에 원본 사진의 개인정보를 가리도록 안내합니다. 원본 사진·전체 OCR·금융정보는 전송하지 않고, 기존 서버 검증을 통과한 종목명 후보만 전송합니다. 계정·사진이 바뀌는 동안 도착한 이전 결과는 화면에 반영하지 않습니다.


## 하나의 일반 알림 편집기와 예시 템플릿 (2026-12-04)

기본 화면은 제목 입력, 판단 방향, 여섯 슬라이더(가격 평균 기간, RSI 기준, 짧은 평균 기간, 긴 평균 기간, 거래량 배수, ADX 기준)가 있는 하나의 편집기입니다. 상승·하락 설정을 동시에 나란히 표시하지 않습니다. 초기 제목은 비어 있고, 사용자가 직접 작성할 수 있습니다. 체크한 조건만 사용하고, 슬라이더를 움직이면 해당 조건이 켜집니다.

작은 템플릿 버튼은 편집기의 제목·방향·슬라이더 값·체크 상태를 예시로 채웁니다. 템플릿을 고른 뒤에도 제목과 모든 값을 자유롭게 수정할 수 있습니다. 템플릿별로 화면이나 슬라이더 종류를 바꾸지 않습니다.

- 상승 신호: 제목을 ‘상승 신호’로 채우고, 종가 > SMA20, SMA20 > SMA60, RSI(14) ≥ 55를 모두 확인합니다.
- 하락 신호: 제목을 ‘하락 신호’로 채우고, 종가 < SMA20, SMA20 < SMA60, RSI(14) ≤ 45를 모두 확인합니다.
- 거래량 동반 상승: 상승 신호의 세 조건 + 거래량이 이전 20거래일 평균의 1.5배 이상입니다.
- 긴 추세 확인: 종가 > SMA200, SMA50 > SMA200, RSI(14) ≥ 55를 모두 확인합니다.

이 값은 수정 가능한 예시이며 종목별 수익률 최적화가 검증된 값이 아닙니다. [Fidelity 기술적 분석 안내](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/what-is-technical-analysis)를 이동평균 설명에 참고했습니다.

등록 시 사용자가 고른 한 방향만 감시합니다. 선택한 모든 조건을 이전·현재 완료 일봉에서 비교해, 새로 모두 충족한 순간에만 기록합니다. 같은 상태가 이어지는 동안 반복하지 않고 벗어났다가 다시 충족하면 다시 기록할 수 있습니다. 필요한 데이터가 없으면 보류하며, 늦게 준비된 데이터로 재검사해도 같은 날 같은 방향을 중복 기록하지 않습니다. 완료 일봉을 사용하므로 장중 실시간 예측 기능은 아닙니다.

기본은 알림만 받기입니다. 선택적으로 가상 매매를 함께 켜면 편집기에 정한 같은 값을 반대 방향에도 적용하고, 상승 신호 후 가상 매수·하락 신호 후 가상 매도합니다. 이 동작과 가상 금액은 체크 시 별도로 설명합니다. 실제 주문은 하지 않습니다. 이전에 저장한 양방향 설정과 기존 가상 전략·기록은 유지됩니다.

화면 이름은 ‘샌드박스 · 가상 매매’이며 시뮬레이터 선택을 독립된 강조 영역에 표시합니다. 쉬운 이름에 RSI·단기/장기 SMA·거래량 배수·이격도 용어를 병기합니다. 템플릿은 개별 종목의 추세 조합 예시이며 시장 전체 국면 판정이나 통계적으로 입증된 최적값은 아닙니다. RSI와 SMA 원리는 Fidelity 공식 지표 안내를 참고했으며 55/45, 20/60, 1.5배 조합 자체는 별도 성과 검증을 하지 않았습니다. 기존 저장 전략은 변경하지 않습니다.

## 추세 강도·방향 확인 (2026-12-04)

새 템플릿은 기존 가격·SMA·RSI 조합에 Wilder ADX(14) ≥ 25와 DI 방향(+DI > −DI 상승 / −DI > +DI 하락)을 AND로 추가합니다. 거래량은 기본 상승·하락에서는 끄고 거래량 동반 예시에서만 1.5배 필터를 더합니다. ADX만으로 방향을 판단하지 않습니다. 네 예시 모두 동일한 편집기의 제목·방향·값을 채우며 사용자가 수정할 수 있습니다. 기본 빈 편집기는 가격 조건 하나만 켭니다.

시세 공급자의 실제 고가·저가·종가로 계산합니다. 기존 DB에 저가 컬럼을 추가하고 history_version 2까지 요청 예산을 지키며 순차 갱신합니다. 저가를 종가로 추정하지 않습니다. 연속 유효 일봉 28개로 ADX를 초기화하고 이전/현재 판정에 필요한 데이터가 없으면 보류합니다. 오래된 누락 구간 뒤에서도 충분한 연속 데이터가 있으면 계산을 복구합니다. 기존 저장 설정은 ADX가 꺼진 것으로 읽어 결과를 바꾸지 않습니다.

지표 해석 근거: [Fidelity DMI/ADX](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/dmi), [RSI](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/rsi), [SMA](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/sma). 임계값의 조합을 통계적으로 최적화하거나 상승·하락 확률을 산출한 것은 아닙니다. 시장 지수를 조회하는 국면 분류가 아니라 선택 종목의 추세 추정입니다.

일반 알림 예시는 RSI(14) ≤ 30 과매도 점검, RSI(14) ≥ 70 과매수 점검, 오늘을 제외한 이전 20일 평균 대비 거래량 ≥ 2배의 세 가지입니다. 각 카드에 이름과 실제 값, 해석 근거를 별도 더보기로 표시합니다. RSI는 전통적 해석 기준, 거래량 배수는 활동량 비교이며 방향 예측이나 통계적 유의성을 의미하지 않습니다.


## 매수·매도 룰과 시뮬레이터 분리: 현재 최종 구조 (2026-12-04)

이 구조는 위의 단방향 편집기·가상 매매 체크박스 설명을 대체합니다. 기본 ‘매수·매도 룰’은 제목과 여러 적용 종목, 독립적인 매수 조건·매도 조건을 한 레코드로 저장합니다. 한 편집기에서 매수/매도 탭으로 바꾸며 각각의 방향과 여섯 슬라이더·체크 상태를 따로 보관합니다. 저점 매수(RSI 이하)와 고점 매도(RSI 이상), 상승 추세 매수와 하락 추세 매도를 모두 지원하며 반대편 조건을 자동으로 대칭 복제하지 않습니다.

예시는 상승·하락 추세 조합(SMA20/60 + RSI55/45 + ADX25/DI), RSI 과매도·과매수 30/70, 종가의 SMA20 위/아래 상태 전환, 거래량 1.5배를 더한 추세 조합입니다. 각 버튼이 제목과 양쪽 예시를 채우고 사용자는 모두 수정할 수 있습니다. 체크한 모든 조건이 새로 충족되는 경우에만 매수 또는 매도 조건 충족을 기록·발송합니다. 보유 상태와 관계없이 두 조건을 각각 감시하고 실제 주문은 하지 않습니다.

‘가상 매매 시뮬레이터’는 독립된 탭입니다. 저장된 룰을 선택하면 서버가 이 계정의 원본 조건과 적용 종목을 그대로 복사합니다. 클라이언트가 추가로 보낸 다른 조건·종목을 복사에 사용하지 않습니다. 가상 금액만 지정하며 복사한 설정에 원본 룰 ID를 남깁니다. 등록 후 실제 시세로 조건을 확인하고, 이후 유효 시세로 가상 매수→가상 매도→손익을 기록합니다. 원본 룰과 시뮬레이터는 독립적으로 중지할 수 있습니다. 원본이 조건 알림을 보내며 새 시뮬레이션의 신호·체결 푸시는 중복 발송하지 않고 앱 기록에 보관합니다. 기존 가상 전략의 푸시 방식은 유지합니다. 룰과 시뮬레이션은 각각 최대 6개입니다.

등록한 룰은 여러 종목을 포함해도 카드 하나로 표시합니다. 일반 가격·지표 알림의 배치 등록에도 계정 내부 묶음 ID를 저장하고, 이전 기록은 동일 생성시각·조건을 기준으로 묶어 표시합니다. 같은 조건이더라도 서로 다른 시점의 개별 등록을 임의로 합치지 않습니다. 종목별 상태·충족 기록·개별 조작은 더보기 안에 있고, 룰 전체 중지는 소속 ID를 모두 검증한 뒤 한 트랜잭션으로 수행합니다. 화면의 감시 중 룰 개수는 종목 수나 가상 매매 수가 아니라 활성 룰 묶음 수입니다.


## 종목별 룰 · 개인 템플릿 · 평단가와 수익/손실 기준 (2026-12-04)

현재 UI는 매수·매도 룰과 가상 매매 두 탭입니다. 별도 가격/주가 상태 등록 메뉴와 복수 선택을 제거하고, 종목 하나씩 룰을 등록합니다. 과거 묶음 룰·시뮬레이터·알림 기록은 유지하고 과거 알림은 접힌 기록 영역에서 확인·중지할 수 있습니다. 기존 복수 종목 룰의 시뮬레이터 복사는 호환성을 위해 유지하지만 새로운 trade_rule 직접 등록은 서버에서도 종목 하나만 허용합니다.

개인 템플릿은 매수·매도 조건과 비율만 계정별 DB에 저장합니다(최대 20개). 종목·평단가·금액은 템플릿으로 복사하지 않습니다. 다른 종목에서 불러온 뒤 그 종목의 평단가를 별도로 확인합니다. 평균 매수가는 포트폴리오/OCR에 저장하지 않고 해당 룰의 선택 reference_average로만 보관합니다. 현재가로 평단을 추정하지 않습니다. 선택 종목의 최근 공유 시세를 가운데로 둔 −95~+95% 조절바와 정확한 숫자 입력을 제공하며, 종목이 바뀌면 통화·기준 시세·평단 확인을 초기화합니다. 화면 갱신 중 드래그 기준 시세를 임의로 이동하지 않습니다.

매도 조건에는 목표 상승률과 손실 한도를 선택할 수 있습니다. 평단 × (1+상승률/100), 평단 × (1−손실률/100)을 퍼센트와 가격으로 함께 표시합니다. 이 수익·손실 기준은 기술 지표와 별도로 OR 판단하여 손실 기준이 다른 지표 때문에 보류되지 않습니다. 공유 시세의 유효/최신 여부를 통과한 관측만 판정합니다. Decimal로 정확한 경계 가격을 비교하고, 도달 상태를 DB에 기록하므로 재시작·동일 구간 반복 조회 시 중복 알림을 보내지 않습니다. 기준 안으로 돌아온 뒤 다시 도달하면 새 기록을 남깁니다. 푸시에는 기준 퍼센트·가격·관측 가격·시각을 포함합니다.

시뮬레이터는 수동 평단가를 쓰지 않고 실제 가상 매수의 취득원가/수량으로 평단을 계산합니다. 실제 가상 체결 전에는 목표 가격을 표시하지 않습니다. 수익·손실 신호를 확인한 이후 새로 받은 유효 시세로 가상 매도하며, 보유하지 않은 상태에서 가상 매도하지 않습니다. 거래 수수료는 기존 방침대로 0입니다. 이 테스트의 예시 수익률은 실제 시장 성과 검증이 아닙니다.


## 예시 투자룰과 내 투자룰 추가 (2026-12-04)

기존 네 예시는 그대로 ‘예시 투자룰’ 아래 둡니다. ‘내 투자룰 추가’를 누르면 새 이름과 매수·매도 조건을 작성하는 영역이 열립니다. 작성 중에는 종목 알림 등록 대신 개인 투자룰 저장을 사용하며, 이름 입력에서 Enter를 눌러도 템플릿만 저장합니다. 저장한 투자룰은 내 계정 목록에서 선택·불러올 수 있습니다. 취소하면 새 작성 내용을 초기화하며 기존 저장 항목은 그대로 유지합니다.

평단가 대비 상승·하락 알림 두 슬라이더는 평단가 바로 아래에서 매수/매도 탭과 관계없이 항상 표시합니다. 이 설정은 매도 알림 기준에만 적용됩니다. 매수 조건을 편집하는 동안 조정해도 매도 쪽에 저장되며, 탭을 바꿔도 비율·체크 상태가 초기화되지 않습니다. 퍼센트와 반영 가격은 함께 표시하고, 개인 투자룰 저장에는 평단가가 필요하지 않지만 종목 알림 등록 시 수익·손실 기준을 켰다면 평단가를 확인해야 합니다.


## 목록 우선 화면과 등록 후 시뮬레이션 선택 (2026-12-05)

기존 항목이 있으면 각 탭의 첫 화면에서 등록한 룰 또는 진행 중인 시뮬레이션 목록을 표시합니다. ‘새 룰 등록’/‘시뮬레이션 추가’를 눌러야 생성 화면이 열리고, 항목의 기록 버튼은 별도 상세 화면으로 전환합니다. 목록·상세에서는 설정 폼과 상단 중복 통계·안내를 숨겨 스크롤을 줄입니다. 기존 기록은 삭제하거나 재작성하지 않습니다.

새 룰 작성은 종목 선택 → 예시/개인 투자룰 선택 → 간단한 조건 요약 확인·등록 흐름입니다. 지표 슬라이더와 방향·이름 수정은 기본적으로 접힌 ‘세부 조건 수정’ 안에 있습니다. 개인 투자룰을 새로 작성할 때에는 세부 편집기를 열어줍니다. 상승/하락 비율과 목표 가격은 평단가 아래에서 계속 확인할 수 있습니다.

룰 등록 직후 ‘이 룰로 가상 매매도 시작할까요?’를 표시합니다. 동의하면 방금 저장한 서버 룰 ID로 기존 소유권 검증 복사 API를 호출하여 동일 종목·동일 조건으로 새 시뮬레이션을 만듭니다. 거절하면 원본 알림 룰만 유지합니다. 이전 전략·체결·손익에 대한 UPDATE/DELETE나 스키마 변경은 없습니다. 기존 기록 보존 회귀 테스트와 실제 85213 계정의 수정 전 JSON 사본을 비교합니다.

### Inline personal templates and directional examples
Saved personal templates now appear as name buttons alongside built-in examples, scoped to the signed-in account. The rise example combines SMA20/SMA60, RSI >=55 and ADX >=25 with +DI dominance on entry; the fall example applies the mirrored RSI <=45 and -DI combination on exit. The opposite side uses the SMA20 recovery/breakdown condition. These editable examples are not empirically optimized or a guarantee of returns. Existing saved rule and trade records are unchanged.

### Select indicators before editing sliders
The buy/sell editor offers a single metric picker and shows only enabled metric cards in a vertical stack. A new personal template starts without technical metrics, while example presets load their selections and thresholds together. Deselecting a metric excludes it from the rule while retaining its draft threshold. Reference-average exit bands automatically reveal and enable the average-price prerequisite; the stored quote is only an editable starting value, not the users actual cost basis. RSI14, previous20-day volume and ADX/DI dependencies remain explicit. UI-only change; no existing stored strategies or events are modified.

### Historical signal replay and recorded-trade chart
After a buy/sell rule is registered, a dismissible modal replays the last calendar year of stored daily closes, using the saved rule and warm-up bars with the same technical signal engine. A yellow character follows the drawn line; persistent clustered callouts retain every signal in an accessible date list. Pause, seek, replay and show-all controls are provided, and reduced-motion users start paused. Return bands use the saved fixed reference average and daily closes, so this is an illustrative historical notification replay, not intraday execution or return performance. No push, position, strategy or trade event is created by replay.

Simulator detail charts use only the owned strategy and stock's actual persisted signal/fill events, including observed timestamps, and start at the latest stored daily close. They are explicitly distinguished from recalculated historical signals. The authenticated `/api/paper/replay` route is account-scoped, rate-limited and serialized for bounded calculation concurrency. No schema migration or existing-data rewrite is required.

### Replay virtual assets and expanded condition editing
Historical replay starts with KRW1,000,000 or USD1,000. At signal-day closes it buys with available cash and sells the entire virtual position, supports fractional units and zero costs, skips duplicate buys/empty sells and conflicting same-day signals, and marks held shares to each daily close. Decimal calculations supply a per-day and per-event account path without changing live paper trading records. A top completion banner shows final assets and return. Original Web Audio background music is opt-in, stops on pause, completion, hidden page or close, and uses no external audio service. Historical signal selection seeks both the chart and the account to that day.

The metric picker is always expanded while creating a rule; examples load selection and thresholds together. The redundant global direction question is hidden. Existing preset direction is retained and explained directly on each selected indicator (above/below or RSI threshold). Registered record lists remain separate from creation.

### Rule revision and split execution
Rule cards no longer inherit a selected style from the server's most recent strategy. Their actions open the chosen rule's detail, simulator source or a revision draft. Revision copies the account-owned saved parameters and optional reference average; registration always creates a separate rule and leaves the original settings and history untouched. One monitored stock is displayed directly; multiple stocks retain an expandable list. Action buttons and paired signal counters use consistent grid alignment and stronger borders.

Each buy/sell side supports 1–5 parts (default1). Each fresh condition transition contributes one tranche, rather than repeatedly trading while a condition remains true. Buy tranches divide the available cash at the beginning of a buy cycle; sell tranches divide the shares held when the sell cycle begins. A new buy after a partial sell starts a new cash allocation cycle. The same Decimal execution helper powers historical replay and forward simulation. Forward allocation state is persisted transactionally with the fill in account-scoped app_settings, survives restart and never places brokerage orders. Simultaneous buy/sell conditions are recorded without a simulated fill. Existing saved configs without parts retain one-part behavior and are not rewritten.

### 100 supported symbols, hourly shared quotes, and grouped rules
The supported universe now contains 50 Korean and 50 US-listed companies; portfolio registration accepts up to100 supported names. Requests remain globally spaced by10seconds, with region-specific opening staggering and an hourly quote cadence during regular trading. Daily history still refreshes after settlement. Old cached quote age is not reclassified as actionable: between planned hourly reads the UI says scheduled, while rule evaluation still requires a fresh eligible quote. New symbols warm their price/history caches progressively; no fabricated data is substituted.

Multiple portfolio stocks can be checked and saved under one buy/sell-rule identity. The simulator copies the entire group and keeps independent positions/currencies. When more than one stock is selected the editor clears/disables reference-average and return-band inputs; the server also rejects grouped reference-average return rules. One-stock selection enables those controls again. Revision restores every stock in a saved group. Replay dialogs can switch among the owned group stocks.

Market chart output is initially hidden and consumes no blank canvas height. Changing a symbol before clicking Chart does not create the output area. Clicking Chart or following an explicit chart action reveals the chart and stored-data results.


### Optional buy/sell conditions and independent example loading (2026-12-06)
This supersedes the mandatory-both registration behavior and paired preset loading described above. Creation starts with neither side selected. Choose buy or sell, then load an example or a personal template into that side only; the other side and a manually edited title remain intact. Either side alone can be registered for alerts or saved as a personal template. At least one directional condition is required; volume alone remains invalid. Clear-side removes only that side. Both sides are required only for copying into a virtual trading simulator. Existing paired strategies, events and allocation state are not rewritten.

Historical replay of a one-sided rule shows notification signals without hypothetical asset performance. Paired rules retain the asset/trade simulation and simulator offer. Replay music is enabled by default, primes audio on the registration gesture and offers a BGM-off button; browser playback restrictions still apply. Music stops on pause, completion, hidden page or close. Chart selection and playback controls share aligned heights, with a two-column mobile layout. Dashboard status values have aligned centered rows and portfolio cards remain two columns.


### Rule confidence and isolated diagnostics (2026-12-06)
Rule positions expose persisted per-channel monitor observations: evaluator timestamp, daily-close/quote timestamp, fresh buy/sell transition or deferred reason. These records live in account-scoped app_settings and do not replace historical events. Schedule hints use the shared feed's actual next quote/history timestamps; they are estimates, not notification promises. Existing rules without observations explicitly wait for their next evaluation rather than receiving invented backfilled checks.

One-sided rule cards offer adding the missing side into a new draft, preserving the original rule/history. Preset titles follow the selected side and actual thresholds (RSI <=30 on buy, >=70 on sell). Historical virtual paths include trade count, completed flat-to-flat exits and equity peak-to-trough maximum drawdown, with warnings for fewer than three completed cycles, short history, and fixed current reference-average values applied to the past. These are descriptive, not evidence of predictive alpha.

The authenticated existing push-test route accepts the fixed `rule-flow` diagnostic scenario, limited to once per minute with a subscribed current device. TEST-KR uses synthetic closes in a disposable SQLite database with an explicitly empty remote URL, independent of market cache and user portfolios. It registers buy-only and sell-only rules through the actual Paper engine, verifies one persisted signal per side and duplicate suppression after reopening the DB, then queues clearly labeled test notifications for this account's eligible devices through the normal push delivery service. No synthetic symbol is added to the public universe, and no user rule, fill or market price is modified. The account-private last report includes push-service acceptance separately from device receipt; human confirmation is still required for actual reception. This validates the condition-to-delivery pipeline, not live data availability or device background behavior over time.


### Saved-rule presentation replay with real pushes (2026-12-06)
After rule registration, the explicit last-year notification-test button opens settings for that saved rule: stock, screen-only or actual pushes, automatic/paused/full-result playback, and speed. The former separate presentation picker in Alerts is removed; the normal connection-test button only sends its original connection notification. Screen-only mode is the default and calls the read-only replay API without creating a push run. Saved-rule mode reuses the read-only last-year replay engine on actual cached daily bars, with prior bars retained for indicator warm-up. It snapshots the result into one account-private presentation setting with a random run token and 15-minute validity. Zero signals stay zero; no example signal or return is inserted. Group rules pick one owned stock for each run.

As the character crosses events, the client requests only server-selected IDs. The server resolves their dates, prices, descriptions and negative push IDs from the owned snapshot; arbitrary payloads, symbols and cross-account tokens are rejected. The normal Push.queue uniqueness and delivery worker handle real presentation notifications to existing eligible devices. Rewind/replay/finish cannot duplicate the same run's notification. Closing stops subsequent client-triggered sends; already queued deliveries may still arrive. A new run is limited to once per minute and requires a subscribed initiating device. All signals are plotted; pushes can be capped at4,8 or20 representative signals across direction and date to bound presentation traffic. This limit and notification delivery delay are explicit in the picker and replay note.

Completion reports the source window/bars, buy/sell signals, virtual performance when both sides exist, drawdown and account-scoped accepted/pending/failed device deliveries. Acceptance does not establish physical receipt. No presentation writes are made to actual market data, user holdings, registered rules, positions or trade events. Pixel-art SVG character frames, uneaten dots, an arcade score and signal toast are code-native graphics without external assets. The chart comes before asset details so animation appears earlier on phones.


The post-registration chart no longer starts automatically. The same historical-test settings entry is used from the saved rule detail, avoiding duplicate replay flows. Both screen-only and actual-push modes render the pixel chart and a completion report; only explicit actual-push selection creates a presentation snapshot and queues notifications. Paused mode sends nothing before playback/seek; full-result mode intentionally reveals all signals and queues the selected push subset. Saved rules and notifications remain independent of the display.


### Guided rule creation and aligned responsive cards (2026-12-06)
Rule creation now shows one stage at a time: stock selection, buy/sell/both purpose, example or direct start, metric controls and final review. Paired rules guide buy template/edit first, then sell template/edit, with independently retained values. Previous navigation keeps drafts. Purpose changes explicitly remove the unselected side from the draft only. Direct creation starts that side with no technical indicators and exposes its above/below direction; templates preserve their saved directional meaning. A per-side enabled check prevents continuing with no selected condition; registration is available only on final review. Exact thresholds can be expanded there and the full draft can also be saved as a private personal template.

Saved-rule revisions open at review and register as a new rule, leaving the original rule and trade/event history intact. Adding a missing side resumes the appropriate template step. Existing grouped stocks and the single-stock-only average dependency are unchanged. The stock picker, purpose cards and examples share consistent grids; previous/next/register actions have equal 48px rows. PC purpose choices use three columns, phone choices stack, and phone template choices use two equal columns with 90px minimum height. Hidden steps consume no layout space. Historical testing, simulation copying and normal push validation retain their existing routes.

### Product design, recoverable deletion and pre-registration testing (2026-12-06)

The latest design uses separate visual roles for choice cards, primary navigation, preview and management actions. Buy/sell cards have mint/coral icons; paired conditions use blue. Examples include code-native SVG icons, concise descriptions and separate delete controls. Stock names lead registered cards and detail headings, with rule names secondary. Mobile final registration reads “룰 등록하기” without splitting across lines. Repeated creation metadata is hidden to reduce scrolling. Inspiration: the icon/content/action separation in [Toss Design System ListRow](https://tossmini-docs.toss.im/tds-mobile/components/ListRow/list-row-components/). Phone purpose choices now use two columns with the paired option across both columns, superseding the stacked layout above.

“팩맨으로 현재 조건 테스트” is available while editing and reviewing, before saving. `/api/paper/draft-replay` validates the draft and owned stocks, then reuses the cached daily-history engine without saving a rule, position or trade. Returning to editing retains the thresholds. The same settings support screen-only testing by default and explicitly selected dated test pushes; paired conditions can show virtual assets, while one-sided rules show signals only. Registration does not automatically open a replay. Local browser checks covered the wizard, draft preview/return and responsive layouts; fixture prices are only local test data.

Rules and simulators can be moved to an account-private trash and restored, remaining stopped after restoration. Configurations, signal/fill event rows, positions and independent simulator copies are retained; pending actions are stopped, and queued event pushes are cancelled where still pending. Already accepted pushes cannot be recalled. Deleted rules are excluded from monitoring, normal history, replay and simulator-copy entry points. Built-in examples can be hidden per account and restored; personal templates also use recoverable removal. Removing a template never changes saved rules. No schema migration or permanent record deletion is introduced. Unit and HTTP tests cover ownership, preservation, restoration, template isolation and draft previews.


### Signal Quest arcade identity (2026-12-06)

The whole app now shares a navy, cream and yellow arcade visual system: a pixel traveller brand mark, mint companion, subtle pellet background, outlined collection cards and tactile action buttons. The login illustration is an original code-native SVG; interface labels remain Korean and data text uses the normal readable system font. The same tokens cover portfolio capture, holdings, metrics, rule creation, templates, sliders, history, alerts, chart controls and replay dialogs. Reduced-motion preferences disable decorative movement. The PWA name stays 핀테크; favicon, Apple touch icon and 192/512 installation icons use the new pixel identity, with versioned manifest icon URLs.

Decorative assets are served through a fixed SVG allowlist entry. Theme CSS stays in the existing hashed inline style, retaining the current CSP policy. No external fonts, image services or tracking requests are added. Browser review covered desktop and 320/390px layouts, draft preview/return, mobile navigation and the replay modal; JavaScript suites and the HTML/security-header test pass.

Choice cards now reserve at least 12–16px of horizontal content inset, with separate checkbox gaps; selects reserve right space for their native arrow. Narrow 320px screens use a single column for stock/metric choices to keep long labels away from borders. Template descriptions and action labels have explicit multiline padding.


### Manual portfolio picker and completed-test feedback (2026-12-07)

Portfolio import now prominently offers “지원 종목에서 선택” alongside capture. The dialog searches supported names, aliases and codes, filters domestic/US stocks, retains multiple selections across filters and labels existing holdings as registered. Saving merges new symbol-only entries through the existing authenticated holdings route; existing holdings, rules and trading records remain. No quote API request is initiated by selecting stocks.

Completing a registered rule’s historical replay opens a dismissible satisfaction dialog: 별로예요 / 보통이에요 / 좋아요 and an optional feature request (up to 1,000 characters). Draft previews and actual-record charts do not prompt. A completion guard prevents repeated prompts on rewind/finish within the same loaded test; a new test can be evaluated again. Closing or “다음에 할게요” submits nothing.

The authenticated, origin-protected and rate-limited `/api/rule-feedback` validates owned rule/stock, rating and UUID, then stores an account-scoped `rule_feedback` record with server time. Identical retries are idempotent; changing an already submitted payload is rejected. The table is included in the existing backup allowlist, and rule removal preserves responses. Feedback contains no capture, quantity, average cost or return data. Local UI testing confirmed mixed-market registration, response persistence, 320px layout, no repeated survey, and no draft-preview survey. Python suite: 184 tests, 20 integration skips; all JavaScript suites pass.
