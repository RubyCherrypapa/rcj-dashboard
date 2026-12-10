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
| `tests/` | 가짜 네이버 API + `pytest` 자동 테스트 (시크릿 불필요, 89개) |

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
| GET | `/api/products/{originProductNo}` | 원상품 상세 조회 — 판매가·즉시할인·재고·카테고리·판매/전시상태·**상세페이지·이미지·옵션 목록(`options`)** |
| PATCH | `/api/products/{originProductNo}` | 원상품 부분 수정 (`PUT` 도 같은 동작) — **상세페이지·이미지** 포함 |
| PUT | `/api/products/{originProductNo}/option-stock` | **옵션별 재고·옵션가·사용여부 수정** (`PATCH` 도 같은 동작, `dryRun` 지원) |
| POST | `/api/images/upload` | 상품 이미지 다건 등록 — 파일을 네이버에 올리고 이미지 URL 을 돌려줍니다 |

### 상품 수정 사용법

`X-Dashboard-Pin` 헤더가 필요합니다. 보낸 항목만 바꾸고 나머지(배송·옵션·이미지·상세페이지·고시정보)는
조회 값 그대로 유지합니다. 내부 동작은 **원상품 조회 → 요청 필드만 병합 → 원상품 수정(PUT)** 입니다.

```bash
BASE=https://129-203-181-176.sslip.io
PIN=0514
NO=원상품번호

# 1) 현재 값 보기 (원상품번호는 재고 목록의 originProductNo)
curl -s -H "X-Dashboard-Pin: $PIN" "$BASE/api/products/$NO"

# 2) 판매가·재고·즉시할인 바꾸기 (보낸 항목만 바뀝니다)
curl -s -X PATCH -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d '{"salePrice":25900,"stockQuantity":30,"immediateDiscount":{"value":2000,"unitType":"WON"}}' \
  "$BASE/api/products/$NO"

# 3) 먼저 확인만 하기 (실제로 저장하지 않음)
curl -s -X PATCH -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d '{"statusType":"OUTOFSTOCK","dryRun":true}' "$BASE/api/products/$NO"
```

| 보낼 수 있는 항목 | 값 |
|---|---|
| `name` | 상품명 (100자 이내) |
| `salePrice` | 판매가(원) |
| `stockQuantity` | 재고 수량 (0~99,999,999) |
| `leafCategoryId` | 리프 카테고리 ID (숫자) |
| `statusType` | `SALE`·`SUSPENSION`·`OUTOFSTOCK` — 품절은 재고 0으로 저장됩니다(네이버 규칙) |
| `displayStatusType` | `ON`·`SUSPENSION`·`WAIT` (스마트스토어 채널 전시상태) |
| `immediateDiscount` | `{"value":2000,"unitType":"WON"}` 또는 원 단위 숫자, `null` 이면 할인 해제 |
| `clearImmediateDiscount` | `true` 면 즉시할인 해제 |
| `detailContent` | 상세페이지 HTML 문자열 — **보낸 경우에만** 바뀝니다 (`null` 은 400) |
| `images` | `{"representativeImage": …, "optionalImages": […]}` — **보낸 항목만** 바뀝니다 |
| `dryRun` | `true` 면 저장 없이 바뀔 값만 돌려줍니다 |

- 상세페이지(`detailContent`)·상품정보제공고시·카테고리·재고·이미지는 **보내지 않으면 기존 값이 유지**되므로,
  서버는 바꿀 때만 요청에 넣습니다. (스마트에디터 ONE 로 만든 상세페이지도 그대로 유지됩니다.)
- 옵션 상품은 `stockQuantity` 가 상품 전체 재고만 바꿉니다. 옵션별 재고는 아래 **옵션별 재고 바꾸기**
  (`PUT /api/products/{originProductNo}/option-stock`)로 바꿉니다.
- 판매대기·판매종료·삭제 상태 상품은 이 API로 수정할 수 없습니다(스마트스토어센터에서 변경).

