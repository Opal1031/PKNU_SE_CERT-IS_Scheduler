# CERT-IS 백엔드

Python + FastAPI + SQLAlchemy(MySQL) + JWT. API 목록과 권한 규칙은 [docs/backend/API.md](../docs/backend/API.md), 테이블 설계는 [docs/backend/ERD.md](../docs/backend/ERD.md)에 있다.

## 실행 방법

### 1) Docker로 MySQL까지 한 번에 (권장)

저장소 루트에서:

```bash
docker compose up --build
```

- API 문서(Swagger): http://127.0.0.1:8000/docs
- 처음 시작할 때 테이블을 만들고 샘플 계정·활동을 넣는다(이미 있으면 건너뜀).
- 데이터를 처음부터 다시 만들려면 `docker compose down -v` 후 다시 실행.

### 2) Python만으로 빠르게 (SQLite)

Python 3.11 이상.

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
python -m app.seed               # cert_is.db 파일에 테이블·샘플 생성
uvicorn app.main:app --reload    # http://127.0.0.1:8000/docs
```

## 샘플 계정

비밀번호는 모두 `certis1234!` (환경 변수 `SEED_PASSWORD`로 변경 가능).

| 아이디 | 이름 | 역할 | 비고 |
|---|---|---|---|
| admin | 운영진 | 임원진 | 계정 관리·전체 활동 조회 가능 |
| minseo | 민서 | 일반부원 | CERT-IS 통합 관리·웹 취약점 연구 팀장 |
| hyerim | 혜림 | 일반부원 | 네트워크 보안 팀장 |
| yeonwoo | 연우 | 일반부원 | 침해 대응 연구·암호학 기초 팀장 |
| kitae | 기태 | 일반부원 | |

Swagger에서 확인하는 순서: `POST /api/auth/login` 실행 → 응답의 `accessToken` 복사 → 오른쪽 위 **Authorize**에 붙여 넣기 → 다른 API 호출.

## 테스트

```bash
cd backend
pytest            # 메모리 SQLite
ruff check .      # 코드 검사
```

`TEST_DATABASE_URL=mysql+pymysql://...`를 지정하면 같은 테스트를 MySQL에서 실행한다. GitHub Actions(CI)는 SQLite와 MySQL 8.0 두 번 모두 실행한다.

| 파일 | 확인하는 내용 |
|---|---|
| tests/test_security.py | 비밀번호 해시·검증, 토큰 만료·위조·`alg=none` 거부 |
| tests/test_permissions.py | 임원진/일반부원 × 팀장/팀원/미참여 권한 규칙 |
| tests/test_auth_api.py | 로그인, `/me`, 역할 변경·비활성화의 즉시 반영 |
| tests/test_users_api.py | 임원진 전용 계정 관리·비밀번호 초기화, 입력 검증, 비밀번호 변경 |
| tests/test_workspaces_api.py | 활동 조회 권한, 구성원/팀장 전용 의존성 |
| tests/test_schema.py | 전체 테이블 등록, MySQL DDL 변환, 예약 슬롯 중복 차단 |
| tests/test_config.py | 호스팅 DB 접속 주소(`ssl-mode`) 변환, CA 인증서 값 읽기 |

## 코드 구조

```text
backend/app
├─ main.py              앱 생성, CORS, 라우터 등록, /api/health
├─ core/
│  ├─ config.py         환경 변수 설정(DATABASE_URL, JWT_SECRET, CORS_ORIGINS …)
│  ├─ security.py       비밀번호 해시(scrypt), JWT 발급·검증
│  └─ permissions.py    권한 규칙(순수 함수) — 프론트 model.ts와 같은 규칙
├─ db/                  SQLAlchemy Base, 엔진·세션
├─ models/              테이블 정의(ERD)
├─ schemas/             요청·응답 형식(Pydantic, camelCase)
├─ api/
│  ├─ deps.py           로그인 사용자·임원진·활동 권한 의존성 → 401/403/404
│  └─ routes/           auth, users, admin, workspaces
└─ seed.py              테이블 생성 + 샘플 데이터
```

## 환경 변수

`.env.example` 참고. 운영 배포(`APP_ENV=production`)에서는 `JWT_SECRET`을 바꾸지 않으면 서버가 시작되지 않는다.

AI 설문(대화형 설문·후속 질문)에는 서버의 `OPENAI_API_KEY`가 필요하다. 모델은 `OPENAI_MODEL`(기본 `gpt-4o-mini`), 응답 대기 상한은 `OPENAI_TIMEOUT_SECONDS`(기본 20초)로 지정하며 모두 `app/core/config.py`의 `settings`에서 읽는다. 사용자 한 명이 하루(한국 시각 자정 기준)에 쓸 수 있는 AI 호출 수는 `AI_DAILY_LIMIT`(기본 60, 대화형 설문 한 번에 6~9회)이고, 넘으면 429를 돌려준다. 답을 받은 호출만 `audit_logs`에 `AI 설문 문항`·`AI 설문 질문`으로 남겨 센다. 로컬에서는 `backend/.env.example`을 복사한 뒤 `uvicorn app.main:app --reload --env-file .env`로 실행한다. 배포에서는 서버 환경 변수에만 키를 넣는다. 키가 없으면 AI 호출은 503이고 화면은 기본 15문항 설문으로 진행한다.

| 파일 | 역할 |
|---|---|
| `app/ai/QUESTION_SKILL.md` | 대화형 설문 지침: 다음 질문 만드는 법, 끝내는 때, 추천 기준. 고치면 코드 변경 없이 질문 방식이 바뀐다 |
| `app/ai/SKILL.md` | 후속 질문 답변 지침과 예시 질문 |
| `app/survey_data.json` | 기본 15문항과 분야 가중치(AI를 쓸 수 없을 때의 대안) |

