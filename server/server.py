#!/usr/bin/env python3
"""
RCJ 루체파파 — 네이버 스마트스토어 API 중계 서버 (v2)

이 파일에는 어떤 시크릿도 들어 있지 않습니다.
자격 증명은 같은 폴더의 `.env` 파일에서만 읽습니다.

    NAVER_CLIENT_ID=...
    NAVER_CLIENT_SECRET=...
    DASHBOARD_PIN=0514

프론트엔드(https://rubycherrypapa.github.io/rcj-dashboard/)가 이 서버에
HTTPS 로 접속해 PIN 을 보내면, 서버가 네이버 커머스 API 를 대신 호출해
주문·매출·재고를 돌려줍니다. PIN 이 없으면 아무 데이터도 나가지 않습니다.

실행:  uvicorn server:app --host 127.0.0.1 --port 8000
"""
from __future__ import annotations

import asyncio
import base64
import copy
import email
import email.policy
import hashlib
import hmac
import json
import logging
import os
import re
import time
from datetime import date, datetime, timedelta, timezone
from email.message import Message as EmailMessage
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import bcrypt
import httpx
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# ─────────────────────────── 설정 ───────────────────────────
VERSION = "2.3.0"
SERVICE = "RCJ 루체파파 네이버 API 중계"
KST = timezone(timedelta(hours=9))
BASE_DIR = Path(__file__).resolve().parent


def load_env(path: Path) -> None:
    """아주 작은 .env 파서. 이미 있는 환경변수는 건드리지 않습니다."""
    if not path.exists():
        return
    try:
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except Exception:  # pragma: no cover - .env 손상은 치명적이지 않게
        logging.getLogger("rcj").warning(".env 파일을 읽지 못했습니다: %s", path)


load_env(Path(os.environ.get("RCJ_ENV_FILE", str(BASE_DIR / ".env"))))

DATA_DIR = Path(os.environ.get("RCJ_DATA_DIR", str(BASE_DIR / "data")))
MANUAL_FILE = DATA_DIR / "manual_data.json"
COSTS_FILE = DATA_DIR / "costs.json"
CACHE_DIR = DATA_DIR / "cache"

NAVER_API_BASE = os.environ.get("NAVER_API_BASE", "https://api.commerce.naver.com/external").rstrip("/")
NAVER_CLIENT_ID = os.environ.get("NAVER_CLIENT_ID", "").strip()
NAVER_CLIENT_SECRET = os.environ.get("NAVER_CLIENT_SECRET", "").strip()
DASHBOARD_PIN = os.environ.get("DASHBOARD_PIN", "0514").strip() or "0514"

FEE_RATE = float(os.environ.get("NAVER_FEE_RATE", "0.056"))       # 네이버 판매 수수료 5.6%
BOX_FEE = int(float(os.environ.get("BOX_FEE", "3000")))            # 주문 1건당 출고 택배비 3,000원
ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS", "*").strip()

CACHE_TTL_CURRENT = int(os.environ.get("CACHE_TTL_CURRENT", "180"))       # 초 (이번 달)
CACHE_TTL_PAST = int(os.environ.get("CACHE_TTL_PAST", "21600"))            # 초 (지난 달)
REFRESH_DAYS = int(os.environ.get("REFRESH_DAYS", "2"))                    # 새로고침 시 다시 받는 최근 일수
REQUEST_SPACING = float(os.environ.get("REQUEST_SPACING", "0.55"))         # 초 (초당 2회 제한 대응)
HTTP_TIMEOUT = float(os.environ.get("HTTP_TIMEOUT", "25"))

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("rcj")

# 네이버 상품주문상태 코드
ST_PAYMENT_WAIT = "PAYMENT_WAIT"
ST_UNSHIPPED = {"PAYED", "PREPARING", "ACCEPT", "PAYMENT_WAIT"}
ST_SHIPPING = {"DISPATCHED", "DELIVERING"}
ST_DELIVERED = {"DELIVERED", "PURCHASE_DECIDED"}
ST_CANCELED = {"CANCELED", "CANCEL_DONE", "CANCEL_REQUESTED", "RETURNED", "RETURN_DONE",
               "RETURN_REQUESTED", "EXCHANGED", "EXCHANGE_DONE", "EXCHANGE_REQUESTED"}

STATUS_LABEL = {
    "PAYMENT_WAIT": "결제대기",
    "PAYED": "결제완료",
    "PREPARING": "상품준비",
    "ACCEPT": "발주확인",
    "DISPATCHED": "배송지시",
    "DELIVERING": "배송중",
    "DELIVERED": "배송완료",
    "PURCHASE_DECIDED": "구매확정",
    "CANCELED": "취소완료",
    "RETURNED": "반품완료",
    "EXCHANGED": "교환완료",
}


# ─────────────────────────── 공용 유틸 ───────────────────────────
def _now() -> datetime:
    return datetime.now(KST)


def _iso(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%Y-%m-%dT%H:%M:%S.000+09:00")


def _pick(d: Dict[str, Any], *keys: str, default: Any = None) -> Any:
    for k in keys:
        if isinstance(d, dict) and d.get(k) not in (None, ""):
            return d[k]
    return default


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(str(value).replace(",", "").strip()))
    except Exception:
        return default


def _parse_dt(value: Any) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=KST)
    return dt.astimezone(KST)


def month_bounds(month: str) -> Tuple[date, date]:
    """'2026-12' → (2026-12-01, 2027-01-01)"""
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        raise HTTPException(status_code=400, detail="month 형식은 YYYY-MM 입니다")
    y, m = int(month[:4]), int(month[5:7])
    if not 1 <= m <= 12:
        raise HTTPException(status_code=400, detail="month 값이 올바르지 않습니다")
    start = date(y, m, 1)
    end = date(y + (1 if m == 12 else 0), 1 if m == 12 else m + 1, 1)
    return start, end


def _read_json(path: Path, default: Any) -> Any:
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
    tmp.replace(path)


_PIN_FAILS: Dict[str, List[float]] = {}
PIN_FAIL_LIMIT = 15          # 10분에 15회까지
PIN_FAIL_WINDOW = 600


def require_pin(x_dashboard_pin: Optional[str], request: Optional[Request] = None) -> None:
    """PIN 검증 + 무차별 대입 방지(같은 IP 가 10분에 15회 넘게 틀리면 잠시 차단)."""
    ip = "-"
    try:
        if request is not None and request.client is not None:
            ip = request.client.host or "-"
    except Exception:
        pass
    now = time.time()
    recent = [t for t in _PIN_FAILS.get(ip, []) if now - t < PIN_FAIL_WINDOW]
    _PIN_FAILS[ip] = recent
    if len(recent) >= PIN_FAIL_LIMIT:
        raise HTTPException(status_code=429, detail="PIN 을 너무 많이 틀렸습니다. 10분 뒤 다시 시도해 주세요")

    if not x_dashboard_pin:
        recent.append(now)
        raise HTTPException(status_code=401, detail="PIN 이 필요합니다 (X-Dashboard-Pin)")
    if not hmac.compare_digest(str(x_dashboard_pin), DASHBOARD_PIN):
        recent.append(now)
        raise HTTPException(status_code=401, detail="PIN 이 맞지 않습니다")
    _PIN_FAILS.pop(ip, None)


# ─────────────────────────── 네이버 커머스 API ───────────────────────────
class NaverError(Exception):
    def __init__(self, message: str, code: str = "NAVER_ERROR", status: int = 502):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


class _RateLimiter:
    """'API 별 초당 2회' 제한에 맞춰 호출 간격을 벌립니다."""

    def __init__(self, spacing: float) -> None:
        self._spacing = max(0.0, spacing)
        self._last = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            delta = time.monotonic() - self._last
            if delta < self._spacing:
                await asyncio.sleep(self._spacing - delta)
            self._last = time.monotonic()


