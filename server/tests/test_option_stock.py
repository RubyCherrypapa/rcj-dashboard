"""옵션별 재고 수정 API 테스트 (v2.3.0) — 가짜 네이버 API 로 검증합니다."""
from __future__ import annotations

import asyncio
import copy
import time

import httpx
import pytest

import server
from conftest import ORIGIN_NO, PIN, NaverStub, make_snapshot

URL = "/api/products/{}/option-stock".format(ORIGIN_NO)
GET = "/api/products/{}".format(ORIGIN_NO)


def option_snapshot(*, use_stock: bool | None = True, standards: bool = False) -> dict:
    """조합형 2개(+필요하면 표준형 1개) 옵션 상품."""
    snap = make_snapshot(option=True)
    info = snap["originProduct"]["detailAttribute"]["optionInfo"]
    info["optionCombinations"][0].update({"price": -1000, "usable": True})
    info["optionCombinations"][1].update({"price": 500, "usable": False})
    if use_stock is not None:
        info["useStockManagement"] = use_stock
    if standards:
        info["optionStandards"] = [{"id": 101, "stockQuantity": 7, "usable": True,
                                    "optionName1": "L"}]
    snap["originProduct"]["stockQuantity"] = 14
    return snap


def combo_body(body: dict) -> list:
    return body["optionInfo"]["optionCombinations"]


# ─────────────────────────── 인증·기본 검증 ───────────────────────────
def test_requires_pin(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]})
    assert res.status_code == 401
    assert stub.option_put_calls == 0


def test_rejects_wrong_pin(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]},
                     headers={"X-Dashboard-Pin": "0000"})
    assert res.status_code == 401
    assert stub.option_put_calls == 0


def test_invalid_product_no(client, stub):
    res = client.put("/api/products/abc/option-stock",
                     json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]}, headers=PIN)
    assert res.status_code == 400


def test_empty_body_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={}, headers=PIN)
    assert res.status_code == 400
    assert "옵션" in res.json()["detail"]
    assert stub.option_put_calls == 0


def test_empty_list_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": []}, headers=PIN)
    assert res.status_code == 400
    assert stub.option_put_calls == 0


def test_unknown_field_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}],
                                "stokcQuantity": 3}, headers=PIN)
    assert res.status_code == 422 or res.status_code == 400
    assert stub.option_put_calls == 0


# ─────────────────────────── 조회 응답의 옵션 목록 ───────────────────────────
def test_get_product_includes_option_list(client, stub):
    stub.snapshot = option_snapshot(standards=True)
    res = client.get(GET, headers=PIN)
    assert res.status_code == 200
    product = res.json()["product"]
    assert product["hasOptions"] is True
    assert product["useStockManagement"] is True
    assert product["optionStockSum"] == 3 + 4 + 7
    rows = {row["id"]: row for row in product["options"]}
    assert rows[1] == {"id": 1, "type": "COMBINATION", "name": "블랙",
                       "stockQuantity": 3, "price": -1000, "usable": True}
    assert rows[2] == {"id": 2, "type": "COMBINATION", "name": "실버",
                       "stockQuantity": 4, "price": 500, "usable": False}
    assert rows[101] == {"id": 101, "type": "STANDARD", "name": "L",
                         "stockQuantity": 7, "price": None, "usable": True}


def test_product_without_options_rejected(client, stub):
    stub.snapshot = make_snapshot(option=False)
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]},
                     headers=PIN)
    assert res.status_code == 400
    assert "stockQuantity" in res.json()["detail"]
    assert stub.option_put_calls == 0


# ─────────────────────────── 정상 병합 ───────────────────────────
def test_simple_list_merges_existing_price_and_usable(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 9}]},
                     headers=PIN)
    assert res.status_code == 200
    payload = res.json()
    assert payload["ok"] is True and payload["changed"] is True
    body = stub.last_option_body
    # 판매가는 기존 값 그대로, 옵션가는 생략했지만 기존 -1000 이 병합됐습니다.
    assert body["productSalePrice"] == {"salePrice": 32900}
    assert combo_body(body) == [{"id": 1, "stockQuantity": 9, "price": -1000, "usable": True}]
    assert body["optionInfo"]["useStockManagement"] is True
    assert payload["optionStockSumBefore"] == 7
    assert payload["optionStockSumAfter"] == 13
    row = {row["id"]: row for row in payload["options"]}[1]
    assert row["stockQuantity"] == 9
    assert payload["product"]["optionStockSum"] == 13


