"""테스트 공통 준비 — 실제 네이버 API·시크릿 없이 서버를 띄웁니다."""
from __future__ import annotations

import copy
import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# server.py 는 import 시점에 환경변수를 읽습니다. 반드시 import 전에 설정합니다.
_TMP_DATA = tempfile.mkdtemp(prefix="rcj-test-")
os.environ["RCJ_DATA_DIR"] = _TMP_DATA
os.environ["DASHBOARD_PIN"] = "0514"
os.environ["NAVER_CLIENT_ID"] = "test-client-id"
os.environ["NAVER_CLIENT_SECRET"] = "$2b$04$01234567890123456789012345678901234567890123456789012"
os.environ["REQUEST_SPACING"] = "0"
os.environ["PRODUCT_CACHE_TTL"] = "60"

import server  # noqa: E402  (환경변수 설정 뒤에 import)

PIN = {"X-Dashboard-Pin": "0514"}
ORIGIN_NO = 12345678


def make_snapshot(*, option: bool = False, status: str = "SALE", stock: int = 12) -> dict:
    """원상품 조회 응답과 같은 모양의 가짜 데이터."""
    detail_attribute = {
        "naverShoppingSearchInfo": {"modelName": "화로대", "catalogMatchingYn": False},
        "afterServiceInfo": {"afterServiceTelephoneNumber": "010-0000-0000",
                             "afterServiceGuideContent": "구매처 문의"},
        "originAreaInfo": {"originAreaCode": "00"},
        "sellerCodeInfo": {"sellerManagementCode": "RCJ-001"},
        "productInfoProvidedNotice": {"productInfoProvidedNoticeType": "ETC",
                                      "etc": {"itemName": "화로대"}},
    }
    if option:
        detail_attribute["optionInfo"] = {
            "optionCombinationGroupNames": {"optionGroupName1": "색상"},
            "optionCombinations": [
                {"id": 1, "stockQuantity": 3, "price": 0, "usable": True, "optionName1": "블랙"},
                {"id": 2, "stockQuantity": 4, "price": 0, "usable": True, "optionName1": "실버"},
            ],
        }
    origin = {
        "statusType": status,
        "saleType": "NEW",
        "leafCategoryId": "50000167",
        "name": "감성 캠핑 화로대 세트",
        "detailContent": "<div>상세 내용</div>",
        "images": {
            "representativeImage": {"url": "https://shop-phinf.pstatic.net/rep.jpg"},
            "optionalImages": [{"url": "https://shop-phinf.pstatic.net/opt1.jpg"}],
        },
        "saleStartDate": "2026-11-01T00:00:00.000+09:00",
        "salePrice": 32900,
        "stockQuantity": stock,
        "deliveryInfo": {
            "deliveryType": "DELIVERY",
            "deliveryAttributeType": "NORMAL",
            "deliveryCompany": "CJGLS",
            "deliveryFee": {"deliveryFeeType": "PAID", "baseFee": 3000,
                            "deliveryFeePayType": "PREPAID"},
            "claimDeliveryInfo": {"returnDeliveryFee": 5000, "exchangeDeliveryFee": 10000},
        },
        "detailAttribute": detail_attribute,
        "customerBenefit": {
            "immediateDiscountPolicy": {
                "discountMethod": {
                    "value": 2000,
                    "unitType": "WON",
                    "startDate": "2026-12-01T00:00:00.000+09:00",
                    "endDate": "2026-12-31T23:59:00.000+09:00",
                }
            },
            "promotionDiscountPolicies": [{"name": "조회 전용 항목"}],
        },
    }
    return {
        "originProductNo": ORIGIN_NO,
        "smartstoreChannelProductNo": ORIGIN_NO,
        "originProduct": origin,
        "smartstoreChannelProduct": {
            "naverShoppingRegistration": True,
            "channelProductDisplayStatusType": "ON",
        },
    }