class NaverClient:
    def __init__(self, client_id: str, client_secret: str, base: str) -> None:
        self.client_id = client_id
        self.client_secret = client_secret
        self.base = base
        self._token: Optional[str] = None
        self._token_exp = 0.0
        self._token_lock = asyncio.Lock()
        self._upload_lock = asyncio.Lock()
        self._rl = _RateLimiter(REQUEST_SPACING)
        self._http: Optional[httpx.AsyncClient] = None

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    async def http(self) -> httpx.AsyncClient:
        if self._http is None or self._http.is_closed:
            self._http = httpx.AsyncClient(timeout=HTTP_TIMEOUT, base_url=self.base)
        return self._http

    async def close(self) -> None:
        if self._http is not None and not self._http.is_closed:
            await self._http.aclose()

    # ── 인증 (bcrypt 전자서명 + base64) ──
    def _sign(self, timestamp: str) -> str:
        password = "{}_{}".format(self.client_id, timestamp).encode("utf-8")
        try:
            hashed = bcrypt.hashpw(password, self.client_secret.encode("utf-8"))
        except ValueError as exc:
            raise NaverError(
                "Client Secret 형식이 올바르지 않습니다. 커머스API센터의 '애플리케이션 시크릿'을 "
                "그대로 복사했는지 확인해 주세요. ({})".format(exc),
                code="BAD_SECRET", status=500)
        return base64.b64encode(hashed).decode("ascii")

    async def token(self, force: bool = False) -> str:
        if not self.configured:
            raise NaverError("네이버 API 키가 설정되지 않았습니다 (.env 확인)", code="NO_CREDENTIALS", status=503)
        if not force and self._token and time.time() < self._token_exp - 300:
            return self._token
        async with self._token_lock:
            if not force and self._token and time.time() < self._token_exp - 300:
                return self._token
            timestamp = str(int(time.time() * 1000))
            form = {
                "client_id": self.client_id,
                "timestamp": timestamp,
                "grant_type": "client_credentials",
                "client_secret_sign": self._sign(timestamp),
                "type": "SELF",
            }
            http = await self.http()
            try:
                res = await http.post("/v1/oauth2/token", data=form,
                                      headers={"Content-Type": "application/x-www-form-urlencoded"})
            except httpx.HTTPError as exc:
                raise NaverError("네이버 인증 서버에 연결하지 못했습니다: {}".format(exc.__class__.__name__),
                                 code="NETWORK")
            if res.status_code != 200:
                raise NaverError(
                    "네이버 인증 실패 (HTTP {}): {}".format(res.status_code, _short_body(res)),
                    code="AUTH_FAILED", status=502)
            try:
                payload = res.json()
            except Exception:
                raise NaverError("네이버 인증 응답을 해석하지 못했습니다", code="BAD_RESPONSE")
            token = payload.get("access_token")
            if not token:
                raise NaverError("네이버 인증 응답에 토큰이 없습니다: {}".format(_short_body(res)),
                                 code="AUTH_FAILED")
            self._token = token
            self._token_exp = time.time() + _to_int(payload.get("expires_in"), 10800)
            return token

    async def request(self, method: str, path: str, *, params: Optional[dict] = None,
                      json_body: Optional[dict] = None,
                      files: Optional[List[Tuple[str, Tuple[str, bytes, str]]]] = None,
                      retry_auth: bool = True, allow_empty: bool = False) -> dict:
        token = await self.token()
        await self._rl.wait()
        http = await self.http()
        headers = {"Authorization": "Bearer " + token}
        try:
            # files 를 주면 httpx 가 multipart/form-data + boundary 를 직접 만듭니다
            # (Content-Type 을 손으로 넣으면 boundary 가 빠져 네이버가 400 으로 거절합니다).
            res = await http.request(method, path, params=params, json=json_body,
                                    files=files, headers=headers)
        except httpx.HTTPError as exc:
            raise NaverError("네이버 API 호출 실패: {}".format(exc.__class__.__name__), code="NETWORK")

        if res.status_code == 401 and retry_auth:
            await self.token(force=True)
            return await self.request(method, path, params=params, json_body=json_body,
                                      files=files, retry_auth=False, allow_empty=allow_empty)
        if res.status_code >= 400:
            code = "HTTP_{}".format(res.status_code)
            message = _short_body(res)
            try:
                body = res.json()
                code = str(body.get("code") or code)
                message = str(body.get("message") or message)
                # 네이버가 알려준 필드별 오류를 그대로 보여 줍니다.
                invalid = body.get("invalidInputs")
                if isinstance(invalid, list) and invalid:
                    parts = []
                    for item in invalid[:5]:
                        if isinstance(item, dict):
                            parts.append("{}: {}".format(item.get("name") or "",
                                                        item.get("message") or ""))
                    if parts:
                        message = "{} ({})".format(message, " / ".join(parts))
            except Exception:
                pass
            # 400·403·404 는 원인을 그대로 전달하고, 그 외는 중계 서버 오류로 봅니다.
            status = res.status_code if res.status_code in (400, 403, 404) else 502
            raise NaverError("네이버 API 오류 ({}): {}".format(code, message), code=code, status=status)
        try:
            return res.json()
        except Exception:
            # 본문 없이 200/204 만 오는 수정 API 는 성공으로 봅니다.
            if allow_empty and not (res.text or "").strip():
                return {}
            raise NaverError("네이버 API 응답을 해석하지 못했습니다", code="BAD_RESPONSE")

    # ── 주문 ──
    async def orders_between(self, start: datetime, end: datetime) -> List[dict]:
        """24시간 이내 구간의 '조건형 상품 주문 상세 내역 조회' (페이지 전체)."""
        out: List[dict] = []
        page = 1
        while page <= 40:
            params = {
                "from": _iso(start),
                "to": _iso(end),
                "rangeType": "PAYED_DATETIME",
                "pageSize": 300,
                "page": page,
                "quantityClaimCompatibility": "true",
            }
            payload = await self.request("GET", "/v1/pay-order/seller/product-orders", params=params)
            data = payload.get("data") or {}
            contents = data.get("contents") or []
            for item in contents:
                po = item.get("content") if isinstance(item, dict) else None
                if not isinstance(po, dict):
                    po = item
                po = po.get("productOrder") or po
                if isinstance(po, dict) and po:
                    out.append(normalize_order(po, item))
            pagination = data.get("pagination") or {}
            if not pagination.get("hasNext") or not contents:
                break
            page += 1
        return out

    async def products(self) -> List[dict]:
        body = {
            "productStatusTypes": ["SALE", "OUTOFSTOCK", "SUSPENSION"],
            "page": 1,
            "size": 100,
            "orderType": "NO",
        }
        payload = await self.request("POST", "/v1/products/search", json_body=body)
        # 네이버 응답이 {"data": {...}} 래퍼 없이 최상위 {"contents": [...]}로 오는 경우도 있습니다.
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            data = payload if isinstance(payload, dict) else {}
        contents = data.get("contents") or data.get("content") or []
        if isinstance(contents, dict):
            contents = contents.get("contents") or []
        items: List[dict] = []
        for entry in contents:
            if not isinstance(entry, dict):
                continue
            items.extend(normalize_products(entry))
        # 같은 상품이 여러 채널로 중복되면 스마트스토어 기준으로 하나만 남깁니다.
        seen = set()
        unique = []
        for item in items:
            key = (item.get("channelProductNo") or item.get("productName"), item.get("status"))
            if key in seen:
                continue
            seen.add(key)
            unique.append(item)
        return unique

    # ── 상품 단건 조회·수정 (원상품) ──
    async def origin_product(self, origin_product_no: int) -> dict:
        """원상품 조회: GET /v2/products/origin-products/{originProductNo}"""
        return await self.request(
            "GET", "/v2/products/origin-products/{}".format(int(origin_product_no)))

    async def update_origin_product(self, origin_product_no: int, body: dict) -> dict:
        """원상품 수정: PUT /v2/products/origin-products/{originProductNo}

        PUT 은 전체 교체이므로, 조회 결과를 병합한 전체 본문을 넘겨야 합니다.
        """
        return await self.request(
            "PUT", "/v2/products/origin-products/{}".format(int(origin_product_no)),
            json_body=body)

    async def update_option_stock(self, origin_product_no: int, body: dict) -> dict:
        """상품 옵션 재고 변경: PUT /v1/products/origin-products/{originProductNo}/option-stock

        원상품 수정(PUT /v2)과 달리 '보낸 옵션만' 반영되고 보내지 않은 필드는 기존 값이
        유지됩니다. 다만 optionCombinations/optionStandards 안의 stockQuantity·price 는
        생략하면 0, usable 은 생략하면 true 로 바뀌므로 호출 전에 기존 값을 병합해야 합니다.
        """
        return await self.request(
            "PUT", "/v1/products/origin-products/{}/option-stock".format(int(origin_product_no)),
            json_body=body, allow_empty=True)

    # ── 상품 이미지 다건 등록 ──
    async def upload_images(self, files: List[Tuple[str, bytes, str]]) -> dict:
        """상품 이미지 다건 등록: POST /v1/product-images/upload (multipart/form-data).

        files 는 [(파일명, 바이트, MIME)] 입니다. 네이버는 스토어 계정당 이미지 업로드
        요청을 한 번에 1건만 받으므로('이전 요청이 진행중입니다' 오류) 직렬화합니다.
        """
        if not files:
            raise NaverError("업로드할 이미지 파일이 없습니다", code="BAD_REQUEST", status=400)
        if len(files) > MAX_UPLOAD_FILES:
            raise NaverError(
                "한 번에 최대 {}장까지 올릴 수 있습니다 (요청 {}장)".format(MAX_UPLOAD_FILES, len(files)),
                code="BAD_REQUEST", status=400)
        payload = [("imageFiles", (str(name), data, mime)) for name, data, mime in files]
        async with self._upload_lock:
            return await self.request("POST", "/v1/product-images/upload", files=payload)


def _short_body(res: httpx.Response, limit: int = 300) -> str:
    try:
        return res.text[:limit].replace("\n", " ")
    except Exception:
        return "(응답 본문 없음)"


def normalize_order(po: Dict[str, Any], wrapper: Optional[Dict[str, Any]] = None) -> dict:
    """상품주문(productOrder) 응답을 대시보드가 쓰는 얇은 형태로 바꿉니다."""
    wrapper = wrapper if isinstance(wrapper, dict) else {}
    claim_status = _pick(po, "claimStatus") or _pick(wrapper, "claimStatus") or ""
    claim_type = _pick(po, "claimType") or _pick(wrapper, "claimType") or ""
    status = str(_pick(po, "productOrderStatus", "productOrderStatusType", default="") or "")
    amount = _to_int(_pick(po, "initialPaymentAmount", "totalPaymentAmount",
                           "remainPaymentAmount", default=0))
    product_amount = _to_int(_pick(po, "initialProductAmount", "totalProductAmount", default=0))
    quantity = _to_int(_pick(po, "initialQuantity", "quantity", default=1), 1)
    payment_raw = _pick(po, "paymentDate", "initialPaymentDate", "orderDate")
    payment_dt = _parse_dt(payment_raw)
    name = _pick(po, "productName", "sellerProductName", "productNameText", default="(상품명 없음)")
    option = _pick(po, "productOption", "optionName", default="")
    if isinstance(option, str) and option and not str(name).endswith(str(option)):
        display_name = "{} ({})".format(name, option)
    else:
        display_name = str(name)
    product_order_id = str(_pick(po, "productOrderId", default=""))
    return {
        "productOrderId": product_order_id,
        "orderId": str(_pick(po, "orderId", default="")),
        "productId": str(_pick(po, "productId", default="")),
        "sellerProductId": str(_pick(po, "sellerProductId", "sellerProductCode", default="")),
        "productName": display_name,
        "quantity": quantity,
        "amount": amount,
        "productAmount": product_amount or amount,
        "status": status,
        "statusLabel": STATUS_LABEL.get(status, status or "상태미확인"),
        "claimStatus": str(claim_status),
        "claimType": str(claim_type),
        "paymentDate": payment_dt.isoformat() if payment_dt else None,
        "paymentDateRaw": str(payment_raw or ""),
    }


def normalize_products(entry: Dict[str, Any]) -> List[dict]:
    """상품 검색 결과 1건 → 판매상태·재고가 담긴 상품 목록."""
    origin = entry.get("originProduct") or {}
    channel = entry.get("channelProduct") or {}
    channels = entry.get("channelProducts") or []
    if not channel and isinstance(channels, list) and channels:
        channel = channels[0] if isinstance(channels[0], dict) else {}

    def build(ch: Dict[str, Any]) -> dict:
        name = _pick(ch, "name", "channelProductName") or _pick(origin, "name", default="(상품명 없음)")
        status = str(_pick(ch, "statusType") or _pick(origin, "statusType", default="") or "")
        stock = _pick(ch, "stockQuantity")
        if stock is None:
            stock = _pick(origin, "stockQuantity")
        sale_price = _pick(ch, "salePrice") or _pick(origin, "salePrice")
        return {
            "productName": str(name),
            "channelProductNo": str(_pick(ch, "channelProductNo", default="") or _pick(origin, "channelProductNo", default="")),
            "originProductNo": str(_pick(entry, "originProductNo", default="") or _pick(origin, "id", default="")),
            "status": status,
            "statusLabel": product_status_label(status),
            "stock": None if stock is None else _to_int(stock, 0),
            "salePrice": None if sale_price is None else _to_int(sale_price, 0),
        }

    base = build(channel)
    result = [base]
    for ch in channels[1:]:
        if isinstance(ch, dict):
            extra = build(ch)
            if extra.get("channelProductNo") and extra["channelProductNo"] != base.get("channelProductNo"):
                result.append(extra)
    return result


def product_status_label(status: str) -> str:
    return {
        "SALE": "판매중",
        "OUTOFSTOCK": "품절",
        "SUSPENSION": "판매중지",
        "WAIT": "판매대기",
        "CLOSE": "판매종료",
        "PROHIBITION": "판매금지",
        "UNADMISSION": "승인대기",
        "REJECTION": "승인거절",
        "DELETE": "삭제",
    }.get(status, status or "상태미확인")


# ─────────────────────────── 상품 단건 조회·수정 ───────────────────────────
# 원상품 수정(PUT)은 '전체 교체'라서, 조회 결과에 요청된 값만 병합해 보내야
# 나머지 정보(배송·옵션·이미지·혜택)가 지워지지 않습니다.
# 참고: 네이버 커머스API FAQ #25 / #26, (v2) 원상품 수정 문서.
PRODUCT_STATUS_EDITABLE = {"SALE", "SUSPENSION", "OUTOFSTOCK"}
PRODUCT_DISPLAY_EDITABLE = {"ON", "SUSPENSION", "WAIT"}
PRODUCT_DISPLAY_LABEL = {"ON": "전시중", "SUSPENSION": "전시중지", "WAIT": "전시대기"}
PRODUCT_PATCH_FIELDS = ("name", "salePrice", "stockQuantity", "leafCategoryId",
                        "statusType", "displayStatusType", "immediateDiscount",
                        "immediateDiscountPolicy", "clearImmediateDiscount",
                        "detailContent", "images")

# ── 이미지·상세페이지 제한 (네이버 커머스API 규격) ──
MAX_OPTIONAL_IMAGES = 9                     # 추가 이미지 최대 9장 (대표 1장과 합쳐 10장)
MAX_UPLOAD_FILES = 10                       # 이미지 다건 등록 API 1건당 최대 10개
MAX_UPLOAD_BYTES = 10 * 1024 * 1024 - 1     # 요청 1건 전체 10MB 미만
IMAGE_HOST = "shop-phinf.pstatic.net"       # 업로드 API 가 돌려주는 이미지 호스트

_PRODUCT_CACHE: Dict[str, Tuple[float, dict]] = {}
PRODUCT_CACHE_TTL = int(os.environ.get("PRODUCT_CACHE_TTL", "60"))   # 초 (단건 조회 캐시)


def parse_origin_product_no(value: Any) -> int:
    text = str(value if value is not None else "").strip()
    if not re.fullmatch(r"\d{1,20}", text):
        raise HTTPException(status_code=400, detail="원상품번호(originProductNo)는 숫자여야 합니다")
    return int(text)


def _cache_get_product(no: int) -> Optional[dict]:
    hit = _PRODUCT_CACHE.get(str(no))
    if not hit:
        return None
    saved_at, snapshot = hit
    if time.time() - saved_at > PRODUCT_CACHE_TTL:
        _PRODUCT_CACHE.pop(str(no), None)
        return None
    return snapshot


def _cache_put_product(no: int, snapshot: dict) -> None:
    if isinstance(snapshot, dict) and snapshot:
        _PRODUCT_CACHE[str(no)] = (time.time(), snapshot)