def test_option_info_wrapper_shape(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionInfo": {"optionCombinations": [
        {"id": 2, "stockQuantity": 11}]}}, headers=PIN)
    assert res.status_code == 200
    assert combo_body(stub.last_option_body) == [
        {"id": 2, "stockQuantity": 11, "price": 500, "usable": False}]


def test_only_sent_options_are_in_payload(client, stub):
    stub.snapshot = option_snapshot(standards=True)
    res = client.put(URL, json={"optionCombinations": [{"id": 2, "stockQuantity": 0}]},
                     headers=PIN)
    assert res.status_code == 200
    body = stub.last_option_body
    assert [row["id"] for row in combo_body(body)] == [2]
    assert "optionStandards" not in body["optionInfo"]      # 보내지 않은 옵션은 건드리지 않습니다
    assert stub.snapshot["originProduct"]["detailAttribute"]["optionInfo"][
        "optionStandards"][0]["stockQuantity"] == 7


def test_standard_option_stock(client, stub):
    snap = make_snapshot(option=False)
    snap["originProduct"]["detailAttribute"]["optionInfo"] = {
        "optionStandards": [{"id": 101, "stockQuantity": 7, "usable": True,
                             "optionName1": "L"}],
        "useStockManagement": True,
    }
    stub.snapshot = snap
    res = client.put(URL, json={"optionStandards": [{"id": "101", "stockQuantity": 2}]},
                     headers=PIN)
    assert res.status_code == 200
    body = stub.last_option_body
    assert body["optionInfo"]["optionStandards"] == [
        {"id": 101, "stockQuantity": 2, "price": 0, "usable": True}]
    assert "optionCombinations" not in body["optionInfo"]
    assert res.json()["product"]["optionStockSum"] == 2


def test_dry_run_returns_payload_without_naver_call(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 20}],
                                "dryRun": True}, headers=PIN)
    assert res.status_code == 200
    payload = res.json()
    assert payload["dryRun"] is True
    assert stub.option_put_calls == 0
    assert stub.get_calls == 1
    assert payload["payload"]["optionInfo"]["optionCombinations"][0]["stockQuantity"] == 20
    change = payload["changes"]["options"][0]
    assert change["id"] == 1
    assert change["changes"]["stockQuantity"] == {"before": 3, "after": 20}
    assert payload["optionStockSumAfter"] == 20 + 4
    # dryRun 은 아무것도 바꾸지 않습니다
    assert stub.snapshot["originProduct"]["detailAttribute"]["optionInfo"][
        "optionCombinations"][0]["stockQuantity"] == 3


def test_no_change_skips_naver(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 3}]},
                     headers=PIN)
    assert res.status_code == 200
    payload = res.json()
    assert payload["changed"] is False
    assert stub.option_put_calls == 0
    assert "같습니다" in payload["message"]


def test_patch_method_also_allowed(client, stub):
    stub.snapshot = option_snapshot()
    res = client.patch(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 6}]},
                       headers=PIN)
    assert res.status_code == 200
    assert stub.option_put_calls == 1


# ─────────────────────────── 잘못된 입력 ───────────────────────────
@pytest.mark.parametrize("stock", [-1, -20, 100_000_000, "다섯", 2.5, None, True])
def test_bad_stock_rejected(client, stub, stock):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": stock}]},
                     headers=PIN)
    assert res.status_code == 400
    assert stub.option_put_calls == 0


def test_unknown_option_id_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 999, "stockQuantity": 5}]},
                     headers=PIN)
    assert res.status_code == 400
    assert "999" in res.json()["detail"]
    assert "사용 가능한 id" in res.json()["detail"]
    assert stub.option_put_calls == 0


def test_missing_id_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"stockQuantity": 5}]}, headers=PIN)
    assert res.status_code == 400
    assert "id" in res.json()["detail"]