### 옵션별 재고 바꾸기

조합형·표준형 옵션 상품의 **옵션 하나하나의 재고 수량·옵션가·사용여부**를 바꿉니다.
네이버의 `PUT /v1/products/origin-products/{originProductNo}/option-stock` 을 그대로 중계합니다.

```bash
# 1) 옵션 id 확인 — product.options[].id, product.useStockManagement
curl -s -H "X-Dashboard-Pin: $PIN" "$BASE/api/products/$NO" | python3 -m json.tool | grep -A6 options

# 2) 옵션 재고만 바꾸기 (간편한 목록 형태)
curl -s -X PUT -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d '{"optionCombinations":[{"id":60923766911,"stockQuantity":5},{"id":60923766912,"stockQuantity":0}]}' \
  "$BASE/api/products/$NO/option-stock"

# 3) 네이버 형식 그대로 보내도 됩니다 (optionInfo 래퍼)
curl -s -X PUT -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d '{"optionInfo":{"optionCombinations":[{"id":60923766911,"stockQuantity":5}]}}' \
  "$BASE/api/products/$NO/option-stock"

# 4) 먼저 확인만 (네이버 호출 없이 최종 payload·변경 전후를 돌려줍니다)
curl -s -X PUT -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d '{"optionCombinations":[{"id":60923766911,"stockQuantity":5}],"dryRun":true}' \
  "$BASE/api/products/$NO/option-stock"
```

| 보낼 수 있는 항목 | 값 |
|---|---|
| `optionCombinations` / `optionStandards` | `[{"id": 60923766911, "stockQuantity": 5, "price": 0, "usable": true}]` — 보낸 옵션만 바뀝니다 |
| `optionInfo` | 위 목록을 네이버 형식대로 묶은 형태 (`{"optionCombinations": […]}`) — 둘 다 허용 |
| `productSalePrice` | `{"salePrice": 32900}` — 보내지 않으면 **기존 판매가 그대로** |
| `useStockManagement` | `true` 만 보낼 수 있습니다(`false` 는 재고가 9999로 초기화되어 400) |
| `immediateDiscountPolicy` | 보낼 때만 반영 (보내지 않으면 기존 즉시할인 유지) |
| `dryRun` | `true` 면 저장 없이 `payload`·`changes` 만 돌려줍니다 |

응답(실행):

```json
{"ok":true,"changed":true,"version":"2.3.0","originProductNo":12345678,
 "changes":{"productSalePrice":{"before":32900,"after":32900},
            "options":[{"id":60923766911,"type":"COMBINATION","name":"블랙",
                        "changes":{"stockQuantity":{"before":3,"after":5}}}]},
 "product":{"optionStockSum":9,"options":[…], …},
 "optionStockSumBefore":7,"optionStockSumAfter":9,"warnings":[],"cacheCleared":true}
```

- **안전 병합**: 옵션 항목에서 `price`·`usable`·`stockQuantity` 를 생략하면 네이버는 각각 0·true·0으로
  바꿔 버립니다. 그래서 서버가 직전 상품 조회 값과 병합해 기존 값을 명시적으로 다시 보냅니다.
  (옵션가를 보내야 하므로 `productSalePrice` 도 기존 판매가로 함께 보냅니다 — 판매가는 바뀌지 않습니다.)
- **400 으로 막는 것**: 음수·범위 밖 재고, 빈 목록, 없는 옵션 id, 중복 id, 알 수 없는 항목,
  옵션이 없는 상품, 옵션가 때문에 실판매가가 0원 미만이 되는 요청, `useStockManagement=false`.
- **옵션 재고 관리가 꺼진 상품**(`useStockManagement=false`): 일부 옵션만 보내면 네이버가 거절하고,
  기존 재고 값이 없어 생략하면 0 으로 채워지므로, **모든 옵션 id 와 stockQuantity** 를 함께 보내야 합니다
  (그때 `useStockManagement=true` 로 켜지며 `warnings` 에 안내).