def invalidate_product_cache(no: Optional[int] = None) -> None:
    """상품 수정 뒤 재고·요약이 옛 값으로 보이지 않도록 캐시를 비웁니다."""
    if no is None:
        _PRODUCT_CACHE.clear()
    else:
        _PRODUCT_CACHE.pop(str(no), None)


def _same(a: Any, b: Any) -> bool:
    try:
        return json.dumps(a, sort_keys=True, ensure_ascii=False, default=str) == \
            json.dumps(b, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        return a == b


# ──────────────── 상세페이지(detailContent)·이미지(images) ────────────────
def text_signature(text: str) -> dict:
    """상세페이지 HTML 은 길어서 응답에 그대로 싣지 않고 비교용 요약만 만듭니다."""
    raw = text.encode("utf-8")
    return {"length": len(text), "sha1": hashlib.sha1(raw).hexdigest()[:12],
            "preview": text[:60]}


def _image_url(value: Any, label: str) -> str:
    """'https://…' 문자열과 {"url": "https://…"} 를 모두 받아 URL 문자열로 바꿉니다."""
    url = value
    if isinstance(url, dict):
        url = url.get("url")
    if not isinstance(url, str) or not url.strip():
        raise HTTPException(status_code=400,
                            detail='{} 는 이미지 URL 문자열 또는 {{"url": "…"}} 형식이어야 합니다'.format(label))
    url = url.strip()
    if not re.match(r"^https?://", url, re.I):
        raise HTTPException(status_code=400, detail="{} URL 은 http(s):// 로 시작해야 합니다".format(label))
    if len(url) > 2000:
        raise HTTPException(status_code=400, detail="{} URL 이 너무 깁니다".format(label))
    return url


def normalize_images_request(spec: Any) -> dict:
    """PATCH images 요청 → {'representativeImage': url, 'optionalImages': [url, …]}.

    보낸 항목만 돌려줍니다(보내지 않은 항목은 기존 이미지를 유지).
    """
    if isinstance(spec, str):                       # 대표 이미지 한 장만 보내는 축약형
        return {"representativeImage": _image_url(spec, "대표 이미지")}
    if not isinstance(spec, dict):
        raise HTTPException(status_code=400,
                            detail="images 는 {representativeImage, optionalImages} 형식이어야 합니다")
    unknown = set(spec) - {"representativeImage", "optionalImages"}
    if unknown:
        raise HTTPException(status_code=400,
                            detail="images 에 알 수 없는 항목이 있습니다: " + ", ".join(sorted(unknown)))
    out: Dict[str, Any] = {}
    if "representativeImage" in spec:
        if spec["representativeImage"] is None:
            raise HTTPException(status_code=400, detail="대표 이미지(representativeImage)는 비울 수 없습니다")
        out["representativeImage"] = _image_url(spec["representativeImage"], "대표 이미지")
    if "optionalImages" in spec:
        raw = spec["optionalImages"]
        if raw is None:
            raw = []
        if not isinstance(raw, (list, tuple)):
            raise HTTPException(status_code=400, detail="optionalImages 는 이미지 URL 목록이어야 합니다")
        if len(raw) > MAX_OPTIONAL_IMAGES:
            raise HTTPException(
                status_code=400,
                detail="추가 이미지는 최대 {}장까지 넣을 수 있습니다 (요청 {}장)".format(
                    MAX_OPTIONAL_IMAGES, len(raw)))
        out["optionalImages"] = [_image_url(item, "추가 이미지 {}".format(i + 1))
                                for i, item in enumerate(raw)]
    if not out:
        raise HTTPException(status_code=400,
                            detail="images 에 representativeImage·optionalImages 중 하나는 있어야 합니다")
    return out


def images_view(images: Any) -> dict:
    """원상품 images → {representativeImage: {url}, optionalImages: [{url}, …]}."""
    images = images if isinstance(images, dict) else {}
    rep = images.get("representativeImage")
    rep_url = rep.get("url") if isinstance(rep, dict) else (rep if isinstance(rep, str) else "")
    optional: List[dict] = []
    raw_optional = images.get("optionalImages")
    if isinstance(raw_optional, list):
        for item in raw_optional:
            url = item.get("url") if isinstance(item, dict) else (item if isinstance(item, str) else "")
            if url:
                optional.append({"url": str(url)})
    return {"representativeImage": {"url": str(rep_url or "")}, "optionalImages": optional}


def _sniff_image_mime(data: bytes) -> Optional[str]:
    """파일 이름이 아니라 실제 바이트(포맷)로 MIME 을 정합니다 (네이버 검사 기준)."""
    if not data:
        return None
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:2] == b"BM" and len(data) > 14:
        return "image/bmp"
    return None


def _clean_filename(value: Any) -> str:
    """multipart 파일명이 utf-8 바이트로 그대로 들어온 경우를 되살립니다."""
    name = str(value or "")
    if not name:
        return ""
    try:
        raw = name.encode("latin-1")
    except UnicodeEncodeError:
        return name
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return name


def parse_multipart_files(body: bytes, content_type: str) -> List[Tuple[str, str, bytes]]:
    """multipart/form-data → [(필드명, 파일명, 바이트)].

    표준 라이브러리(email)만 씁니다. python-multipart 를 서버에 새로 설치하지 않아도 되도록
    직접 파싱합니다(설치는 server.py 파일 교체만으로 끝나야 합니다).
    """
    if not content_type or not content_type.lower().startswith("multipart/form-data"):
        raise HTTPException(status_code=400,
                            detail="multipart/form-data 형식으로 올려 주세요 (파일 필드: file 또는 imageFiles)")
    head = "Content-Type: {}\r\nMIME-Version: 1.0\r\n\r\n".format(content_type).encode("utf-8")
    try:
        # policy=default 를 쓰면 한글 파일명이 깨지지 않고, 파일 본문은 바이트 그대로 나옵니다.
        message = email.message_from_bytes(head + body, policy=email.policy.default)
    except Exception as exc:  # 본문이 잘린 경우 등
        raise HTTPException(status_code=400, detail="업로드 본문을 해석하지 못했습니다: {}".format(exc))
    if not message.is_multipart():
        raise HTTPException(status_code=400, detail="업로드 본문이 multipart 형식이 아닙니다")
    out: List[Tuple[str, str, bytes]] = []
    for part in message.get_payload():
        if not isinstance(part, EmailMessage):
            continue
        field = str(part.get_param("name", header="content-disposition") or "")
        filename = _clean_filename(os.path.basename(str(part.get_filename() or "")))
        data = part.get_payload(decode=True)
        out.append((field, filename, data if isinstance(data, bytes) else b""))
    return out


def normalize_upload_response(payload: Any) -> List[dict]:
    """네이버 업로드 응답 {"images": [{"url": …}]} → [{"url": …}] (모양 차이에 관대하게)."""
    payload = payload if isinstance(payload, dict) else {}
    raw = payload.get("images")
    if raw is None and isinstance(payload.get("data"), dict):
        raw = payload["data"].get("images")
    if isinstance(raw, dict):
        raw = [raw]
    out: List[dict] = []
    for item in raw or []:
        url = item.get("url") if isinstance(item, dict) else item
        if isinstance(url, str) and url.strip():
            out.append({"url": url.strip()})
    return out


def _discount_view(policy: Any) -> Optional[dict]:
    if not isinstance(policy, dict):
        return None
    method = policy.get("discountMethod")
    if not isinstance(method, dict):
        return None
    value = _to_int(method.get("value"))
    if value <= 0:
        return None
    return {
        "value": value,
        "unitType": str(method.get("unitType") or "WON"),
        "startDate": method.get("startDate"),
        "endDate": method.get("endDate"),
    }


def _normalize_discount_date(value: Any, kind: str) -> str:
    """네이버는 할인 시작 분을 00/10/20…, 종료 분을 09/19/… 로만 받습니다."""
    dt = _parse_dt(value)
    if dt is None:
        raise HTTPException(
            status_code=400,
            detail="할인 기간 형식이 올바르지 않습니다 (예: 2026-12-10T00:00:00+09:00)")
    minute = dt.minute - (dt.minute % 10)
    if kind == "end":
        minute += 9
    if minute > 59:          # 50분대 종료는 59분으로 맞춥니다
        minute = 59
    dt = dt.replace(minute=minute, second=0, microsecond=0)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000+09:00")


def build_discount_policy(spec: Any, existing: Any, sale_price: int) -> dict:
    """요청한 즉시할인을 네이버 immediateDiscountPolicy 구조로 바꿉니다.

    spec 은 숫자(원) 또는 {value, unitType, startDate, endDate} 입니다.
    기간을 보내지 않으면 기존 할인 기간을 그대로 이어받습니다.
    """
    if isinstance(spec, bool):
        raise HTTPException(status_code=400, detail="immediateDiscount 형식이 올바르지 않습니다")
    if isinstance(spec, (int, float)):
        spec = {"value": int(spec), "unitType": "WON"}
    if not isinstance(spec, dict):
        raise HTTPException(
            status_code=400,
            detail="immediateDiscount 는 숫자(원) 또는 {value, unitType} 형식이어야 합니다")
    unknown = set(spec) - {"value", "unitType", "startDate", "endDate"}
    if unknown:
        raise HTTPException(status_code=400,
                            detail="immediateDiscount 에 알 수 없는 항목이 있습니다: " + ", ".join(sorted(unknown)))
    if spec.get("value") is None:
        raise HTTPException(status_code=400, detail="immediateDiscount.value(할인 값)가 필요합니다")
    value = _to_int(spec.get("value"), -1)
    if value < 1:
        raise HTTPException(status_code=400,
                            detail="즉시할인 값은 1 이상이어야 합니다 (할인을 끄려면 immediateDiscount:null)")

    unit = str(spec.get("unitType") or "WON").strip().upper()
    if unit in {"원", "KRW", "W", "₩"}:
        unit = "WON"
    if unit in {"%", "RATE"}:
        unit = "PERCENT"
    if unit not in {"WON", "PERCENT"}:
        raise HTTPException(status_code=400, detail="unitType 은 WON(원) 또는 PERCENT(%)만 됩니다")

    if unit == "WON":
        if value < 10:
            raise HTTPException(status_code=400, detail="즉시할인 금액(정액)은 10원 이상이어야 합니다")
        if value > 10_000_000:
            raise HTTPException(status_code=400, detail="즉시할인 금액은 10,000,000원 이하여야 합니다")
        if sale_price and value >= sale_price:
            raise HTTPException(status_code=400,
                                detail="즉시할인 금액은 판매가({:,}원)보다 작아야 합니다".format(sale_price))
    else:
        if value > 100:
            raise HTTPException(status_code=400, detail="즉시할인 비율은 100% 이하여야 합니다")

    method_existing = existing.get("discountMethod") if isinstance(existing, dict) else None
    method_existing = method_existing if isinstance(method_existing, dict) else {}
    start_raw = spec.get("startDate") or method_existing.get("startDate")
    end_raw = spec.get("endDate") or method_existing.get("endDate")

    method: Dict[str, Any] = {"value": value, "unitType": unit}
    if start_raw:
        method["startDate"] = _normalize_discount_date(start_raw, "start")
    if end_raw:
        method["endDate"] = _normalize_discount_date(end_raw, "end")
    if method.get("startDate") and method.get("endDate") and method["endDate"] <= method["startDate"]:
        raise HTTPException(status_code=400, detail="할인 종료일이 시작일보다 뒤여야 합니다")
    return {"discountMethod": method}