class NaverStub:
    """NaverClient 의 상품 조회·수정·이미지 업로드만 대신하는 목."""

    def __init__(self, snapshot: dict | None = None) -> None:
        self.snapshot = snapshot or make_snapshot()
        self.get_calls = 0
        self.put_calls = 0
        self.put_bodies: list[dict] = []
        self.error: Exception | None = None
        self.upload_calls = 0
        self.upload_batches: list[list[tuple[str, bytes, str]]] = []
        self.upload_error: Exception | None = None
        self.option_put_calls = 0
        self.option_put_bodies: list[dict] = []
        self.option_error: Exception | None = None

    async def get(self, origin_product_no: int) -> dict:
        self.get_calls += 1
        if self.error:
            raise self.error
        return copy.deepcopy(self.snapshot)

    async def put(self, origin_product_no: int, body: dict) -> dict:
        self.put_calls += 1
        self.put_bodies.append(copy.deepcopy(body))
        if self.error:
            raise self.error
        result = copy.deepcopy(body)
        result["originProductNo"] = int(origin_product_no)
        result["smartstoreChannelProductNo"] = self.snapshot.get("smartstoreChannelProductNo")
        self.snapshot = copy.deepcopy(result)
        return result

    async def put_option_stock(self, origin_product_no: int, body: dict) -> dict:
        """네이버 '상품 옵션 재고 변경'과 같이 보낸 옵션만 반영합니다."""
        self.option_put_calls += 1
        self.option_put_bodies.append(copy.deepcopy(body))
        if self.option_error:
            raise self.option_error
        info = ((self.snapshot.get("originProduct") or {}).get("detailAttribute") or {}).get("optionInfo") or {}
        incoming = (body.get("optionInfo") or {}) if isinstance(body, dict) else {}
        for key in ("optionCombinations", "optionStandards"):
            sent_list = incoming.get(key) or []
            for entry in info.get(key) or []:
                if not isinstance(entry, dict):
                    continue
                for sent in sent_list:
                    if str(sent.get("id")) != str(entry.get("id")):
                        continue
                    for field in ("stockQuantity", "price", "usable"):
                        if field in sent:
                            entry[field] = sent[field]
        if isinstance(incoming.get("useStockManagement"), bool):
            info["useStockManagement"] = incoming["useStockManagement"]
        sale = (body.get("productSalePrice") or {}).get("salePrice")
        if isinstance(sale, int):
            self.snapshot["originProduct"]["salePrice"] = sale
        return {}

    @property
    def last_option_body(self) -> dict:
        assert self.option_put_bodies, "옵션 재고 변경(PUT)이 호출되지 않았습니다"
        return self.option_put_bodies[-1]

    async def upload(self, files: list[tuple[str, bytes, str]]) -> dict:
        self.upload_calls += 1
        self.upload_batches.append([(name, data, mime) for name, data, mime in files])
        if self.upload_error:
            raise self.upload_error
        return {"images": [
            {"url": "https://shop-phinf.pstatic.net/20261206/{}/{}".format(ORIGIN_NO, name)}
            for name, _data, _mime in files
        ]}

    @property
    def last_uploads(self) -> list[tuple[str, bytes, str]]:
        assert self.upload_batches, "이미지 업로드가 호출되지 않았습니다"
        return self.upload_batches[-1]

    @property
    def last_body(self) -> dict:
        assert self.put_bodies, "PUT 이 호출되지 않았습니다"
        return self.put_bodies[-1]

    @property
    def last_origin(self) -> dict:
        return self.last_body["originProduct"]


@pytest.fixture
def stub(monkeypatch) -> NaverStub:
    s = NaverStub()
    monkeypatch.setattr(server.naver, "origin_product", s.get)
    monkeypatch.setattr(server.naver, "update_origin_product", s.put)
    monkeypatch.setattr(server.naver, "update_option_stock", s.put_option_stock)
    monkeypatch.setattr(server.naver, "upload_images", s.upload)
    server._PRODUCT_CACHE.clear()
    return s


@pytest.fixture
def client():
    from fastapi.testclient import TestClient
    server._PIN_FAILS.clear()
    server._PRODUCT_CACHE.clear()
    with TestClient(server.app) as c:
        yield c