def test_duplicate_id_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [
        {"id": 1, "stockQuantity": 5}, {"id": "1", "stockQuantity": 6}]}, headers=PIN)
    assert res.status_code == 400
    assert "두 번" in res.json()["detail"]


def test_unknown_entry_field_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stock": 5}]}, headers=PIN)
    assert res.status_code == 400
    assert "stock" in res.json()["detail"]


def test_usable_must_be_bool(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "usable": "yes"}]},
                     headers=PIN)
    assert res.status_code == 400
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "usable": False}]},
                     headers=PIN)
    assert res.status_code == 200
    assert combo_body(stub.last_option_body)[0]["usable"] is False


def test_bad_option_info_shape(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionInfo": {"optionCombinations": {"id": 1}}}, headers=PIN)
    assert res.status_code == 400
    res = client.put(URL, json={"optionInfo": {"optionCombo": []}}, headers=PIN)
    assert res.status_code == 400
    res = client.put(URL, json={"optionInfo": "x"}, headers=PIN)
    assert res.status_code == 400


def test_option_price_change_requires_sale_price(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "price": 3000}]}, headers=PIN)
    assert res.status_code == 200
    body = stub.last_option_body
    assert body["productSalePrice"] == {"salePrice": 32900}      # 기존 판매가 유지
    assert combo_body(body)[0]["price"] == 3000
    assert combo_body(body)[0]["stockQuantity"] == 3              # 재고는 기존 값 병합


def test_sale_price_override_notifies(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}],
                                "productSalePrice": {"salePrice": 35900}}, headers=PIN)
    assert res.status_code == 200
    assert stub.last_option_body["productSalePrice"] == {"salePrice": 35900}
    assert any("판매가" in w for w in res.json()["warnings"])
    assert res.json()["product"]["salePrice"] == 35900


def test_negative_effective_price_rejected(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 2, "price": -40000}]}, headers=PIN)
    assert res.status_code == 400
    assert "0원 미만" in res.json()["detail"]
    assert stub.option_put_calls == 0


# ─────────────────────────── 옵션 재고 관리 여부 ───────────────────────────
def test_use_stock_management_false_needs_all_options(client, stub):
    stub.snapshot = option_snapshot(use_stock=False)
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]},
                     headers=PIN)
    assert res.status_code == 400
    assert "모든 옵션" in res.json()["detail"]
    assert stub.option_put_calls == 0


def test_use_stock_management_false_needs_explicit_stock(client, stub):
    stub.snapshot = option_snapshot(use_stock=False)
    # 모든 옵션 id 를 보냈더라도 재고 수량을 생략하면 0 으로 채워질 수 있어 막습니다.
    res = client.put(URL, json={"optionCombinations": [
        {"id": 1, "stockQuantity": 5}, {"id": 2, "price": 0}]}, headers=PIN)
    assert res.status_code == 400
    assert "stockQuantity" in res.json()["detail"]
    assert stub.option_put_calls == 0


def test_use_stock_management_false_with_all_options_turns_on(client, stub):
    stub.snapshot = option_snapshot(use_stock=False)
    res = client.put(URL, json={"optionCombinations": [
        {"id": 1, "stockQuantity": 5}, {"id": 2, "stockQuantity": 6}]}, headers=PIN)
    assert res.status_code == 200
    body = stub.last_option_body
    assert body["optionInfo"]["useStockManagement"] is True
    assert any("켜집니다" in w for w in res.json()["warnings"])


def test_request_use_stock_management_false_blocked(client, stub):
    stub.snapshot = option_snapshot()
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}],
                                "useStockManagement": False}, headers=PIN)
    assert res.status_code == 400
    assert "useStockManagement" in res.json()["detail"]


def test_request_use_stock_management_true(client, stub):
    stub.snapshot = option_snapshot(use_stock=None)
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}],
                                "useStockManagement": True}, headers=PIN)
    assert res.status_code == 200
    assert stub.last_option_body["optionInfo"]["useStockManagement"] is True


