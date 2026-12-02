# 좌판장터 (jampan-market)

리니지·데카론 개인상점(좌판) 분위기의 **링크 마켓**.
사업자가 카테고리를 고르고 스토어 링크를 한 줄 홍보 문구와 함께 올리면,
손님은 좌판을 눌러 **바로 그 스토어로 입장**합니다. 결제·배송은 각 스토어에서 일어납니다.

- **화면 (GitHub Pages, 무료)**: <https://rubycherrypapa.github.io/jampan-market/>
- **API (오라클 서버, 무료)**: `https://129-203-181-176.sslip.io/market-api`

## 한 줄 설치 (오라클 서버)

```bash
curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/jampan-market/main/server/install.sh | sudo bash
```

> `jampan-market` 저장소가 아직 없을 때는 같은 파일이 `rcj-dashboard` 저장소 하위에도 있습니다.
> ```bash
> curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/rcj-dashboard/main/jampan-market/server/install.sh | sudo bash
> ```
> (install.sh 는 두 주소를 차례로 시도하므로 어느 쪽으로 실행해도 됩니다)

설치 스크립트가 하는 일

1. `/opt/jampan-api` 에 API 설치 · `.venv` 구성
2. `jampan-api.service` 등록 (127.0.0.1:8001, 부팅 시 자동 시작)
3. 기존 Caddyfile 의 **사이트 블록 안에 `/market-api/*` 프록시만 덧붙임**
   - `/opt/rcj-api`, `rcj-api.service`, 루트(`/`) 경로는 건드리지 않습니다.
   - 수정 전 백업 → `caddy validate` → 실패하면 자동 원복 → reload
4. `https://<도메인>/market-api/health` 로 동작 확인

설치 중 관리자 PIN 을 묻습니다(엔터를 치면 임의의 6자리가 생성됩니다). 국세청 API 키는 나중에 넣어도 됩니다.

## 기능

### 회원
| 구분 | 가입 정보 | 할 수 있는 일 |
|---|---|---|
| 사업자 | 상호명 + 사업자등록번호(10자리) + 비밀번호 | 좌판 등록·수정·삭제, 신고 알림 확인 |
| 개인 고객 | 휴대폰 번호 + 비밀번호 | 카테고리별 좌판 조회·검색·입장 |
| 비회원 | 없음 | 조회·검색·상점 입장·신고 |

- 비밀번호는 `pbkdf2_hmac(sha256, 260,000회)` 로 해시해 저장합니다. 평문은 저장하지 않습니다.
- 로그인 토큰은 30일 유효하며 DB 에는 sha256 해시만 남습니다.
- 사업자번호는 **10자리 체크섬**으로 먼저 검증하고, `NTS_API_KEY` 가 있으면
  국세청 사업자 상태조회 API 로 **계속사업자 여부**까지 확인합니다.
  키가 없으면 `사업자번호 형식검증 완료(API 연동 대기)` 상태로 가입을 받습니다.

### 좌판
- 카테고리 12종 (캠핑/아웃도어, 공방/수제, 생활/방한, 스포츠/레저, 식품/간식 …)
- 카테고리를 고르지 않으면 **홍보 문구·링크를 보고 자동 분류**합니다.
- 카드의 `상점 입장 →` 은 `target="_blank" rel="noopener noreferrer"` 로 실제 스토어를 엽니다.
- 클릭 수·등록 시각·플랫폼(스마트스토어/쿠팡/…) 표시.

### 스팸·사기 방지 (처음부터 포함)
1. **허용 도메인 화이트리스트**
   스마트스토어·브랜드스토어·네이버쇼핑·쿠팡·11번가·G마켓·옥션·SSG·롯데온·인터파크·
   아이디어스·지그재그·에이블리·무신사·29CM·오늘의집·컬리·올리브영·당근·카카오쇼핑 등
   (서브도메인 포함). 프론트와 서버 양쪽에서 검사하고, 서버가 최종 차단합니다.
   `http/https` 이외의 스킴(`javascript:`, `data:` …), 단축 URL, 위장 도메인
   (`smartstore.naver.com.evil.com`)은 거부합니다.
2. **신고**
   카드의 `🚨 신고` → 사유 선택(사기·먹튀 / 스팸 / 불법 링크 / 기타).
   같은 IP 는 24시간에 한 번만 신고할 수 있고, **미처리 신고 3건이면 자동 숨김**됩니다.
   사장님이 내용을 수정하면 신고가 처리되고 다시 노출됩니다.
3. **관리자 모드**
   사이트 footer 의 `관리자` → PIN 입력.
   신고 목록 확인, 어떤 좌판이든 즉시 삭제, 숨김 해제(복구), 신고 처리.