def _option_info(snapshot: dict) -> dict:
    """조회 결과의 originProduct.detailAttribute.optionInfo (없으면 빈 dict)."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    origin = snapshot.get("originProduct") if isinstance(snapshot.get("originProduct"), dict) else {}
    detail = origin.get("detailAttribute") if isinstance(origin.get("detailAttribute"), dict) else {}
    info = detail.get("optionInfo")
    return info if isinstance(info, dict) else {}


def _option_list(info: dict, key: str) -> List[dict]:
    value = info.get(key)
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _option_groups(snapshot: dict) -> Tuple[List[dict], List[dict], Optional[bool]]:
    """(조합형 옵션, 표준형 옵션, 옵션 재고 수량 관리 사용 여부)."""
    info = _option_info(snapshot)
    use = info.get("useStockManagement")
    return (_option_list(info, "optionCombinations"),
            _option_list(info, "optionStandards"),
            use if isinstance(use, bool) else None)


def _option_name(entry: dict) -> str:
    names = [str(entry.get("optionName{}".format(i)) or "").strip() for i in range(1, 5)]
    return " / ".join(name for name in names if name)


def options_view(snapshot: dict) -> List[dict]:
    """옵션별 재고·옵션가·사용여부 — 현황판이 옵션 id 를 고를 때 쓰는 목록."""
    combos, standards, _ = _option_groups(snapshot)
    out: List[dict] = []
    for kind, entries in (("COMBINATION", combos), ("STANDARD", standards)):
        for entry in entries:
            stock = entry.get("stockQuantity")
            price = entry.get("price")
            out.append({
                "id": _to_int(entry.get("id")),
                "type": kind,
                "name": _option_name(entry),
                "stockQuantity": None if stock is None else _to_int(stock),
                "price": None if price is None else _to_int(price),
                "usable": True if entry.get("usable") is None else bool(entry.get("usable")),
            })
    return out


def summarize_product(snapshot: dict, origin_product_no: Optional[int] = None) -> dict:
    """원상품 조회/수정 응답을 현황판이 쓰는 얇은 형태로 바꿉니다."""
    snapshot = snapshot if isinstance(snapshot, dict) else {}
    origin = snapshot.get("originProduct") if isinstance(snapshot.get("originProduct"), dict) else {}
    channel = snapshot.get("smartstoreChannelProduct") if isinstance(snapshot.get("smartstoreChannelProduct"), dict) else {}
    detail = origin.get("detailAttribute") if isinstance(origin.get("detailAttribute"), dict) else {}
    benefit = origin.get("customerBenefit") if isinstance(origin.get("customerBenefit"), dict) else {}

    discount = _discount_view(benefit.get("immediateDiscountPolicy"))
    price = _to_int(origin.get("salePrice"))
    if discount:
        if discount["unitType"] == "PERCENT":
            effective = max(0, int(round(price * (100 - discount["value"]) / 100)))
        else:
            effective = max(0, price - discount["value"])
    else:
        effective = price

    options = detail.get("optionInfo") if isinstance(detail.get("optionInfo"), dict) else {}
    combos = options.get("optionCombinations")
    combos = combos if isinstance(combos, list) else []
    standards = options.get("optionStandards")
    standards = standards if isinstance(standards, list) else []
    status = str(origin.get("statusType") or "")
    display = str(channel.get("channelProductDisplayStatusType") or "")
    no = origin_product_no if origin_product_no is not None else snapshot.get("originProductNo")
    detail_content = origin.get("detailContent")
    detail_content = detail_content if isinstance(detail_content, str) else ""

    return {
        "originProductNo": str(no if no is not None else ""),
        "smartstoreChannelProductNo": str(snapshot.get("smartstoreChannelProductNo") or ""),
        "name": str(origin.get("name") or ""),
        "channelProductName": channel.get("channelProductName"),
        "salePrice": price,
        "stockQuantity": None if origin.get("stockQuantity") is None else _to_int(origin.get("stockQuantity")),
        "immediateDiscount": discount,
        "effectivePrice": effective,
        "leafCategoryId": str(origin.get("leafCategoryId") or ""),
        "statusType": status,
        "statusLabel": product_status_label(status),
        "displayStatusType": display,
        "displayLabel": PRODUCT_DISPLAY_LABEL.get(display, display),
        "hasOptions": bool(combos or standards),
        "optionCount": len(combos) + len(standards),
        "optionStockSum": sum(_to_int(o.get("stockQuantity")) for o in combos + standards
                              if isinstance(o, dict)),
        "options": options_view(snapshot),
        "useStockManagement": options.get("useStockManagement") if isinstance(options.get("useStockManagement"), bool) else None,
        "saleStartDate": origin.get("saleStartDate"),
        "saleEndDate": origin.get("saleEndDate"),
        # v2.2.0 — 상세페이지·이미지 (읽기)
        "detailContent": detail_content,
        "detailContentLength": len(detail_content),
        "images": images_view(origin.get("images")),
        "editableStatusTypes": sorted(PRODUCT_STATUS_EDITABLE),
        "editableDisplayStatusTypes": sorted(PRODUCT_DISPLAY_EDITABLE),
    }


def _has_catalog(origin: dict) -> bool:
    detail = origin.get("detailAttribute") if isinstance(origin.get("detailAttribute"), dict) else {}
    search = detail.get("naverShoppingSearchInfo") if isinstance(detail.get("naverShoppingSearchInfo"), dict) else {}
    return bool(search.get("modelId") or search.get("catalogMatchingYn"))


def build_origin_product_update(snapshot: dict, body: "ProductPatchBody") -> Tuple[dict, Dict[str, Any], List[str]]:
    """조회 결과 + 요청 필드 → 원상품 수정(PUT) 본문·변경 내역·주의사항.

    - 요청에 없는 항목은 조회 결과 그대로 되돌려 보내 기존 값을 유지합니다.
    - detailContent / productInfoProvidedNotice / leafCategoryId / stockQuantity 는
      생략만으로 기존 값이 유지되는 필드라서, 바꿀 때만 본문에 넣습니다.
    """
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("originProduct"), dict) \
            or not snapshot["originProduct"]:
        raise NaverError("네이버 응답에 원상품 정보(originProduct)가 없습니다", code="BAD_RESPONSE")
    channel_src = snapshot.get("smartstoreChannelProduct")
    if not isinstance(channel_src, dict) or not channel_src:
        raise NaverError("스마트스토어 채널상품 정보(smartstoreChannelProduct)가 없어 수정할 수 없습니다",
                         code="BAD_RESPONSE")

    original = snapshot["originProduct"]
    origin = copy.deepcopy(original)
    channel = copy.deepcopy(channel_src)
    warnings: List[str] = []
    changes: Dict[str, Any] = {}

    missing = [k for k in ("name", "images", "salePrice", "detailAttribute", "statusType")
               if k not in origin and not (k == "images" and "images" in body.model_fields_set)]
    if missing:
        raise NaverError("원상품 정보에 수정에 필요한 항목이 없습니다: " + ", ".join(missing),
                         code="BAD_RESPONSE")

    # ── 요청에서 빼야 하는 필드 정리 ──
    origin.pop("detailContent", None)          # 생략 시 기존 상세(스마트에디터 ONE 포함) 유지
    detail = origin.get("detailAttribute")
    if isinstance(detail, dict):
        detail.pop("productInfoProvidedNotice", None)      # 생략 시 기존 고시 정보 유지
        search = detail.get("naverShoppingSearchInfo")
        if isinstance(search, dict):
            search.pop("catalogMatchingYn", None)          # 조회 전용
            search.pop("matchedCatalogId", None)           # 조회 전용
    benefit = origin.get("customerBenefit")
    if isinstance(benefit, dict):
        benefit.pop("promotionDiscountPolicies", None)     # 조회 전용(생략 시 기존 값 유지)
    origin.pop("leafCategoryId", None)         # 생략 시 기존 값 유지 → 바꿀 때만 넣습니다
    origin.pop("stockQuantity", None)          # 생략 시 기존 재고 유지 → 바꿀 때만 넣습니다

    # ── 상품명 ──
    if body.name is not None:
        name = str(body.name).strip()
        if not name:
            raise HTTPException(status_code=400, detail="상품명(name)을 비울 수 없습니다")
        if len(name) > 100:
            raise HTTPException(status_code=400, detail="상품명은 100자 이하여야 합니다")
        changes["name"] = {"before": original.get("name"), "after": name}
        origin["name"] = name

    # ── 판매가 ──
    if body.salePrice is not None:
        price = _to_int(body.salePrice, -1)
        if not 1 <= price <= 999_999_990:
            raise HTTPException(status_code=400, detail="판매가(salePrice)는 1~999,999,990원 사이여야 합니다")
        changes["salePrice"] = {"before": _to_int(original.get("salePrice")), "after": price}
        origin["salePrice"] = price
    sale_price_now = _to_int(origin.get("salePrice"))

    # ── 카테고리 ──
    if body.leafCategoryId is not None:
        category = str(body.leafCategoryId).strip()
        if not re.fullmatch(r"\d+", category):
            raise HTTPException(status_code=400, detail="카테고리 ID(leafCategoryId)는 숫자여야 합니다")
        changes["leafCategoryId"] = {"before": str(original.get("leafCategoryId") or ""), "after": category}
        origin["leafCategoryId"] = category
        if _has_catalog(origin):
            warnings.append("카탈로그(모델)에 연결된 상품이라 카테고리 변경이 무시되거나 거절될 수 있습니다.")

    # ── 재고 ──
    cur_stock = original.get("stockQuantity")
    cur_stock = None if cur_stock is None else _to_int(cur_stock)
    if body.stockQuantity is not None:
        stock = _to_int(body.stockQuantity, -1)
        if not 0 <= stock <= 99_999_999:
            raise HTTPException(status_code=400, detail="재고 수량(stockQuantity)은 0~99,999,999 사이여야 합니다")
        changes["stockQuantity"] = {"before": cur_stock, "after": stock}
        origin["stockQuantity"] = stock

    # ── 판매상태 (수정 API 는 SALE / SUSPENSION 만 허용, 품절은 재고 0 으로 표현) ──
    cur_status = str(original.get("statusType") or "")
    req_status = str(body.statusType or "").strip().upper() or None
    if "statusType" in body.model_fields_set and req_status is None:
        raise HTTPException(status_code=400,
                            detail="statusType 이 비어 있습니다 (SALE·SUSPENSION·OUTOFSTOCK 중 하나)")
    if req_status is not None and req_status not in PRODUCT_STATUS_EDITABLE:
        raise HTTPException(
            status_code=400,
            detail="statusType 은 SALE(판매중)·SUSPENSION(판매중지)·OUTOFSTOCK(품절)만 지원합니다. "
                   "판매대기·판매종료 등은 스마트스토어센터에서 바꿔 주세요.")
    if req_status == "OUTOFSTOCK":
        if body.stockQuantity is None:
            changes["stockQuantity"] = {"before": cur_stock, "after": 0}
            origin["stockQuantity"] = 0
        origin["statusType"] = "SALE"
        warnings.append("품절은 재고 0으로 저장됩니다(네이버 규칙) — 상태 코드 OUTOFSTOCK은 전송하지 않았습니다.")
    elif req_status is not None:
        origin["statusType"] = req_status
    elif cur_status in ("SALE", "OUTOFSTOCK"):
        origin["statusType"] = "SALE"
    elif cur_status == "SUSPENSION":
        origin["statusType"] = "SUSPENSION"
    else:
        raise HTTPException(
            status_code=400,
            detail="이 상품은 판매상태가 {} 라서 이 API로 수정할 수 없습니다. "
                   "스마트스토어센터에서 상태를 바꾸거나 statusType 을 함께 보내 주세요."
                   .format(product_status_label(cur_status)))

    result_stock = origin.get("stockQuantity", cur_stock)
    if req_status == "SALE" and (result_stock or 0) <= 0:
        raise HTTPException(
            status_code=400,
            detail="판매중으로 바꾸려면 재고 수량(stockQuantity)을 1개 이상 함께 보내야 합니다")
    if origin["statusType"] == "SALE" and result_stock is not None and result_stock == 0:
        if cur_status == "OUTOFSTOCK" and body.stockQuantity is None:
            # 품절 상태에서 다른 항목만 고치는 경우: 재고 0을 명시해 상태를 그대로 둡니다.
            origin["stockQuantity"] = 0
        warnings.append("재고가 0이라 실제로는 품절(OUTOFSTOCK)로 저장됩니다.")
    if req_status is not None and req_status != cur_status:
        changes["statusType"] = {"before": cur_status, "after": req_status}

    # ── 전시상태 (스마트스토어 채널) ──
    cur_display = channel.get("channelProductDisplayStatusType")
    if body.displayStatusType is not None:
        display = str(body.displayStatusType).strip().upper()
        if display not in PRODUCT_DISPLAY_EDITABLE:
            raise HTTPException(status_code=400,
                                detail="displayStatusType 은 ON(전시중)·SUSPENSION(전시중지)·WAIT(전시대기)만 됩니다")
        changes["displayStatusType"] = {"before": cur_display, "after": display}
        channel["channelProductDisplayStatusType"] = display
    if channel.get("channelProductDisplayStatusType") not in PRODUCT_DISPLAY_EDITABLE:
        channel["channelProductDisplayStatusType"] = "ON"
    if not isinstance(channel.get("naverShoppingRegistration"), bool):
        channel["naverShoppingRegistration"] = False

    # ── 즉시할인 ──
    fields = body.model_fields_set
    discount_key = None
    if "immediateDiscount" in fields:
        discount_key = "immediateDiscount"
    if "immediateDiscountPolicy" in fields:
        if discount_key:
            raise HTTPException(status_code=400,
                                detail="immediateDiscount 와 immediateDiscountPolicy 중 하나만 보내 주세요")
        discount_key = "immediateDiscountPolicy"
    clear_discount = bool(body.clearImmediateDiscount)
    if discount_key and getattr(body, discount_key) is None:
        clear_discount = True

    benefit = origin.get("customerBenefit")
    benefit = benefit if isinstance(benefit, dict) else None
    current_policy = benefit.get("immediateDiscountPolicy") if benefit else None
    if clear_discount:
        if benefit is not None:
            benefit.pop("immediateDiscountPolicy", None)
        changes["immediateDiscount"] = {"before": _discount_view(current_policy), "after": None}
    elif discount_key:
        policy = build_discount_policy(getattr(body, discount_key), current_policy, sale_price_now)
        if benefit is None:
            benefit = origin.get("customerBenefit")
            benefit = benefit if isinstance(benefit, dict) else {}
            origin["customerBenefit"] = benefit
        benefit["immediateDiscountPolicy"] = policy
        changes["immediateDiscount"] = {"before": _discount_view(current_policy),
                                        "after": _discount_view(policy)}
    if isinstance(origin.get("customerBenefit"), dict) and not origin["customerBenefit"]:
        origin.pop("customerBenefit", None)

    # ── 상세페이지 (보낸 경우에만 반영 / 생략하면 스마트에디터 ONE 포함 기존 상세 유지) ──
    if "detailContent" in fields:
        content = body.detailContent
        if content is None:
            raise HTTPException(
                status_code=400,
                detail="detailContent 는 문자열이어야 합니다 (기존 상세를 그대로 두려면 항목을 빼 주세요)")
        content = str(content)
        before_content = original.get("detailContent")
        before_content = before_content if isinstance(before_content, str) else ""
        changes["detailContent"] = {"before": text_signature(before_content),
                                    "after": text_signature(content)}
        origin["detailContent"] = content
        if not content.strip():
            warnings.append("상세페이지(detailContent)가 비어 있습니다. 네이버가 빈 상세를 거절할 수 있습니다.")
        elif len(content) > 500_000:
            warnings.append("상세페이지가 50만자를 넘습니다. 네이버가 처리하지 못할 수 있으니 저장 결과를 확인해 주세요.")

    # ── 이미지 (대표·추가 중 보낸 것만 교체 / 생략하면 기존 이미지 유지) ──
    if "images" in fields:
        spec = normalize_images_request(body.images)
        current_images = images_view(origin.get("images"))
        images_raw = origin.get("images")
        merged_images = copy.deepcopy(images_raw) if isinstance(images_raw, dict) else {}
        merged_images.setdefault("representativeImage", dict(current_images["representativeImage"]))
        if not isinstance(merged_images.get("optionalImages"), list):
            merged_images["optionalImages"] = [dict(x) for x in current_images["optionalImages"]]
        if "representativeImage" in spec:
            merged_images["representativeImage"] = {"url": spec["representativeImage"]}
        if "optionalImages" in spec:
            merged_images["optionalImages"] = [{"url": url} for url in spec["optionalImages"]]
        changes["images"] = {"before": current_images, "after": images_view(merged_images)}
        origin["images"] = merged_images
        all_urls = [merged_images["representativeImage"]["url"]] + \
                   [x["url"] for x in merged_images["optionalImages"]]
        if any(url and IMAGE_HOST not in url for url in all_urls):
            warnings.append("이미지 URL 은 '상품 이미지 다건 등록 API'(POST /api/images/upload)가 "
                            "돌려준 URL 만 사용할 수 있습니다.")
        if not merged_images["representativeImage"]["url"]:
            raise HTTPException(status_code=400,
                                detail="대표 이미지(representativeImage)가 없습니다. images.representativeImage 를 함께 보내 주세요")

    # ── 옵션 상품 안내 ──
    if isinstance(detail, dict):
        option_info = detail.get("optionInfo") if isinstance(detail.get("optionInfo"), dict) else {}
        combos = option_info.get("optionCombinations") if isinstance(option_info.get("optionCombinations"), list) else []
        standards = option_info.get("optionStandards") if isinstance(option_info.get("optionStandards"), list) else []
        if (combos or standards) and body.stockQuantity is not None:
            product_no = snapshot.get("originProductNo") or snapshot.get("smartstoreChannelProductNo") or "{origin_product_no}"
            warnings.append("옵션 상품입니다. 상품 전체 재고만 바뀌고 옵션별 재고는 그대로입니다 "
                            "(옵션별 재고는 PUT /api/products/{}/option-stock 로 바꿀 수 있습니다)."
                            .format(product_no))

    body_out: Dict[str, Any] = {"originProduct": origin, "smartstoreChannelProduct": channel}
    window = snapshot.get("windowChannelProduct")
    if isinstance(window, dict) and window.get("channelNo"):
        body_out["windowChannelProduct"] = copy.deepcopy(window)
    if isinstance(snapshot.get("groupProduct"), dict):
        warnings.append("그룹상품입니다. 그룹 정보는 수정 요청에 넣지 않았습니다(원상품만 수정).")
    return body_out, changes, warnings


def _preview_request(body_out: dict) -> dict:
    """dryRun 응답용 요약 (전체 본문은 너무 큽니다)."""
    origin = body_out.get("originProduct") or {}
    channel = body_out.get("smartstoreChannelProduct") or {}
    return {
        "name": origin.get("name"),
        "salePrice": origin.get("salePrice"),
        "stockQuantity": origin.get("stockQuantity"),
        "statusType": origin.get("statusType"),
        "leafCategoryId": origin.get("leafCategoryId"),
        "displayStatusType": channel.get("channelProductDisplayStatusType"),
        "immediateDiscount": _discount_view((origin.get("customerBenefit") or {}).get("immediateDiscountPolicy")),
        "detailContentIncluded": "detailContent" in origin,
        "detailContentLength": len(origin.get("detailContent") or ""),
        "images": images_view(origin.get("images")),
    }


# ─────────────────── 옵션별 재고 수정 (v2.3.0) ───────────────────
# 네이버 '상품 옵션 재고 변경' API 는 보낸 옵션만 반영하지만, 옵션 안의
# stockQuantity·price 는 생략하면 0, usable 은 생략하면 true 로 바뀝니다.
# 그래서 항상 조회 결과와 병합한 뒤 보냅니다.
# 참고: 커머스API '상품 옵션 재고 변경'(PUT /v1/products/origin-products/{no}/option-stock)
MAX_OPTION_STOCK = 99_999_999
MAX_OPTION_PRICE = 999_999_990
OPTION_STOCK_ENTRY_FIELDS = ("id", "stockQuantity", "price", "usable")
OPTION_INFO_FIELDS = ("optionCombinations", "optionStandards", "useStockManagement")
OPTION_KIND_KEY = (("COMBINATION", "optionCombinations"), ("STANDARD", "optionStandards"))


def _strict_int(value: Any, label: str) -> int:
    """요청에서 온 숫자를 엄격하게 정수로 바꿉니다(소수·문자 섞임 방지)."""
    if isinstance(value, bool) or value is None:
        raise HTTPException(status_code=400, detail="{}는 숫자여야 합니다".format(label))
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != int(value):
            raise HTTPException(status_code=400, detail="{}는 정수여야 합니다".format(label))
        return int(value)
    text = str(value).replace(",", "").strip()
    if not re.fullmatch(r"-?\d{1,15}", text):
        raise HTTPException(status_code=400, detail="{}는 숫자여야 합니다".format(label))
    return int(text)


def parse_option_stock_body(body: "OptionStockBody") -> List[dict]:
    """요청 본문 → 옵션 항목 목록. optionInfo 래퍼와 간편 리스트 둘 다 받습니다."""
    batches: List[Tuple[str, Any]] = []
    info = body.optionInfo
    if info is not None:
        if not isinstance(info, dict):
            raise HTTPException(status_code=400, detail="optionInfo 는 객체({...})여야 합니다")
        unknown = sorted(set(info) - set(OPTION_INFO_FIELDS))
        if unknown:
            raise HTTPException(status_code=400,
                                detail="optionInfo 에 알 수 없는 항목이 있습니다: " + ", ".join(unknown))
        if "useStockManagement" in info and not isinstance(info.get("useStockManagement"), bool):
            raise HTTPException(status_code=400,
                                detail="optionInfo.useStockManagement 는 true / false 여야 합니다")
        for key in ("optionCombinations", "optionStandards"):
            if key in info:
                batches.append(("optionInfo." + key, info[key]))
    for key in ("optionCombinations", "optionStandards"):
        top = getattr(body, key)
        if top is not None:
            batches.append((key, top))

    entries: List[dict] = []
    for label, value in batches:
        if not isinstance(value, list):
            raise HTTPException(status_code=400, detail="{} 는 목록([...])이어야 합니다".format(label))
        for item in value:
            if not isinstance(item, dict):
                raise HTTPException(status_code=400,
                                    detail="{} 항목은 객체({...})여야 합니다".format(label))
            entries.append(item)
    if not entries:
        raise HTTPException(
            status_code=400,
            detail="바꿀 옵션이 없습니다 — optionCombinations(또는 optionStandards)에 "
                   "[{\"id\": 123, \"stockQuantity\": 5}] 형식으로 보내 주세요")
    return entries


def build_option_stock_update(snapshot: dict, body: "OptionStockBody", no: int) -> dict:
    """조회 결과 + 요청 → 옵션 재고 변경(PUT) 본문·변경 내역·주의사항.

    - 보낸 옵션만 본문에 넣고, 생략한 price·usable 은 기존 값과 병합합니다.
    - optionInfo(combo/standard)의 id 는 상품 조회 결과의 옵션 id 여야 합니다.
    """
    origin = snapshot.get("originProduct") if isinstance(snapshot.get("originProduct"), dict) else {}
    combos, standards, use_now = _option_groups(snapshot)

    known: Dict[int, dict] = {}
    for kind, entries in (("COMBINATION", combos), ("STANDARD", standards)):
        for entry in entries:
            oid = _to_int(entry.get("id"))
            if oid:
                known[oid] = {"type": kind, "entry": entry}
    if not known:
        raise HTTPException(
            status_code=400,
            detail="원상품 {} 에는 조합형·표준형 옵션이 없습니다. 옵션이 없는 상품의 재고는 "
                   "PATCH /api/products/{} 의 stockQuantity 로 바꿔 주세요".format(no, no))

    warnings: List[str] = []
    cur_sale_price = _to_int(origin.get("salePrice"))

    # ── 판매가 ──
    sale_req: Any = body.productSalePrice
    if isinstance(sale_req, dict):
        unknown = sorted(set(sale_req) - {"salePrice"})
        if unknown:
            raise HTTPException(status_code=400,
                                detail="productSalePrice 에 알 수 없는 항목이 있습니다: " + ", ".join(unknown))
        sale_req = sale_req.get("salePrice")
    if sale_req is None:
        sale_after = cur_sale_price
        if not 1 <= sale_after <= MAX_OPTION_PRICE:
            raise HTTPException(status_code=400,
                                detail="상품 판매가(salePrice)를 확인하지 못했습니다. "
                                       "productSalePrice.salePrice 를 함께 보내 주세요")
    else:
        sale_after = _strict_int(sale_req, "productSalePrice.salePrice")
        if not 1 <= sale_after <= MAX_OPTION_PRICE:
            raise HTTPException(status_code=400,
                                detail="productSalePrice.salePrice 는 1~999,999,990원 사이여야 합니다")
        if sale_after != cur_sale_price:
            warnings.append("상품 판매가가 {}원 → {}원으로 함께 바뀝니다.".format(cur_sale_price, sale_after))

    # ── 옵션별 값 병합 ──
    selected: Dict[str, List[dict]] = {"COMBINATION": [], "STANDARD": []}
    changes_options: List[dict] = []
    seen: Dict[int, None] = {}
    sent_stock: set = set()          # 재고 수량을 직접 보낸 옵션 id
    for item in parse_option_stock_body(body):
        unknown = sorted(set(item) - set(OPTION_STOCK_ENTRY_FIELDS))
        if unknown:
            raise HTTPException(status_code=400,
                                detail="옵션 항목에 알 수 없는 값이 있습니다: " + ", ".join(unknown) +
                                       " (id·stockQuantity·price·usable 만 됩니다)")
        if item.get("id") in (None, ""):
            raise HTTPException(status_code=400, detail="옵션 항목에 id 가 필요합니다")
        oid = _strict_int(item.get("id"), "옵션 id")
        if oid in seen:
            raise HTTPException(status_code=400, detail="같은 옵션 id 가 두 번 들어 있습니다: {}".format(oid))
        seen[oid] = None
        if oid not in known:
            raise HTTPException(
                status_code=400,
                detail="이 상품에 없는 옵션 id 입니다: {} (사용 가능한 id: {})".format(
                    oid, ", ".join(str(k) for k in sorted(known)[:20])))

        entry = known[oid]["entry"]
        cur_stock = _to_int(entry.get("stockQuantity")) if entry.get("stockQuantity") is not None else 0
        cur_price = _to_int(entry.get("price")) if entry.get("price") is not None else 0
        cur_usable = True if entry.get("usable") is None else bool(entry.get("usable"))

        after: Dict[str, Any] = {"id": oid}
        if "stockQuantity" in item:
            sent_stock.add(oid)
            stock = _strict_int(item.get("stockQuantity"), "stockQuantity")
            if not 0 <= stock <= MAX_OPTION_STOCK:
                raise HTTPException(status_code=400,
                                    detail="재고 수량(stockQuantity)은 0~99,999,999 사이여야 합니다")
            after["stockQuantity"] = stock
        else:
            after["stockQuantity"] = cur_stock
        if "price" in item:
            price = _strict_int(item.get("price"), "price")
        else:
            price = cur_price
        if not -MAX_OPTION_PRICE <= price <= MAX_OPTION_PRICE:
            raise HTTPException(status_code=400,
                                detail="옵션가(price)는 -999,999,990 ~ 999,999,990 사이여야 합니다")
        after["price"] = price
        if "usable" in item:
            if not isinstance(item.get("usable"), bool):
                raise HTTPException(status_code=400, detail="usable 은 true / false 여야 합니다")
            usable = bool(item.get("usable"))
        else:
            usable = cur_usable
        after["usable"] = usable

        diff = {}
        for key, before in (("stockQuantity", cur_stock), ("price", cur_price), ("usable", cur_usable)):
            if not _same(before, after[key]):
                diff[key] = {"before": before, "after": after[key]}
        changes_options.append({
            "id": oid,
            "type": known[oid]["type"],
            "name": _option_name(entry),
            "changes": diff,
        })
        selected[known[oid]["type"]].append(after)

    # ── 옵션 재고 수량 관리 여부 ──
    use_flag = body.useStockManagement
    info = body.optionInfo if isinstance(body.optionInfo, dict) else {}
    if "useStockManagement" in info and isinstance(info.get("useStockManagement"), bool):
        use_flag = info.get("useStockManagement")
    if use_flag is False:
        raise HTTPException(
            status_code=400,
            detail="useStockManagement=false 는 옵션 재고를 9,999로 모두 바꿔 버려서 중계 서버가 막았습니다. "
                   "재고 관리를 끄려면 스마트스토어센터에서 직접 해 주세요")
    use_out: Optional[bool] = True if use_flag is True else None
    if use_now is False:
        # 재고 관리가 꺼진 상품은 '모든 옵션의 재고'를 함께 보내야 네이버가 받아 줍니다.
        # (기존 재고 값이 없는 상태라 생략하면 0 으로 채워져 대량 품절이 될 수 있습니다.)
        missing = [oid for oid in sorted(known) if oid not in sent_stock]
        if missing:
            raise HTTPException(
                status_code=400,
                detail="이 상품은 옵션 재고 수량 관리가 꺼진 상태(useStockManagement=false)라 "
                       "모든 옵션의 재고수량(stockQuantity)을 함께 보내야 합니다 — 빠진 옵션 id: {}".format(
                           ", ".join(str(m) for m in missing[:20])))
        use_out = True
        warnings.append("옵션 재고 수량 관리가 꺼진 상품이라 이번 요청으로 켜집니다(useStockManagement=true).")
    elif use_now is True:
        use_out = True

    info_out: Dict[str, Any] = {}
    for kind, key in OPTION_KIND_KEY:
        group = selected[kind]
        if group:
            info_out[key] = group
    if use_out is not None:
        info_out["useStockManagement"] = use_out

    payload: Dict[str, Any] = {
        "productSalePrice": {"salePrice": sale_after},
        "optionInfo": info_out,
    }
    discount_changed = False
    if "immediateDiscountPolicy" in body.model_fields_set:
        discount = body.immediateDiscountPolicy
        if discount is not None and not isinstance(discount, dict):
            raise HTTPException(status_code=400, detail="immediateDiscountPolicy 는 객체({...}) 또는 null 이어야 합니다")
        payload["immediateDiscountPolicy"] = discount
        discount_changed = True
        if discount is None:
            warnings.append("immediateDiscountPolicy=null 이라 기존 즉시할인이 삭제됩니다.")

    # 옵션가까지 반영한 실판매가가 0원 밑으로 가면 네이버가 거절합니다.
    for group in (selected["COMBINATION"], selected["STANDARD"]):
        for after in group:
            if sale_after + int(after["price"]) < 0:
                raise HTTPException(
                    status_code=400,
                    detail="옵션 id {} 의 옵션가({}원) 때문에 실판매가가 0원 미만이 됩니다".format(
                        after["id"], after["price"]))

    changes: Dict[str, Any] = {
        "productSalePrice": {"before": cur_sale_price, "after": sale_after},
        "options": changes_options,
    }
    if use_now is not True and use_out is True:
        changes["useStockManagement"] = {"before": use_now, "after": True}

    merge_stock: Dict[int, int] = {}
    for kind, entries in (("COMBINATION", combos), ("STANDARD", standards)):
        for entry in entries:
            merge_stock[_to_int(entry.get("id"))] = _to_int(entry.get("stockQuantity"))
    view_after = options_view(snapshot)
    after_by_id: Dict[int, dict] = {}
    for kind in ("COMBINATION", "STANDARD"):
        for after in selected[kind]:
            merge_stock[after["id"]] = int(after["stockQuantity"])
            after_by_id[after["id"]] = after
    for row in view_after:
        after = after_by_id.get(row.get("id"))
        if after:
            row["stockQuantity"] = after["stockQuantity"]
            row["price"] = after["price"]
            row["usable"] = after["usable"]

    changed = sale_after != cur_sale_price or discount_changed
    changed = changed or (use_out is True and use_now is not True)
    changed = changed or any(item["changes"] for item in changes_options)

    return {
        "payload": payload,
        "changes": changes,
        "warnings": warnings,
        "changed": changed,
        "salePrice": sale_after,
        "salePriceBefore": cur_sale_price,
        "optionStockSumBefore": sum(_to_int(e.get("stockQuantity")) for e in combos + standards),
        "optionStockSumAfter": sum(merge_stock.values()),
        "optionsAfter": view_after,
    }


async def _load_product_snapshot(no: int, fresh: bool = False) -> Tuple[dict, bool]:
    """원상품 조회 (짧은 캐시). fresh=True 면 캐시를 건너뜁니다."""
    if not fresh:
        hit = _cache_get_product(no)
        if hit is not None:
            return hit, True
    snapshot = await naver.origin_product(no)
    _cache_put_product(no, snapshot)
    return snapshot, False


# ─────────────────────────── 집계 ───────────────────────────
def _is_canceled(order: dict) -> bool:
    return order.get("status") in ST_CANCELED or order.get("claimStatus") in ST_CANCELED


def _is_unshipped(order: dict) -> bool:
    return (not _is_canceled(order)) and (order.get("status") in ST_UNSHIPPED)


def _is_shipping(order: dict) -> bool:
    return (not _is_canceled(order)) and (order.get("status") in ST_SHIPPING)


def load_costs() -> Dict[str, int]:
    raw = _read_json(COSTS_FILE, {})
    costs: Dict[str, int] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, (int, float)):
                costs[str(key)] = int(value)
            elif isinstance(value, str) and value.strip().isdigit():
                costs[str(key)] = int(value.strip())
    return costs


def match_cost(name: str, costs: Dict[str, int]) -> Optional[int]:
    if not costs:
        return None
    lowered = name.replace(" ", "").lower()
    best: Optional[Tuple[int, int]] = None
    for key, value in costs.items():
        token = key.replace(" ", "").lower()
        if token and token in lowered:
            score = len(token)
            if best is None or score > best[0]:
                best = (score, value)
    return best[1] if best else None


class MonthCache:
    """월별 주문 캐시 (메모리 + 디스크). API 호출 제한을 지키기 위한 장치."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory
        self.mem: Dict[str, dict] = {}

    def _path(self, month: str) -> Path:
        return self.dir / "orders-{}.json".format(month)

    def get(self, month: str, ttl: int) -> Optional[dict]:
        entry = self.mem.get(month)
        if entry is None:
            entry = _read_json(self._path(month), None)
            if entry:
                self.mem[month] = entry
        if not entry:
            return None
        age = time.time() - float(entry.get("fetchedAtTs") or 0)
        if age > ttl:
            return None
        return entry

    def peek(self, month: str) -> Optional[dict]:
        entry = self.mem.get(month)
        if entry is None:
            entry = _read_json(self._path(month), None)
            if entry:
                self.mem[month] = entry
        return entry

    def put(self, month: str, orders: Dict[str, dict], fetched_at: datetime) -> dict:
        entry = {
            "month": month,
            "fetchedAt": fetched_at.isoformat(timespec="seconds"),
            "fetchedAtTs": time.time(),
            "orders": orders,
        }
        self.mem[month] = entry
        try:
            _write_json(self._path(month), entry)
        except Exception as exc:  # 디스크 쓰기 실패는 치명적이지 않음
            log.warning("월 캐시 저장 실패: %s", exc)
        return entry