OpenAI로 전송되는 자료: 대화형 설문의 질문·선택지·답과 추천 결과(또는 기본 설문의 문항·선택값·가중치·점수), 후속 질문, 현재 화면의 미완료 활동 최대 100개의 이름·유형·분야·상태·목표·참여 여부. 구성원 이름과 내부 대화는 보내지 않는다. 활동 목록은 화면 자료이므로 서버 DB의 최신 정보나 실제 모집 여부를 확인한 자료로 취급하지 않는다. 호출에 따른 API 요금이 발생할 수 있다.

## 배포 (Vercel + Aiven)

프론트엔드와 같은 Vercel 프로젝트에서 FastAPI가 서버리스 함수로 실행된다(루트 `vercel.json`의 `backend` 서비스, 진입점 `app.main:app`). `https://cert-is.vercel.app/api/…`와 `/docs`가 이 서버로 연결된다. DB는 Aiven 무료 MySQL이다.

| Vercel 환경 변수 | 값 |
|---|---|
| `DATABASE_URL` | Aiven 콘솔의 Service URI에서 DB 이름(`/defaultdb`)만 `/certis`로 바꾼 값(`mysql://…/certis?ssl-mode=REQUIRED`). 서버가 PyMySQL 형식으로 바꾸고 TLS로 접속함 |
| `DATABASE_SSL_CA` | Aiven 콘솔의 CA certificate(PEM) 내용. DB 서버 인증서 확인에 사용 |
| `JWT_SECRET` | 32자 이상 무작위 값: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `APP_ENV` | `production` |
| `SEED_PASSWORD` | (선택) 샘플 계정 비밀번호. 지정하지 않으면 `certis1234!` |
| `OPENAI_API_KEY` | AI 설문 후속 질문용 OpenAI 키. 없으면 후속 질문만 503(나머지 기능은 그대로) |
| `AI_DAILY_LIMIT` | (선택) 사용자별 하루 AI 호출 수(설문 문항 + 후속 질문). 기본 60 |

- 배포 빌드는 DB에 접속하지 않는다. 테이블·샘플 계정은 서버 기동 시 `app.seed.ensure_initialized()`가 한 번 만들고, 실패하면(= DB가 꺼져 있으면) 조용히 건너뛴 뒤 다음 요청에서 다시 시도한다. Aiven 무료 플랜은 한동안 쓰지 않으면 꺼지므로, 다시 켜고 `/api/health`를 한 번 호출하면 복구된다.
- Vercel은 `pyproject.toml`의 `dependencies`로 패키지를 설치한다. `requirements.txt`를 바꾸면 이 목록도 같이 바꾼다(`tests/test_config.py`가 두 목록이 같은지 확인).
- 미리보기(PR) 배포도 같은 DB를 사용한다.
- Aiven 무료 플랜은 오래 쓰지 않으면 꺼질 수 있다. 이때 API가 500 오류를 내므로 Aiven 콘솔에서 서비스를 다시 켠다.

### DB 백업 (`scripts/backup_db.py`)

Aiven 무료 MySQL은 자동 백업이 없고 **2026-12-21에 데이터와 함께 삭제**된다. 운영 DB 전체(테이블 구조 + 모든 행)를 SQL 파일 하나로 내려받는다. 읽기만 하며 `mysqldump` 없이 백엔드 Python 환경만 있으면 된다.

```bash
cd backend
export DATABASE_URL='mysql://avnadmin:비밀번호@호스트:포트/certis?ssl-mode=REQUIRED'   # Aiven Service URI
export DATABASE_SSL_CA="$(cat ~/Downloads/ca.pem)"                                    # Aiven CA certificate
python scripts/backup_db.py          # backend/backups/certis-날짜-시각.sql 로 저장, 행 수 자동 확인
unset DATABASE_URL DATABASE_SSL_CA
```

- 끝에 `확인 완료`가 나오면 파일의 행 수가 DB와 같다는 뜻이다.
- 파일에 비밀번호 해시와 회원 정보가 들어 있다. `backups/`는 git에서 제외되어 있으니 다른 곳에 올리지 않는다.
- 복원(빈 MySQL DB에): `mysql -h 호스트 -P 포트 -u 사용자 -p --ssl-ca=ca.pem DB이름 < backups/certis-….sql`. 파일 맨 앞에서 같은 이름의 테이블을 지우고 다시 만든다.

### 점검용 활동 정리 (`scripts/cleanup_workspaces.py`)

API에는 활동 삭제가 없고 보관만 있다. 점검·시연 준비 중에 만든 활동을 운영 DB에서 완전히 지울 때 쓴다. 기본은 **지울 내용을 보여 주기만** 하고, `--apply`를 붙여야 실제로 지운다.

```bash
cd backend
python scripts/cleanup_workspaces.py --id 6 --id 7           # 지울 활동과 함께 지워질 행 수 확인
python scripts/cleanup_workspaces.py --id 6 --id 7 --apply   # 한 트랜잭션으로 삭제
```

- 활동 ID를 직접 지정해야 하고, 이름이 `-삭제예정`으로 끝나는 활동만 지운다(다른 활동은 `--any-name` 필요).
- 방·메시지·회의록·이력·태그·일정·예약(취소 포함)·구성원·참가 신청을 함께 지운다.
- DB 주소는 환경 변수 `DATABASE_URL`(없으면 `backend/.env`)을 쓴다. 지우기 전에 위의 백업을 받아 둔다.