## API

모든 경로는 공개 주소 기준 `https://<도메인>/market-api` 뒤에 붙습니다.
(Caddy `handle_path` 가 접두사를 떼고 앱에는 `/api/...` 로 전달)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 상태 확인 |
| GET | `/api/meta` | 카테고리·허용 도메인·신고 사유 |
| GET | `/api/stats` | 좌판 수·상점 수·오늘 등록 |
| POST | `/api/biz/check` | 사업자번호 검증(가입 전 미리 확인) |
| POST | `/api/auth/register` | 가입 (`kind=business\|personal`) |
| POST | `/api/auth/login` | 로그인 |
| GET | `/api/auth/me` | 내 정보 |
| POST | `/api/auth/logout` | 로그아웃 |
| POST | `/api/auth/password` | 비밀번호 변경 |
| GET | `/api/stalls` | 좌판 목록 (`category`, `q`, `sort=new\|hot`, `limit`, `offset`) |
| GET | `/api/stalls/{id}` | 좌판 상세 |
| POST | `/api/stalls` | 좌판 등록 (사업자) |
| PATCH | `/api/stalls/{id}` | 좌판 수정 (본인) |
| DELETE | `/api/stalls/{id}` | 좌판 삭제 (본인) |
| POST | `/api/stalls/{id}/click` | 입장 클릭 집계 |
| POST | `/api/stalls/{id}/report` | 신고 |
| GET | `/api/me/stalls` | 내 좌판 |
| POST | `/api/admin/login` | 관리자 PIN 확인 (`X-Admin-Pin`) |
| GET | `/api/admin/reports` | 신고 목록 |
| GET | `/api/admin/stalls` | 전체/숨김 좌판 목록 |
| DELETE | `/api/admin/stalls/{id}` | 관리자 강제 삭제 |
| POST | `/api/admin/stalls/{id}/restore` | 숨김 해제 |
| POST | `/api/admin/reports/{id}/resolve` | 신고 처리 |

API 문서(FastAPI Swagger): `https://<도메인>/market-api/api/docs`

## 로컬에서 돌려보기

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r server/requirements-dev.txt

# API (8001) + 화면을 한 주소에서 같이 보기
JAMPAN_DB=./dev.db ADMIN_PIN=0514 python preview.py
# → http://127.0.0.1:8099

# 테스트
cd server && python -m pytest tests -q     # 52개
```

화면만 따로 띄울 때는 `python3 -m http.server 8080` 후
`http://localhost:8080/?api=http://127.0.0.1:8001` 로 열면 됩니다.
(`?api=` 는 그 브라우저에만 임시로 저장됩니다)

## 운영 메모

- 데이터: `/opt/jampan-api/data/jampan.db` (SQLite WAL). 백업은 이 파일만 복사하면 됩니다.
- 설정: `/opt/jampan-api/.env` → 수정 후 `sudo systemctl restart jampan-api`
- 관리자 PIN 변경: `.env` 의 `ADMIN_PIN` 수정 후 재시작. 비워 두면 관리자 기능이 꺼집니다.
- 국세청 검증 켜기: 공공데이터포털에서 *국세청_사업자등록 상태조회* 활용신청 → `NTS_API_KEY` 에 인증키.
- 허용 도메인 추가/변경: `.env` 의 `ALLOWED_DOMAINS` (쉼표 구분). 지정하지 않으면 내장 목록 사용.
- 신고 자동 숨김 기준: `REPORT_HIDE_THRESHOLD` (기본 3)
- 초기 예시 좌판: DB 가 비어 있을 때만 삽입됩니다(`JAMPAN_SEED=0` 으로 끌 수 있음).
  지우고 싶으면 관리자 모드에서 삭제하거나 `data/jampan.db` 를 지우고 재시작하세요.
- **주의**: 기존 RCJ 현황판 설치 스크립트(`rcj-dashboard/server/install.sh`)를 다시 돌리면
  Caddyfile 이 새로 생성되어 `/market-api` 설정이 사라집니다. 그때는 이 저장소의 `install.sh` 를
  한 번 더 실행하면 됩니다.

## 구성

```
index.html               화면 (GitHub Pages 루트)
assets/style.css         스타일
assets/app.js            화면 로직 (의존성 없음)
assets/config.js         API 주소 설정
manifest.json, icon.svg  홈화면 추가용
server/server.py         FastAPI + SQLite
server/install.sh        원클릭 설치 (Caddy 안전 편집 포함)
server/caddy_add_market_api.py  Caddyfile 안전 편집기 (백업/검증/원복)
server/tests/            pytest 자동 테스트
preview.py               로컬 미리보기(화면+API 한 주소)
```