CACHE = MonthCache(CACHE_DIR)


async def fetch_month(client: NaverClient, month: str, force: bool = False, full: bool = False) -> dict:
    """월 전체 주문을 모읍니다. 캐시가 있으면 최근 며칠만 다시 받아 갱신합니다."""
    start, end = month_bounds(month)
    now = _now()
    today = now.date()
    ttl = CACHE_TTL_CURRENT if (start <= today < end) else CACHE_TTL_PAST

    cached = None if force else CACHE.get(month, ttl)
    if cached:
        return {"orders": cached["orders"], "fetchedAt": cached["fetchedAt"], "cached": True,
                "fullFetch": False, "apiCalls": 0}

    previous = None if full else CACHE.peek(month)
    warnings: List[str] = []
    orders: Dict[str, dict] = {}
    api_calls = 0

    if previous and isinstance(previous.get("orders"), dict):
        orders = dict(previous["orders"])
        # 최근 REFRESH_DAYS 일만 다시 받아 덮어씁니다.
        # 캐시가 오래돼 비어 있는 구간이 생기면 그 구간부터 다시 받습니다.
        refresh_from = today - timedelta(days=max(1, REFRESH_DAYS))
        try:
            last_day = datetime.fromtimestamp(float(previous.get("fetchedAtTs") or 0), KST).date() - timedelta(days=1)
            refresh_from = min(refresh_from, last_day)
        except Exception:
            pass
        resume_from = max(start, refresh_from)
    else:
        resume_from = start

    cursor = datetime.combine(resume_from, datetime.min.time(), tzinfo=KST)
    hard_end = datetime.combine(min(end, today + timedelta(days=1)), datetime.min.time(), tzinfo=KST)
    if hard_end > now:
        hard_end = now
    if cursor >= hard_end:
        cursor = datetime.combine(start, datetime.min.time(), tzinfo=KST)
        hard_end = min(hard_end, now)
        if cursor >= hard_end:
            hard_end = cursor + timedelta(minutes=1)

    while cursor < hard_end:
        chunk_end = min(cursor + timedelta(hours=24), hard_end)
        # 이 구간에 해당하는 기존 캐시는 먼저 지워 중복 집계를 막습니다.
        if previous:
            for pid, order in list(orders.items()):
                pay = _parse_dt(order.get("paymentDate"))
                if pay and cursor <= pay < chunk_end:
                    orders.pop(pid, None)
        try:
            chunk = await client.orders_between(cursor, chunk_end)
        except NaverError as exc:
            log.warning("주문 조회 실패 %s ~ %s: %s", cursor, chunk_end, exc.message)
            warnings.append("{}~{} 구간 조회 실패: {}".format(
                cursor.strftime("%m-%d %H:%M"), chunk_end.strftime("%m-%d %H:%M"), exc.message))
            raise
        api_calls += 1
        for order in chunk:
            key = order.get("productOrderId") or "{}-{}".format(
                order.get("orderId"), order.get("productId"))
            orders[key] = order
        cursor = chunk_end

    fetched_at = _now()
    CACHE.put(month, orders, fetched_at)
    return {"orders": orders, "fetchedAt": fetched_at.isoformat(timespec="seconds"),
            "cached": False, "fullFetch": previous is None, "apiCalls": api_calls,
            "warnings": warnings}


