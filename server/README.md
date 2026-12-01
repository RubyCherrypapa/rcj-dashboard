# RCJ 루체파파 — 네이버 커머스 API 중계 서버

스마트폰 현황판(`https://rubycherrypapa.github.io/rcj-dashboard/`)이 **내 오라클 서버**를 거쳐
네이버 스마트스토어 주문·매출·재고를 실시간으로 받아오게 해 주는 프로그램입니다.

- API 키(Client ID / Secret)는 **이 서버의 `.env` 파일에만** 있습니다. AI·깃허브·프론트엔드에는 없습니다.
- 서버는 PIN(`X-Dashboard-Pin`)이 맞을 때만 데이터를 내보냅니다.
- HTTPS 는 Caddy 가 `https://129-203-181-176.sslip.io` 로 자동 발급(무료 Let's Encrypt)합니다.

---

## 1. 준비물 (설치 전에 확인)

| 항목 | 내용 |
|---|---|
| 오라클 서버 | 공인 IP `129.203.181.176` · Ubuntu 또는 Oracle Linux |
| 클라우드 방화벽 | Oracle 콘솔 → VCN → 보안목록 **Ingress 80, 443** 열기 |
| 네이버 API | 커머스API센터 → 내 스토어 애플리케이션 → **API 호출 IP 에 `129.203.181.176` 추가** |
| 서버 접속 | SSH 키(`ssh-key-....key`)로 접속: `ssh -i 키파일 ubuntu@129.203.181.176` (Oracle Linux 는 `opc@`) |

> 서버 IP 가 바뀌면 도메인도 바뀝니다. 그때는 `sudo RCJ_DOMAIN=새IP-sslip.io bash install.sh` 로 다시 실행하세요.

## 2. 설치 (한 줄)

서버에 SSH 로 들어간 뒤:

```bash
curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/rcj-dashboard/main/server/install.sh -o install.sh
sudo bash install.sh
```

설치 스크립트가 물어보는 것:

1. **네이버 Client ID** — 커머스API센터의 '애플리케이션 ID'
2. **네이버 Client Secret** — '애플리케이션 시크릿' (화면에 표시되지 않음)
3. **현황판 PIN** — 그냥 엔터를 누르면 앱 잠금과 같은 기본값으로 저장됩니다

스크립트가 자동으로 하는 일:

- python3 + 가상환경 + 필요한 패키지 설치 (`/opt/rcj-api`)
- Caddy 설치 → `https://<IP>.sslip.io` 인증서 자동 발급 + `127.0.0.1:8000` 프록시
- OS 방화벽(ufw / firewalld / Oracle iptables)에서 80·443 열기
- `rcj-api.service` 등록 → 재부팅해도 자동 실행
- `.env` 저장(권한 600) 후 서비스 시작, 상태 확인까지

> **8000 포트는 외부에 열지 않습니다.** 서버는 `127.0.0.1` 에만 붙고 Caddy 가 HTTPS 로 감싸므로,
> 8000 을 열면 오히려 암호화·PIN 보호를 우회하는 통로가 됩니다.

## 3. 현황판에 연결

1. 폰에서 `https://rubycherrypapa.github.io/rcj-dashboard/` 열기
2. PIN 입력
3. 오른쪽 위 **⚙ 설정** → API 서버 주소에 `https://129-203-181-176.sslip.io` 입력 → **연결 테스트** → **저장**
4. 상단 **🔄 실시간 새로고침** 누르기

연결되면 상태 점이 초록색이 되고, 오늘 주문·재고·이번 달 순수익이 채워집니다.

## 4. 무엇을 계산하나

| 항목 | 기준 |
|---|---|
| 매출 | `결제일시` 기준 그 달 주문의 결제금액 합계 (취소·반품 제외) |
| 판매 수수료 | 매출 × **5.6%** (`NAVER_FEE_RATE`) |
| 택배비 | 주문 1건 × **3,000원** (`BOX_FEE`) |
| 광고비·기타 | 현황판 정산 탭에서 직접 입력 → 서버 `manual_data.json` 에 저장 |
| 상품 원가 | `data/costs.json` 에 상품명 키워드:단가 를 넣으면 자동 차감 |
| 순수익 | 매출 − 수수료 − 택배비 − 광고비 − 기타 − 원가 |

월 전체 주문은 네이버 API 제약(조회 구간 최대 24시간) 때문에 **하루 단위로 나눠 받습니다**.
처음 한 번은 20초쯤 걸리고, 그 다음부터는 최근 2일만 다시 받아 빠릅니다(캐시).

## 5. 파일

| 파일 | 설명 |
|---|---|
| `server.py` | 중계 서버 (FastAPI) — 시크릿 없음 |
| `install.sh` | 원클릭 설치 스크립트 |
| `requirements.txt` | 파이썬 패키지 |
| `.env.example` | 설정 예시 (실제 `.env` 는 설치 시 생성) |
| `costs.example.json` | 원가 매핑 예시 |
| `tests/` | 가짜 네이버 API + 자동 테스트 (시크릿 불필요) |

설치 후 서버 안 위치:

```
/opt/rcj-api/
├─ server.py  requirements.txt  .venv/
├─ .env                 ← 네이버 키·PIN (600)
└─ data/
   ├─ manual_data.json  ← 광고비·기타 지출
   ├─ costs.json        ← 상품 원가 매핑
   └─ cache/            ← 월별 주문 캐시
```

## 6. API

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/api/health` | 서버 상태 (PIN 불필요) |
| POST | `/api/verify-pin` | `{"pin":"내 PIN"}` |
| GET | `/api/summary?month=YYYY-MM` | 월 주문·매출·오늘 현황·재고 (헤더 `X-Dashboard-Pin` 필요) |
| GET | `/api/manual?month=YYYY-MM` | 광고비·기타 조회 |
| POST | `/api/manual` | `{"month":"2026-12","adCost":10000,"otherCost":0,"memo":""}` |

## 7. 보안 팁

- 이 저장소는 공개되어 있으므로 **기본 PIN 을 그대로 쓰지 않는 것을 권합니다.**
  `.env` 의 `DASHBOARD_PIN` 을 다른 4자리로 바꾸고, 현황판 ⚙ 설정의 **서버 PIN** 칸에 그 값을 넣으세요.
  (앱 잠금 PIN 과 서버 PIN 은 서로 달라도 됩니다.)
- PIN 은 10분에 15회 넘게 틀리면 잠시 차단됩니다.
- 네이버 키는 `.env`(권한 600)에만 있고, `.env` 는 절대 깃허브에 올리지 않습니다.

## 8. 문제가 생기면

| 증상 | 확인 |
|---|---|
| 인증서가 안 나옴 | Oracle 보안목록 80/443, `sudo systemctl status caddy`, `sudo journalctl -u caddy -n 50` |
| 현황판 '서버 연결 안 됨' | `curl https://129-203-181-176.sslip.io/api/health` 결과 확인 |
| 'PIN이 맞지 않습니다' | 폰 설정의 서버 PIN 과 `.env` 의 `DASHBOARD_PIN` 비교 |
| '네이버 인증 실패' | 커머스API센터 IP 등록(서버 IP), Client Secret 재확인 |
| '네이버 API 오류 (4000)' | 시간대/파라미터 문제 — 서버 로그 `journalctl -u rcj-api -n 50` |

키를 바꿀 때:

```bash
sudo nano /opt/rcj-api/.env
sudo systemctl restart rcj-api
```

## 9. 테스트 (개발용)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python tests/run_tests.py     # 가짜 네이버 API 로 33개 항목 검증
```