def test_immediate_discount_policy_passthrough(client, stub):
    stub.snapshot = option_snapshot()
    policy = {"discountMethod": {"value": 1000, "unitType": "WON",
                                 "startDate": "2026-12-01T00:00:00.000+09:00",
                                 "endDate": "2026-12-31T23:59:00.000+09:00"}}
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}],
                                "immediateDiscountPolicy": policy}, headers=PIN)
    assert res.status_code == 200
    assert stub.last_option_body["immediateDiscountPolicy"] == policy
    # 보내지 않으면 필드 자체가 빠져 기존 즉시할인이 유지됩니다
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 4}]},
                     headers=PIN)
    assert "immediateDiscountPolicy" not in stub.last_option_body


# ─────────────────────────── 네이버 오류·캐시 ───────────────────────────
def test_naver_error_passed_through(client, stub):
    stub.snapshot = option_snapshot()
    stub.option_error = server.NaverError("네이버 API 오류 (BAD_REQUEST): 옵션 정보를 확인해 주세요",
                                          code="BAD_REQUEST", status=400)
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]},
                     headers=PIN)
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "BAD_REQUEST"
    assert stub.option_put_calls == 1


def test_naver_server_error_becomes_502(client, stub):
    stub.snapshot = option_snapshot()
    stub.option_error = server.NaverError("네이버 API 오류 (INTERNAL_SERVER_ERROR): 잠시 뒤 다시",
                                          code="INTERNAL_SERVER_ERROR", status=502)
    res = client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 5}]},
                     headers=PIN)
    assert res.status_code == 502


def test_cache_invalidated_after_option_change(client, stub):
    stub.snapshot = option_snapshot()
    first = client.get(GET, headers=PIN).json()
    assert first["cached"] is False
    assert {row["id"]: row for row in first["product"]["options"]}[1]["stockQuantity"] == 3

    client.put(URL, json={"optionCombinations": [{"id": 1, "stockQuantity": 8}]}, headers=PIN)
    after = client.get(GET, headers=PIN).json()
    # 수정 직후 재조회로 캐시가 새 값으로 채워져야 합니다(옛 값이 남지 않음).
    assert {row["id"]: row for row in after["product"]["options"]}[1]["stockQuantity"] == 8


def test_patch_stock_warning_points_to_option_stock(client, stub):
    stub.snapshot = option_snapshot()
    res = client.patch(GET, json={"stockQuantity": 20}, headers=PIN)
    assert res.status_code == 200
    warnings = res.json()["warnings"]
    assert any("/option-stock" in w for w in warnings)


# ─────────────────────────── NaverClient: 경로·본문·빈 응답 ───────────────────────────
def _client_with_transport(handler) -> server.NaverClient:
    nc = server.NaverClient("id", "secret", "https://api.commerce.naver.com/external")
    nc._token = "test-token"
    nc._token_exp = time.time() + 3600
    nc._rl = server._RateLimiter(0)
    nc._http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                 base_url="https://api.commerce.naver.com/external")
    return nc


def test_naver_option_stock_path_and_empty_response():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["body"] = request.content
        seen["authorization"] = request.headers.get("authorization", "")
        return httpx.Response(200, content=b"")

    nc = _client_with_transport(handler)
    body = {"productSalePrice": {"salePrice": 32900},
            "optionInfo": {"optionCombinations": [
                {"id": 1, "stockQuantity": 5, "price": 0, "usable": True}]}}
    result = asyncio.run(nc.update_option_stock(ORIGIN_NO, body))
    assert result == {}                                    # 본문 없는 성공도 오류로 보지 않습니다
    assert seen["method"] == "PUT"
    assert seen["path"] == "/external/v1/products/origin-products/{}/option-stock".format(ORIGIN_NO)
    assert seen["authorization"] == "Bearer test-token"
    assert b'"stockQuantity":5' in seen["body"]


def test_naver_option_stock_maps_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"code": "BAD_REQUEST",
                                         "message": "입력한 데이터가 유효하지 않습니다.",
                                         "invalidInputs": [{"name": "optionInfo",
                                                            "message": "데이터를 입력해 주세요."}]})

    nc = _client_with_transport(handler)
    with pytest.raises(server.NaverError) as info:
        asyncio.run(nc.update_option_stock(ORIGIN_NO, {"optionInfo": {}}))
    assert info.value.status == 400
    assert "optionInfo" in info.value.message