def summarize_month(month: str, orders: Iterable[dict], manual: dict) -> dict:
    start, end = month_bounds(month)
    count = 0
    revenue = 0
    product_amount = 0
    canceled_count = 0
    canceled_amount = 0
    quantities = 0
    status_counts: Dict[str, int] = {}
    costs = load_costs()
    cogs: Optional[int] = 0 if costs else None
    unmatched: Dict[str, int] = {}
    by_product: Dict[str, dict] = {}

    for order in orders:
        status = order.get("status") or ""
        status_counts[status] = status_counts.get(status, 0) + 1
        if _is_canceled(order):
            canceled_count += 1
            canceled_amount += int(order.get("amount") or 0)
            continue
        count += 1
        amount = int(order.get("amount") or 0)
        revenue += amount
        product_amount += int(order.get("productAmount") or amount)
        qty = int(order.get("quantity") or 1)
        quantities += qty

        name = str(order.get("productName") or "")
        bucket = by_product.setdefault(name, {"name": name, "count": 0, "quantity": 0, "revenue": 0})
        bucket["count"] += 1
        bucket["quantity"] += qty
        bucket["revenue"] += amount

        if cogs is not None:
            unit = match_cost(name, costs)
            if unit is None:
                unmatched[name] = unmatched.get(name, 0) + qty
            else:
                cogs += unit * qty

    fee = int(round(revenue * FEE_RATE))
    box_fee = count * BOX_FEE
    ad_cost = _to_int(manual.get("adCost"))
    other_cost = _to_int(manual.get("otherCost"))
    net = revenue - fee - box_fee - ad_cost - other_cost - (cogs or 0)

    return {
        "month": month,
        "orderCount": count,
        "revenue": revenue,
        "productAmount": product_amount,
        "quantity": quantities,
        "canceledCount": canceled_count,
        "canceledAmount": canceled_amount,
        "averageOrderValue": int(round(revenue / count)) if count else 0,
        "feeRate": FEE_RATE,
        "fee": fee,
        "boxCount": count,
        "boxFee": box_fee,
        "adCost": ad_cost,
        "otherCost": other_cost,
        "costOfGoods": cogs,
        "unmatchedProducts": [{"name": k, "quantity": v} for k, v in
                              sorted(unmatched.items(), key=lambda kv: -kv[1])][:12],
        "netProfit": net,
        "settleEstimate": revenue - fee,
        "statusCounts": status_counts,
        "byProduct": sorted(by_product.values(), key=lambda x: -x["revenue"])[:10],
    }