- 재고가 모두 0이 되면 네이버가 상품을 자동 품절(OUTOFSTOCK)로 바꾸고, 다시 채우면 판매중으로 돌아옵니다
  (화면 반영은 캐시 때문에 조금 늦을 수 있습니다).
- 같은 값만 보내면 `changed:false` 로 네이버를 호출하지 않습니다.
- 수정 뒤 서버가 상품을 다시 조회해 `product`·`options` 에 실제 값을 담아 돌려줍니다.

### 상세페이지 · 이미지 바꾸기

`detailContent` 는 HTML 문자열입니다. 스마트에디터 ONE 으로 만든 상세는 **보내지 않으면 그대로 남고**,
보내면 HTML 상세로 바뀝니다(되돌릴 수 없으니 먼저 `dryRun` 으로 확인하세요).

이미지 URL 은 **반드시 `POST /api/images/upload` 가 돌려준 URL** 이어야 합니다(외부 URL 은 네이버가 거절).
`url` 문자열과 `{"url": "…"}` 둘 다 받습니다. 대표 1장 + 추가 9장까지.

```bash
# 1) 이미지 올리기 (파일 필드 이름: file 또는 imageFiles, 여러 개 가능)
curl -s -H "X-Dashboard-Pin: $PIN" \
  -F "imageFiles=@main.jpg" -F "imageFiles=@detail1.jpg" \
  "$BASE/api/images/upload"
# → {"ok":true,"count":2,"urls":["https://shop-phinf.pstatic.net/…"],"images":[{"url":"…"}]}

# 1-1) 올리기 전에 검사만 (네이버에 올리지 않음)
curl -s -H "X-Dashboard-Pin: $PIN" -F "imageFiles=@main.jpg" "$BASE/api/images/upload?dryRun=1"

# 2) 올린 URL 로 대표 이미지·추가 이미지 교체 (보낸 항목만 바뀝니다)
curl -s -X PATCH -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d '{"images":{"representativeImage":"https://shop-phinf.pstatic.net/…",
                 "optionalImages":[{"url":"https://shop-phinf.pstatic.net/…"}]}}' \
  "$BASE/api/products/$NO"

# 3) 상세페이지(HTML) 교체 — 긴 HTML 은 파일로 만들어 보냅니다
python3 - <<'EOF'
import json
html = open("detail.html", encoding="utf-8").read()
json.dump({"detailContent": html}, open("body.json", "w", encoding="utf-8"), ensure_ascii=False)
EOF
curl -s -X PATCH -H "X-Dashboard-Pin: $PIN" -H "Content-Type: application/json" \
  -d @body.json "$BASE/api/products/$NO"
```

- 업로드는 한 번에 **10장·합계 10MB 미만**, **JPEG·PNG·GIF·BMP** 만 됩니다. 형식은 파일 이름이 아니라
  실제 바이트로 판단합니다(확장자만 `.jpg` 인 PNG 도 올라갑니다).
- 네이버는 스토어 계정당 이미지 업로드를 **한 번에 1건만** 받으므로 서버가 업로드를 직렬화합니다.
- 조회 응답의 `product` 에는 `detailContent`(없으면 빈 문자열), `detailContentLength`, `images` 가 들어 있습니다.
- 수정 응답에서 `detailContent` 는 HTML 전체 대신 `{length, sha1, preview}` 요약으로 돌려줍니다.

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
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt pytest
.venv/bin/python -m pytest tests -q     # 가짜 네이버 API 로 132개 항목 검증
```

테스트는 실제 네이버 키 없이 돌아갑니다. PIN 인증 실패, 단건 조회, 부분 수정(상품명·판매가·
즉시할인·재고·카테고리·판매/전시상태·상세페이지·이미지), 기존 값 보존(배송·옵션·이미지·상세페이지),
이미지 업로드(단건·다건·형식 검사·dryRun·네이버 오류 전달), 네이버 오류 전달, 캐시 무효화까지 확인합니다.
