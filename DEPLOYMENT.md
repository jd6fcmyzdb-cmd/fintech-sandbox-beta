# 개인 비공개 베타 배포

Expo 웹 화면과 FastAPI를 하나의 Docker 서비스로 제공합니다. SQLite 데이터베이스는 `/app/data`에 저장하고, Render 영구 디스크를 같은 위치에 연결합니다. 한 개의 웹 인스턴스가 API와 1시간 간격 시세 감시를 함께 실행합니다.

## 배포 전

1. 코드를 비공개 GitHub 저장소에 올리고 Render 계정에서 저장소를 연결합니다. 이 작업 폴더에는 아직 Git 원격 저장소가 설정되어 있지 않습니다.
2. Render에서 `render.yaml` Blueprint를 선택합니다. 서울과 가까운 Singapore 리전을 사용하며, Docker 서비스와 1GB 영구 디스크 구성을 만듭니다.
3. `APP_LOGIN_PASSWORD`에 비공개 접속 암호를 설정합니다. `APP_SESSION_SECRET`은 Render가 생성합니다. 로그인 토큰은 30일 후 만료됩니다.
4. OCR을 사용할 경우에만 기존 Gemini 키를 `GEMINI_API_KEY`에 입력합니다. 키는 Expo 클라이언트 번들에 넣지 않습니다.
5. Render 배포 완료 후 HTTPS 서비스 주소를 Expo 네이티브 앱의 `EXPO_PUBLIC_API_URL`로 설정해 앱 빌드를 만듭니다. 웹 앱은 같은 서비스 주소를 자동으로 사용합니다.

처음 로그인하는 기기의 포트폴리오는 비어 있는 서버 DB로 자동 이전되고, 이후 변경 내용은 서버에 저장됩니다. 기존 로컬 샌드박스 룰과 기록은 자동으로 원격에 복사되지 않습니다. 새 서비스에 룰을 만들기 전에 `python transfer_sandbox.py https://배포된-서비스.onrender.com`을 실행하면 로컬 API의 룰·이벤트·판단 로그를 비어 있는 원격 데이터베이스로 옮깁니다. 원본 서버가 `8000`이 아니면 스크립트가 주소를 물어봅니다. 복원은 데이터베이스가 비어 있을 때만 허용됩니다.

## 로컬 Docker 실행

1. `.env.example`을 `.env`로 복사합니다.
2. `APP_LOGIN_PASSWORD`를 직접 설정하고, `APP_SESSION_SECRET`은 `python -c "import secrets; print(secrets.token_urlsafe(48))"` 출력값으로 바꿉니다.
3. 필요한 경우 Gemini 키를 `.env.local`에 둡니다. 이 파일은 이미지 빌드에서 제외됩니다.
4. `docker compose up --build`를 실행하고 `http://localhost:8002/`을 엽니다.

## Android 베타 빌드

앱은 Android 네이티브 입력창과 슬라이더를 사용합니다. 개발 중 Android 기기와 컴퓨터를 같은 Wi-Fi에 연결하면 Expo 개발 서버 주소를 통해 백엔드 `8002` 포트에 접속합니다. Windows 방화벽이 막으면 해당 포트의 로컬 네트워크 연결을 허용해야 합니다.

설치형 APK는 백엔드 주소가 기기에 고정되므로, 먼저 Render 등에서 HTTPS 백엔드를 배포한 뒤 Expo 프로젝트의 `preview`와 `production` 환경에 `EXPO_PUBLIC_API_URL`을 등록하세요. EAS CLI를 로그인·프로젝트 연결한 뒤 아래처럼 설정하고 빌드할 수 있습니다.

```bash
npx eas-cli@latest env:set --name EXPO_PUBLIC_API_URL --value https://배포주소 --environment preview --visibility plaintext
npx eas-cli@latest env:set --name EXPO_PUBLIC_API_URL --value https://배포주소 --environment production --visibility plaintext
npx eas-cli@latest build --platform android --profile preview
```

`preview` 프로필은 내부 공유용 APK, `production` 프로필은 스토어용 Android App Bundle을 만듭니다. 앱 패키지 ID는 `com.fintechsandbox.portfolio`이며, 스토어 등록 시 고유성을 확인해야 합니다.

포트폴리오 종목을 직접 등록하거나 캡처를 반영하면 서버가 우선 해당 티커의 시세를 조회합니다. 매입 단가를 비워 두면 등록 시점 시세를 기준가로 기록하고, 입력한 매입 단가는 그대로 보존합니다. 서버는 감시 주기마다 포트폴리오 종목의 현재가를 갱신해 저장하고, 열린 앱은 최신 가격과 계산된 수익률을 동기화합니다. 시세를 확인하지 못하면 마지막 가격을 유지하고 종목에 갱신 오류를 표시합니다.

Docker Compose는 SQLite를 named volume에 저장합니다. 백업은 `docker compose exec fintech-sandbox python -c "import sqlite3; c=sqlite3.connect('/app/data/sandbox_monitor.db'); c.execute('PRAGMA wal_checkpoint(FULL)'); c.close()"` 실행 후 Docker volume을 백업하면 됩니다.

## 실제 알림 채널

앱 화면 알림은 앱을 열어 두었을 때 표시됩니다. 서버에서 Telegram으로도 신호를 보내려면 Render 환경 변수 `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`를 설정하세요. 비워 두면 앱 내 알림만 사용합니다. `알림 테스트` 버튼은 설정된 경우 Telegram에도 실제 테스트 메시지를 보냅니다. 전송 결과는 전략 판단 로그에 남습니다.

## 운영 한계

- 감시는 읽기 전용이며 증권 계좌 주문을 전송하지 않습니다.
- 현재 실시간 참고 시세 출처는 Yahoo Finance 비공식 차트 엔드포인트입니다. 공개 상용 서비스로 확대하기 전에는 사용 약관과 실시간 데이터 제공 계약을 별도로 확인해야 합니다.
- SQLite 영구 디스크 구성이므로 서비스는 한 인스턴스로 운영합니다. 여러 인스턴스로 수평 확장하기 전에는 관리형 데이터베이스와 외부 작업 큐로 옮겨야 합니다.
- Render 무료 웹 서비스는 유휴 시 중지되고 로컬 파일도 사라지므로 연속 감시와 영구 저장에 사용할 수 없습니다. 이 Blueprint는 영구 디스크가 가능한 유료 웹 서비스로 설정했습니다.