def summarize_today(orders: Iterable[dict], today: date) -> dict:
    new_orders = 0
    new_revenue = 0
    unshipped = 0
    shipping = 0
    delivered = 0
    canceled = 0
    returned = 0
    pending_amount = 0
    for order in orders:
        pay = _parse_dt(order.get("paymentDate"))
        if not pay or pay.date() != today:
            continue
        if _is_canceled(order):
            canceled += 1
            continue
        new_orders += 1
        new_revenue += int(order.get("amount") or 0)
        if _is_unshipped(order):
            unshipped += 1
            pending_amount += int(order.get("amount") or 0)
        elif _is_shipping(order):
            shipping += 1
        elif order.get("status") in ST_DELIVERED:
            delivered += 1
    return {
        "newOrders": new_orders,
        "newRevenue": new_revenue,
        "unshipped": unshipped,
        "shipping": shipping,
        "delivered": delivered,
        "canceled": canceled,
        "returned": returned,
        "pendingAmount": pending_amount,
    }


def recent_orders(orders: Iterable[dict], limit: int = 8) -> List[dict]:
    def key(order: dict) -> float:
        dt = _parse_dt(order.get("paymentDate"))
        return dt.timestamp() if dt else 0.0

    items = sorted(orders, key=key, reverse=True)[:limit]
    out = []
    for order in items:
        out.append({
            "productOrderId": order.get("productOrderId"),
            "orderId": order.get("orderId"),
            "productName": order.get("productName"),
            "quantity": order.get("quantity"),
            "amount": order.get("amount"),
            "status": order.get("status"),
            "statusLabel": order.get("statusLabel"),
            "paymentDate": order.get("paymentDate"),
        })
    return out


# ─────────────────────────── 수기 데이터 ───────────────────────────
def read_manual() -> dict:
    raw = _read_json(MANUAL_FILE, {})
    return raw if isinstance(raw, dict) else {}


def manual_for(month: str) -> dict:
    entry = read_manual().get(month) or {}
    return {
        "month": month,
        "adCost": _to_int(entry.get("adCost")),
        "otherCost": _to_int(entry.get("otherCost")),
        "memo": str(entry.get("memo") or ""),
        "updatedAt": entry.get("updatedAt"),
    }


# ─────────────────────────── 앱 ───────────────────────────
app = FastAPI(title=SERVICE, version=VERSION, docs_url=None, redoc_url=None)

origins = ["*"] if ALLOWED_ORIGINS in ("*", "") else [o.strip() for o in ALLOWED_ORIGINS.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PATCH", "PUT", "OPTIONS"],
    allow_headers=["X-Dashboard-Pin", "Content-Type"],
    max_age=600,
)

naver = NaverClient(NAVER_CLIENT_ID, NAVER_CLIENT_SECRET, NAVER_API_BASE)


@app.on_event("shutdown")
async def _shutdown() -> None:
    await naver.close()


@app.exception_handler(NaverError)
async def _naver_error_handler(_: Request, exc: NaverError) -> JSONResponse:
    return JSONResponse(status_code=exc.status,
                        content={"ok": False, "error": {"code": exc.code, "message": exc.message}})


class PinBody(BaseModel):
    pin: str = Field(default="", max_length=32)


class ManualBody(BaseModel):
    month: str = Field(max_length=7)
    adCost: int = Field(default=0, ge=0, le=10 ** 9)
    otherCost: int = Field(default=0, ge=0, le=10 ** 9)
    memo: str = Field(default="", max_length=200)


class ProductPatchBody(BaseModel):
    """상품 부분 수정 요청. 보낸 항목만 바꾸고 나머지는 조회 값 그대로 유지합니다."""

    name: Optional[str] = Field(default=None, max_length=100)
    salePrice: Optional[int] = None
    stockQuantity: Optional[int] = None
    leafCategoryId: Optional[Any] = None
    statusType: Optional[str] = Field(default=None, max_length=20)
    displayStatusType: Optional[str] = Field(default=None, max_length=20)
    immediateDiscount: Optional[Any] = None
    immediateDiscountPolicy: Optional[Any] = None
    clearImmediateDiscount: bool = False
    # v2.2.0 — 상세페이지·이미지 (보낸 경우에만 반영)
    detailContent: Optional[str] = None
    images: Optional[Any] = None
    dryRun: bool = False

    model_config = {"extra": "forbid"}


class OptionStockBody(BaseModel):
    """옵션별 재고·옵션가·사용여부 수정 요청 (v2.3.0).

    두 가지 모양을 모두 받습니다.
      {"optionInfo": {"optionCombinations": [{"id": 1, "stockQuantity": 5}]}}
      {"optionCombinations": [{"id": 1, "stockQuantity": 5}]}
    생략한 price · usable 은 상품 조회 결과의 기존 값과 병합합니다.
    """

    optionInfo: Optional[Any] = None
    optionCombinations: Optional[Any] = None
    optionStandards: Optional[Any] = None
    useStockManagement: Optional[bool] = None
    productSalePrice: Optional[Any] = None
    immediateDiscountPolicy: Optional[Any] = None
    dryRun: bool = False

    model_config = {"extra": "forbid"}


@app.get("/")
async def root() -> dict:
    return {"ok": True, "service": SERVICE, "version": VERSION,
            "message": "PIN 이 있어야 데이터가 나갑니다. /api/health 로 상태를 확인하세요."}


@app.get("/api/health")
async def health() -> dict:
    return {
        "ok": True,
        "service": SERVICE,
        "version": VERSION,
        "time": _now().isoformat(timespec="seconds"),
        "naver": {
            "configured": naver.configured,
            "apiBase": NAVER_API_BASE,
            "tokenCached": bool(naver._token and time.time() < naver._token_exp),
        },
        "data": {"manualFile": str(MANUAL_FILE), "writable": _writable(DATA_DIR)},
    }


def _writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except Exception:
        return False


