"""상품 조회·부분 수정 API 테스트 (가짜 네이버 API)."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

import server
from conftest import ORIGIN_NO, PIN, NaverStub, make_snapshot

URL = "/api/products/{}".format(ORIGIN_NO)


# ─────────────────────────── PIN 인증 ───────────────────────────
def test_get_requires_pin(client, stub):
    res = client.get(URL)
    assert res.status_code == 401
    assert stub.get_calls == 0


def test_get_rejects_wrong_pin(client, stub):
    res = client.get(URL, headers={"X-Dashboard-Pin": "0000"})
    assert res.status_code == 401
    assert "PIN" in res.json()["detail"]
    assert stub.get_calls == 0


def test_patch_requires_pin(client, stub):
    res = client.patch(URL, json={"name": "새 이름"})
    assert res.status_code == 401
    assert stub.put_calls == 0


def test_invalid_product_no(client, stub):
    res = client.get("/api/products/abc", headers=PIN)
    assert res.status_code == 400
    assert stub.get_calls == 0


# ─────────────────────────── 단건 조회 ───────────────────────────
def test_get_product_summary(client, stub):
    res = client.get(URL, headers=PIN)
    assert res.status_code == 200
    payload = res.json()
    assert payload["ok"] is True
    product = payload["product"]
    assert product["originProductNo"] == str(ORIGIN_NO)
    assert product["name"] == "감성 캠핑 화로대 세트"
    assert product["salePrice"] == 32900
    assert product["stockQuantity"] == 12
    assert product["leafCategoryId"] == "50000167"
    assert product["statusType"] == "SALE"
    assert product["statusLabel"] == "판매중"
    assert product["displayStatusType"] == "ON"
    assert product["displayLabel"] == "전시중"
    assert product["immediateDiscount"] == {
        "value": 2000,
        "unitType": "WON",
        "startDate": "2026-12-01T00:00:00.000+09:00",
        "endDate": "2026-12-31T23:59:00.000+09:00",
    }
    assert product["effectivePrice"] == 30900
    assert product["hasOptions"] is False
    assert "raw" not in payload


def test_get_product_raw(client, stub):
    res = client.get(URL + "?raw=1", headers=PIN)
    assert res.status_code == 200
    assert res.json()["raw"]["originProduct"]["name"] == "감성 캠핑 화로대 세트"


def test_get_product_uses_short_cache(client, stub):
    first = client.get(URL, headers=PIN)
    second = client.get(URL, headers=PIN)
    assert stub.get_calls == 1
    assert first.json()["cached"] is False
    assert second.json()["cached"] is True

    client.get(URL + "?fresh=1", headers=PIN)
    assert stub.get_calls == 2


def test_get_product_naver_error_is_502(client, stub):
    stub.error = server.NaverError("네이버 API 오류 (HTTP_500): 장애", code="HTTP_500", status=502)
    res = client.get(URL, headers=PIN)
    assert res.status_code == 502
    body = res.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "HTTP_500"


# ─────────────────────────── 부분 수정: 병합 규칙 ───────────────────────────
def test_patch_name_only_preserves_everything(client, stub):
    res = client.patch(URL, headers=PIN, json={"name": "화로대 (리뉴얼)"})
    assert res.status_code == 200
    body = res.json()
    assert body["changed"] is True
    assert body["changes"]["name"] == {"before": "감성 캠핑 화로대 세트", "after": "화로대 (리뉴얼)"}
    assert stub.put_calls == 1

    origin = stub.last_origin
    assert origin["name"] == "화로대 (리뉴얼)"
    # 유지되어야 하는 값들
    assert origin["salePrice"] == 32900
    assert origin["images"]["representativeImage"]["url"].endswith("rep.jpg")
    assert origin["deliveryInfo"]["deliveryFee"]["baseFee"] == 3000
    assert origin["deliveryInfo"]["claimDeliveryInfo"]["returnDeliveryFee"] == 5000
    assert origin["detailAttribute"]["sellerCodeInfo"]["sellerManagementCode"] == "RCJ-001"
    assert origin["customerBenefit"]["immediateDiscountPolicy"]["discountMethod"]["value"] == 2000
    # 생략만으로 유지되는 필드는 본문에서 뺍니다
    assert "detailContent" not in origin
    assert "productInfoProvidedNotice" not in origin["detailAttribute"]
    assert "leafCategoryId" not in origin
    assert "stockQuantity" not in origin
    # 조회 전용 항목은 보내지 않습니다
    assert "catalogMatchingYn" not in origin["detailAttribute"]["naverShoppingSearchInfo"]
    assert "promotionDiscountPolicies" not in origin["customerBenefit"]
    # 채널 상품 정보도 그대로 유지
    channel = stub.last_body["smartstoreChannelProduct"]
    assert channel["channelProductDisplayStatusType"] == "ON"
    assert channel["naverShoppingRegistration"] is True


def test_patch_price_and_stock(client, stub):
    res = client.patch(URL, headers=PIN, json={"salePrice": 29900, "stockQuantity": 40})
    assert res.status_code == 200
    changes = res.json()["changes"]
    assert changes["salePrice"] == {"before": 32900, "after": 29900}
    assert changes["stockQuantity"] == {"before": 12, "after": 40}
    origin = stub.last_origin
    assert origin["salePrice"] == 29900
    assert origin["stockQuantity"] == 40
    assert res.json()["product"]["salePrice"] == 29900
    assert res.json()["product"]["stockQuantity"] == 40


def test_patch_category(client, stub):
    res = client.patch(URL, headers=PIN, json={"leafCategoryId": "50000168"})
    assert res.status_code == 200
    assert stub.last_origin["leafCategoryId"] == "50000168"
    assert res.json()["changes"]["leafCategoryId"]["after"] == "50000168"


def test_patch_category_must_be_numeric(client, stub):
    res = client.patch(URL, headers=PIN, json={"leafCategoryId": "오분류"})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_display_status(client, stub):
    res = client.patch(URL, headers=PIN, json={"displayStatusType": "SUSPENSION"})
    assert res.status_code == 200
    assert stub.last_body["smartstoreChannelProduct"]["channelProductDisplayStatusType"] == "SUSPENSION"
    assert res.json()["product"]["displayStatusType"] == "SUSPENSION"


def test_patch_display_status_invalid(client, stub):
    res = client.patch(URL, headers=PIN, json={"displayStatusType": "OFF"})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_status_suspension(client, stub):
    res = client.patch(URL, headers=PIN, json={"statusType": "SUSPENSION"})
    assert res.status_code == 200
    assert stub.last_origin["statusType"] == "SUSPENSION"
    assert res.json()["changes"]["statusType"] == {"before": "SALE", "after": "SUSPENSION"}


def test_patch_status_out_of_stock_sets_zero_stock(client, stub):
    res = client.patch(URL, headers=PIN, json={"statusType": "OUTOFSTOCK"})
    assert res.status_code == 200
    origin = stub.last_origin
    assert origin["statusType"] == "SALE"          # 네이버는 SALE/SUSPENSION 만 허용
    assert origin["stockQuantity"] == 0            # 재고 0 → 품절로 저장
    body = res.json()
    assert body["changes"]["stockQuantity"] == {"before": 12, "after": 0}
    assert any("품절" in w for w in body["warnings"])


def test_patch_sale_with_zero_stock_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={"statusType": "SALE", "stockQuantity": 0})
    assert res.status_code == 400
    assert "재고" in res.json()["detail"]
    assert stub.put_calls == 0


@pytest.mark.parametrize("status", ["CLOSE", "WAIT", "DELETE", ""])
def test_patch_unsupported_status_rejected(client, stub, status):
    res = client.patch(URL, headers=PIN, json={"statusType": status})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_out_of_stock_product_other_field(client, stub):
    """품절 상품의 상품명만 바꿔도 실패하지 않아야 합니다."""
    stub.snapshot = make_snapshot(status="OUTOFSTOCK", stock=0)
    res = client.patch(URL, headers=PIN, json={"name": "화로대 v2"})
    assert res.status_code == 200
    assert stub.last_origin["statusType"] == "SALE"
    assert stub.last_origin["stockQuantity"] == 0
    assert any("품절" in w for w in res.json()["warnings"])


def test_patch_closed_product_needs_explicit_status(client, stub):
    stub.snapshot = make_snapshot(status="CLOSE", stock=5)
    res = client.patch(URL, headers=PIN, json={"name": "화로대 v2"})
    assert res.status_code == 400
    assert "판매종료" in res.json()["detail"]
    assert stub.put_calls == 0


def test_patch_empty_body_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_unknown_field_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={"price": 1000})
    assert res.status_code == 422      # 오타 방지: 모르는 필드는 거절
    assert stub.put_calls == 0


def test_patch_same_value_skips_naver_call(client, stub):
    res = client.patch(URL, headers=PIN, json={"salePrice": 32900})
    assert res.status_code == 200
    body = res.json()
    assert body["changed"] is False
    assert stub.put_calls == 0


def test_put_alias_works(client, stub):
    res = client.put(URL, headers=PIN, json={"name": "화로대 PUT"})
    assert res.status_code == 200
    assert stub.last_origin["name"] == "화로대 PUT"


# ─────────────────────────── 즉시할인 ───────────────────────────
def test_patch_discount_keeps_existing_period(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscount": {"value": 3000, "unitType": "WON"}})
    assert res.status_code == 200
    policy = stub.last_origin["customerBenefit"]["immediateDiscountPolicy"]
    method = policy["discountMethod"]
    assert method["value"] == 3000
    assert method["unitType"] == "WON"
    assert method["startDate"] == "2026-12-01T00:00:00.000+09:00"
    assert method["endDate"] == "2026-12-31T23:59:00.000+09:00"
    assert res.json()["product"]["effectivePrice"] == 29900


def test_patch_discount_accepts_plain_won_number(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscount": 1500})
    assert res.status_code == 200
    method = stub.last_origin["customerBenefit"]["immediateDiscountPolicy"]["discountMethod"]
    assert method == {"value": 1500, "unitType": "WON",
                      "startDate": "2026-12-01T00:00:00.000+09:00",
                      "endDate": "2026-12-31T23:59:00.000+09:00"}


def test_patch_discount_percent(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscountPolicy": {"value": 15, "unitType": "PERCENT"}})
    assert res.status_code == 200
    method = stub.last_origin["customerBenefit"]["immediateDiscountPolicy"]["discountMethod"]
    assert method["unitType"] == "PERCENT"
    assert method["value"] == 15
    assert res.json()["product"]["effectivePrice"] == 27965


def test_patch_discount_normalizes_minutes(client, stub):
    res = client.patch(URL, headers=PIN, json={
        "immediateDiscount": {"value": 1000, "unitType": "WON",
                              "startDate": "2026-12-10T13:37:00+09:00",
                              "endDate": "2026-12-20T18:42:00+09:00"}})
    assert res.status_code == 200
    method = stub.last_origin["customerBenefit"]["immediateDiscountPolicy"]["discountMethod"]
    assert method["startDate"] == "2026-12-10T13:30:00.000+09:00"
    assert method["endDate"] == "2026-12-20T18:49:00.000+09:00"   # 종료는 다음 허용 분(09/19/…/59)으로


def test_patch_discount_null_clears(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscount": None})
    assert res.status_code == 200
    assert "customerBenefit" not in stub.last_origin
    assert res.json()["changes"]["immediateDiscount"]["after"] is None


def test_patch_clear_discount_flag(client, stub):
    res = client.patch(URL, headers=PIN, json={"clearImmediateDiscount": True})
    assert res.status_code == 200
    assert "customerBenefit" not in stub.last_origin


def test_patch_discount_at_or_above_price_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscount": {"value": 32900, "unitType": "WON"}})
    assert res.status_code == 400
    assert "판매가" in res.json()["detail"]
    assert stub.put_calls == 0


def test_patch_discount_below_ten_won_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscount": {"value": 5, "unitType": "WON"}})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_discount_bad_unit_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={"immediateDiscount": {"value": 1000, "unitType": "달러"}})
    assert res.status_code == 400
    assert stub.put_calls == 0


# ─────────────────────────── 옵션 상품 ───────────────────────────
def test_patch_option_product_keeps_option_stock_and_warns(client, stub):
    stub.snapshot = make_snapshot(option=True)
    res = client.patch(URL, headers=PIN, json={"stockQuantity": 50})
    assert res.status_code == 200
    origin = stub.last_origin
    assert origin["stockQuantity"] == 50
    combos = origin["detailAttribute"]["optionInfo"]["optionCombinations"]
    assert [c["stockQuantity"] for c in combos] == [3, 4]     # 옵션 재고는 그대로
    assert any("옵션" in w for w in res.json()["warnings"])


# ─────────────────────────── 오류 처리 · 캐시 ───────────────────────────
def test_patch_naver_502(client, stub):
    stub.error = server.NaverError("네이버 API 오류 (HTTP_500): 장애", code="HTTP_500", status=502)
    res = client.patch(URL, headers=PIN, json={"name": "실패"})
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "HTTP_500"


def test_patch_naver_404(client, stub):
    stub.error = server.NaverError("네이버 API 오류 (NOT_FOUND): 상품 없음", code="NOT_FOUND", status=404)
    res = client.patch(URL, headers=PIN, json={"name": "실패"})
    assert res.status_code == 404


def test_patch_dry_run_does_not_call_naver(client, stub):
    res = client.patch(URL, headers=PIN, json={"salePrice": 25900, "dryRun": True})
    assert res.status_code == 200
    body = res.json()
    assert body["dryRun"] is True
    assert body["changes"]["salePrice"] == {"before": 32900, "after": 25900}
    assert body["requestPreview"]["salePrice"] == 25900
    assert stub.put_calls == 0


def test_patch_fills_cache_with_new_values(client, stub):
    client.get(URL, headers=PIN)                     # 캐시 채움 (조회 1회)
    client.patch(URL, headers=PIN, json={"name": "캐시 갱신"})   # 병합 기준은 항상 최신 (조회 2회차)
    res = client.get(URL, headers=PIN)
    assert stub.get_calls == 2                       # 수정 응답으로 캐시를 새로 채워 추가 조회 없음
    assert res.json()["cached"] is True
    assert res.json()["product"]["name"] == "캐시 갱신"


def test_patch_invalidates_cache_on_error(client, stub):
    client.get(URL, headers=PIN)                     # 1회
    stub.error = server.NaverError("boom", code="HTTP_500", status=502)
    assert client.patch(URL, headers=PIN, json={"name": "실패"}).status_code == 502   # 2회(최신 조회)
    stub.error = None
    client.get(URL, headers=PIN)
    assert stub.get_calls == 3                       # 실패 뒤에는 캐시를 쓰지 않고 다시 조회


def test_patch_reports_invalid_fields_from_naver(client, stub):
    stub.error = server.NaverError(
        "네이버 API 오류 (BAD_REQUEST): 잘못된 요청 (originProduct.name: 값이 올바르지 않습니다)",
        code="BAD_REQUEST", status=400)
    res = client.patch(URL, headers=PIN, json={"name": "x"})
    assert res.status_code == 400
    assert "originProduct.name" in res.json()["error"]["message"]


# ─────────────────────────── NaverClient 단위 테스트 ───────────────────────────
def _client_with_transport(handler) -> server.NaverClient:
    nc = server.NaverClient("id", "secret", "https://api.commerce.naver.com/external")
    nc._token = "test-token"
    nc._token_exp = time.time() + 3600
    nc._rl = server._RateLimiter(0)
    nc._http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                 base_url="https://api.commerce.naver.com/external")
    return nc


def test_naver_request_maps_404_and_code():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"code": "NOT_FOUND", "message": "상품이 없습니다"})

    nc = _client_with_transport(handler)
    with pytest.raises(server.NaverError) as captured:
        asyncio.run(nc.origin_product(ORIGIN_NO))
    assert captured.value.status == 404
    assert captured.value.code == "NOT_FOUND"
    assert "상품이 없습니다" in captured.value.message


def test_naver_request_sends_put_body():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["url"] = str(request.url)
        seen["body"] = request.content
        return httpx.Response(200, json={"originProductNo": ORIGIN_NO,
                                         "originProduct": {"name": "수정됨", "salePrice": 1000}})

    nc = _client_with_transport(handler)
    result = asyncio.run(nc.update_origin_product(ORIGIN_NO, {"originProduct": {"name": "수정됨"}}))
    assert seen["method"] == "PUT"
    assert seen["url"].endswith("/v2/products/origin-products/{}".format(ORIGIN_NO))
    assert b'"name":"\xec\x88\x98\xec\xa0\x95\xeb\x90\xa8"' in seen["body"] or "수정됨" in seen["body"].decode()
    assert result["originProductNo"] == ORIGIN_NO


def test_end_to_end_with_fake_naver_transport(client, monkeypatch):
    """실제 NaverClient 경로(GET → 병합 → PUT)를 가짜 전송 계층으로 끝까지 확인합니다."""
    import json

    snapshot = make_snapshot()
    captured = {}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=snapshot)
        body = json.loads(request.content)
        captured["method"] = request.method
        captured["path"] = request.url.path
        captured["body"] = body
        out = dict(body)
        out["originProductNo"] = ORIGIN_NO
        return httpx.Response(200, json=out)

    nc = server.naver
    monkeypatch.setattr(nc, "_token", "test-token", raising=False)
    monkeypatch.setattr(nc, "_token_exp", time.time() + 3600, raising=False)
    monkeypatch.setattr(nc, "_rl", server._RateLimiter(0), raising=False)
    monkeypatch.setattr(nc, "_http",
                        httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                          base_url=server.NAVER_API_BASE),
                        raising=False)

    got = client.get(URL, headers=PIN)
    assert got.status_code == 200
    assert got.json()["product"]["salePrice"] == 32900

    saved = client.patch(URL, headers=PIN, json={"salePrice": 25900, "displayStatusType": "SUSPENSION"})
    assert saved.status_code == 200
    assert captured["method"] == "PUT"
    assert captured["path"] == "/external/v2/products/origin-products/{}".format(ORIGIN_NO)
    sent = captured["body"]["originProduct"]
    assert sent["salePrice"] == 25900
    assert sent["name"] == "감성 캠핑 화로대 세트"
    assert "detailContent" not in sent
    assert captured["body"]["smartstoreChannelProduct"]["channelProductDisplayStatusType"] == "SUSPENSION"
    assert saved.json()["product"]["salePrice"] == 25900
    assert saved.json()["product"]["displayStatusType"] == "SUSPENSION"