@app.post("/api/verify-pin")
async def verify_pin(body: PinBody, request: Request,
                     x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    require_pin(body.pin or x_dashboard_pin, request)
    return {"ok": True, "version": VERSION}


@app.get("/api/summary")
async def summary(request: Request,
                  month: Optional[str] = Query(default=None),
                  force: int = Query(default=0),
                  full: int = Query(default=0),
                  x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    require_pin(x_dashboard_pin, request)
    target = month or _now().strftime("%Y-%m")
    month_bounds(target)  # 형식 검증

    manual = manual_for(target)
    result: Dict[str, Any] = {
        "ok": True,
        "version": VERSION,
        "month": target,
        "generatedAt": _now().isoformat(timespec="seconds"),
        "naver": {
            "connected": False,
            "error": None,
            "month": None,
            "today": None,
            "recentOrders": [],
            "stock": None,
        },
        "manual": manual,
        "params": {"feeRate": FEE_RATE, "boxFee": BOX_FEE},
    }

    today = _now().date()
    month_start, month_end = month_bounds(target)
    is_current = month_start <= today < month_end

    try:
        fetched = await fetch_month(naver, target, force=bool(force), full=bool(full))
        orders = list(fetched["orders"].values())
        month_summary = summarize_month(target, orders, manual)
        result["naver"]["connected"] = True
        result["naver"]["month"] = month_summary
        if is_current:
            result["naver"]["today"] = summarize_today(orders, today)
        result["naver"]["recentOrders"] = recent_orders(orders)
        result["naver"]["cache"] = {
            "fetchedAt": fetched.get("fetchedAt"),
            "cached": fetched.get("cached"),
            "fullFetch": fetched.get("fullFetch"),
            "apiCalls": fetched.get("apiCalls"),
            "warnings": fetched.get("warnings") or [],
        }
    except NaverError as exc:
        result["naver"]["error"] = {"code": exc.code, "message": exc.message}
        stale = CACHE.peek(target)
        if stale and isinstance(stale.get("orders"), dict):
            orders = list(stale["orders"].values())
            result["naver"]["month"] = summarize_month(target, orders, manual)
            if is_current:
                result["naver"]["today"] = summarize_today(orders, today)
            result["naver"]["recentOrders"] = recent_orders(orders)
            result["naver"]["cache"] = {"fetchedAt": stale.get("fetchedAt"), "cached": True,
                                        "stale": True, "apiCalls": 0, "warnings": []}

    try:
        stock_items = await naver.products()
        out_of_stock = [p for p in stock_items if p.get("status") == "OUTOFSTOCK" or p.get("stock") == 0]
        low = [p for p in stock_items if isinstance(p.get("stock"), int) and 0 < p["stock"] <= 3]
        result["naver"]["stock"] = {
            "items": stock_items,
            "outOfStock": out_of_stock,
            "lowStock": low,
            "total": len(stock_items),
            "checkedAt": _now().isoformat(timespec="seconds"),
        }
    except NaverError as exc:
        result["naver"]["stockError"] = {"code": exc.code, "message": exc.message}

    return result


@app.get("/api/manual")
async def get_manual(request: Request,
                     month: Optional[str] = Query(default=None),
                     x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    require_pin(x_dashboard_pin, request)
    target = month or _now().strftime("%Y-%m")
    month_bounds(target)
    return {"ok": True, "month": target, "manual": manual_for(target), "all": read_manual()}


@app.post("/api/manual")
async def post_manual(body: ManualBody, request: Request,
                      x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    require_pin(x_dashboard_pin, request)
    month_bounds(body.month)
    data = read_manual()
    data[body.month] = {
        "adCost": int(body.adCost),
        "otherCost": int(body.otherCost),
        "memo": body.memo.strip(),
        "updatedAt": _now().isoformat(timespec="seconds"),
    }
    try:
        _write_json(MANUAL_FILE, data)
    except Exception as exc:
        raise HTTPException(status_code=500, detail="수기 데이터를 저장하지 못했습니다: {}".format(exc))
    return {"ok": True, "month": body.month, "manual": manual_for(body.month)}


# ─────────────────────────── 상품 조회·수정 엔드포인트 ───────────────────────────
@app.get("/api/products/{origin_product_no}")
async def get_product(origin_product_no: str, request: Request,
                      raw: int = Query(default=0),
                      fresh: int = Query(default=0),
                      x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    """원상품 상세 조회 — 현재 가격·즉시할인·재고·카테고리·판매/전시상태를 봅니다."""
    require_pin(x_dashboard_pin, request)
    no = parse_origin_product_no(origin_product_no)
    snapshot, cached = await _load_product_snapshot(no, fresh=bool(fresh))
    payload: Dict[str, Any] = {
        "ok": True,
        "version": VERSION,
        "originProductNo": no,
        "product": summarize_product(snapshot, no),
        "cached": cached,
        "fetchedAt": _now().isoformat(timespec="seconds"),
    }
    if raw:
        payload["raw"] = snapshot
    return payload


@app.patch("/api/products/{origin_product_no}")
@app.put("/api/products/{origin_product_no}")
async def patch_product(origin_product_no: str, body: ProductPatchBody, request: Request,
                        x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    """원상품 부분 수정 — 조회 결과에 요청 값만 병합해 PUT 으로 저장합니다.

    지원: name(상품명), salePrice(판매가), stockQuantity(재고), leafCategoryId(카테고리),
          statusType(판매상태 SALE·SUSPENSION·OUTOFSTOCK),
          displayStatusType(전시상태 ON·SUSPENSION·WAIT),
          immediateDiscount(즉시할인 {value, unitType} 또는 원 단위 숫자, null 이면 해제),
          detailContent(상세페이지 HTML — 보낸 경우에만 바뀝니다),
          images({representativeImage, optionalImages} — 보낸 항목만 바뀍니다)
    """
    require_pin(x_dashboard_pin, request)
    no = parse_origin_product_no(origin_product_no)
    touched = set(body.model_fields_set) & set(PRODUCT_PATCH_FIELDS)
    if not touched:
        raise HTTPException(
            status_code=400,
            detail="수정할 항목이 없습니다 (name·salePrice·stockQuantity·leafCategoryId·"
                   "statusType·displayStatusType·immediateDiscount·detailContent·images 중 하나 이상)")

    # 병합 기준은 항상 최신 값이어야 합니다(캐시 사용 안 함).
    try:
        snapshot, _ = await _load_product_snapshot(no, fresh=True)
        body_out, changes, warnings = build_origin_product_update(snapshot, body)
        effective = {k: v for k, v in changes.items() if not _same(v.get("before"), v.get("after"))}

        if body.dryRun:
            return {
                "ok": True,
                "dryRun": True,
                "version": VERSION,
                "originProductNo": no,
                "changes": effective,
                "requestPreview": _preview_request(body_out),
                "warnings": warnings,
            }

        if not effective:
            return {
                "ok": True,
                "changed": False,
                "version": VERSION,
                "originProductNo": no,
                "product": summarize_product(snapshot, no),
                "message": "이미 요청한 값과 같습니다 (네이버 API 호출 없음)",
            }

        result = await naver.update_origin_product(no, body_out)
    except NaverError:
        invalidate_product_cache(no)      # 실패해도 다음 조회는 최신 값으로
        raise

    invalidate_product_cache(no)
    if isinstance(result, dict) and isinstance(result.get("originProduct"), dict):
        _cache_put_product(no, result)    # 수정 응답으로 캐시를 새 값으로 채웁니다
        product = summarize_product(result, no)
    elif isinstance(result, dict) and result.get("originProductNo"):
        # 응답 본문이 요약만 오는 경우: 보낸 본문 기준으로 보여 줍니다.
        product = summarize_product(body_out, no)
    else:
        product = summarize_product(body_out, no)

    log.info("상품 수정 완료 originProductNo=%s fields=%s", no, sorted(effective))
    return {
        "ok": True,
        "changed": True,
        "version": VERSION,
        "originProductNo": no,
        "changes": effective,
        "product": product,
        "warnings": warnings,
        "cacheCleared": True,
    }


# ─────────────────── 옵션별 재고 수정 (v2.3.0) ───────────────────
@app.put("/api/products/{origin_product_no}/option-stock")
@app.patch("/api/products/{origin_product_no}/option-stock")
async def put_product_option_stock(origin_product_no: str, body: OptionStockBody, request: Request,
                                   x_dashboard_pin: Optional[str] = Header(default=None)) -> dict:
    """옵션별 재고(·옵션가·사용여부) 수정 — 네이버 '상품 옵션 재고 변경' API 중계.

    - `optionInfo.optionCombinations` 래프와 간편한 `optionCombinations` 목록 모두 허용
    - `[{"id": 123, "stockQuantity": 5}]` 처럼 일부만 보내면 기존 price·usable 은 병합
    - `dryRun: true` 면 네이버 호출 없이 최종 payload·변경 전후만 돌려줍니다
    - 옵션이 없는 상품은 400 (PATCH /api/products/{no} 의 stockQuantity 를 쓰세요)
    """
    require_pin(x_dashboard_pin, request)
    no = parse_origin_product_no(origin_product_no)
    try:
        snapshot, _ = await _load_product_snapshot(no, fresh=True)
        plan = build_option_stock_update(snapshot, body, no)
        if body.dryRun:
            return {
                "ok": True,
                "dryRun": True,
                "version": VERSION,
                "originProductNo": no,
                "changes": plan["changes"],
                "payload": plan["payload"],
                "options": plan["optionsAfter"],
                "optionStockSumBefore": plan["optionStockSumBefore"],
                "optionStockSumAfter": plan["optionStockSumAfter"],
                "warnings": plan["warnings"],
            }
        if not plan["changed"]:
            return {
                "ok": True,
                "changed": False,
                "version": VERSION,
                "originProductNo": no,
                "product": summarize_product(snapshot, no),
                "options": options_view(snapshot),
                "message": "이미 요청한 값과 같습니다 (네이버 API 호출 없음)",
                "warnings": plan["warnings"],
            }
        await naver.update_option_stock(no, plan["payload"])
    except NaverError:
        invalidate_product_cache(no)      # 실패해도 다음 조회는 최신 값으로
        raise

    invalidate_product_cache(no)
    warnings = list(plan["warnings"])
    try:
        fresh, _ = await _load_product_snapshot(no, fresh=True)
    except NaverError:
        fresh = None
        warnings.append("수정은 반영됐지만 재조회에 실패해 아래 값이 이전 상태일 수 있습니다 — "
                        "잠시 뒤 GET /api/products/{} 로 확인해 주세요.".format(no))
    if fresh:
        product = summarize_product(fresh, no)
        options = options_view(fresh)
    else:
        product = summarize_product(snapshot, no)
        options = plan["optionsAfter"]

    touched = [item["id"] for item in plan["changes"]["options"] if item["changes"]]
    log.info("옵션 재고 수정 완료 originProductNo=%s optionIds=%s", no, touched)
    return {
        "ok": True,
        "changed": True,
        "version": VERSION,
        "originProductNo": no,
        "changes": plan["changes"],
        "product": product,
        "options": options,
        "optionStockSumBefore": plan["optionStockSumBefore"],
        "optionStockSumAfter": product.get("optionStockSum", plan["optionStockSumAfter"]),
        "warnings": warnings,
        "cacheCleared": True,
    }


# ─────────────────────────── 상품 이미지 업로드 (v2.2.0) ───────────────────────────
@app.post("/api/images/upload")
async def upload_product_images(request: Request,
                                x_dashboard_pin: Optional[str] = Header(default=None),
                                dry_run: bool = Query(default=False, alias="dryRun")) -> dict:
    """상품 이미지 다건 등록 — 파일을 네이버에 올리고 상품 이미지로 쓸 URL 을 돌려줍니다.

    - multipart/form-data, 파일 필드 이름은 `file` 또는 `imageFiles` (여러 개 가능)
    - 한 번에 최대 10장, 합계 10MB 미만, JPEG·PNG·GIF·BMP (파일 이름이 아니라 실제 바이트로 판별)
    - `?dryRun=1` 이나 폼의 dryRun=true 면 업로드하지 않고 검사 결과만 돌려줍니다
    - 돌려받은 URL 을 PATCH /api/products/{no} 의 images 에 넣으면 상품 이미지가 바뀝니다
    """
    require_pin(x_dashboard_pin, request)
    content_type = request.headers.get("content-type", "")
    margin = 1024 * 1024
    if _to_int(request.headers.get("content-length"), 0) > MAX_UPLOAD_BYTES + margin:
        raise HTTPException(status_code=400, detail="요청이 너무 큽니다 (이미지 합계 10MB 미만)")
    try:
        raw_body = await request.body()
    except Exception:
        raise HTTPException(status_code=400, detail="업로드 본문을 읽지 못했습니다")
    if len(raw_body) > MAX_UPLOAD_BYTES + margin:
        raise HTTPException(status_code=400, detail="요청이 너무 큽니다 (이미지 합계 10MB 미만)")

    parts = parse_multipart_files(raw_body, content_type)
    dry = bool(dry_run)
    selected: List[Tuple[str, bytes]] = []
    for field, filename, data in parts:
        if field == "dryRun":
            if data.decode("utf-8", "ignore").strip().lower() in {"1", "true", "yes", "on"}:
                dry = True
            continue
        if field in ("file", "imageFiles"):
            selected.append((filename, data))

    if not selected:
        raise HTTPException(
            status_code=400,
            detail="업로드할 이미지 파일이 없습니다 (multipart 파일 필드 이름: file 또는 imageFiles)")
    if len(selected) > MAX_UPLOAD_FILES:
        raise HTTPException(
            status_code=400,
            detail="한 번에 최대 {}장까지 올릴 수 있습니다 (요청 {}장)".format(MAX_UPLOAD_FILES, len(selected)))

    payload: List[Tuple[str, bytes, str]] = []
    total = 0
    for index, (filename, data) in enumerate(selected, start=1):
        label = filename or "이미지 {}".format(index)
        if not data:
            raise HTTPException(status_code=400, detail="빈 파일입니다: {}".format(label))
        mime = _sniff_image_mime(data)
        if mime is None:
            raise HTTPException(
                status_code=400,
                detail="{}: JPEG·PNG·GIF·BMP 이미지만 올릴 수 있습니다".format(label))
        total += len(data)
        payload.append((filename or "image{}".format(index), data, mime))
    if total > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=400,
            detail="이미지 합계가 {:.1f}MB 입니다. 한 번에 10MB 미만까지 올릴 수 있습니다".format(
                total / 1024 / 1024))

    if dry:
        return {
            "ok": True,
            "dryRun": True,
            "version": VERSION,
            "count": len(payload),
            "files": [{"name": name, "mimeType": mime, "bytes": len(data)}
                      for name, data, mime in payload],
            "message": "검사만 했습니다 (네이버에 올리지 않음)",
        }

    result = await naver.upload_images(payload)
    images = normalize_upload_response(result)
    if not images:
        raise NaverError("네이버 응답에 업로드된 이미지 URL 이 없습니다: {}".format(str(result)[:200]),
                         code="BAD_RESPONSE")
    log.info("이미지 업로드 완료 %s장", len(images))
    return {
        "ok": True,
        "version": VERSION,
        "count": len(images),
        "urls": [image["url"] for image in images],
        "images": images,
        "uploadedAt": _now().isoformat(timespec="seconds"),
    }
