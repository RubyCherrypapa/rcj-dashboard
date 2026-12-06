"""상세페이지(detailContent)·이미지(images)·이미지 업로드 API 테스트 (v2.2.0).

가짜 네이버 API 만 씁니다. 실제 네이버 키·이미지 서버에는 접속하지 않습니다.
"""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest

import server
from conftest import ORIGIN_NO, PIN, NaverStub, make_snapshot

URL = "/api/products/{}".format(ORIGIN_NO)
UPLOAD = "/api/images/upload"

DETAIL_HTML = "<div class='detail'><h2>화로대</h2><p>접이식</p></div>"
REP_URL = "https://shop-phinf.pstatic.net/20261206/rep_new.jpg"
OPT_URL_1 = "https://shop-phinf.pstatic.net/20261206/opt_new1.jpg"
OPT_URL_2 = "https://shop-phinf.pstatic.net/20261206/opt_new2.jpg"


def png_bytes(seed: bytes = b"1") -> bytes:
    """PNG 시그니처 + 임의 바이트 (실제 이미지일 필요는 없습니다)."""
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x01\x02" + seed * 40 + b"\r\n"


def jpeg_bytes(seed: bytes = b"1") -> bytes:
    return b"\xff\xd8\xff\xe0\x00\x10JFIF" + seed * 40


def gif_bytes() -> bytes:
    return b"GIF89a" + b"\x01\x00\x01\x00" + b"\x00" * 20


# ─────────────────────────── 버전 ───────────────────────────
def test_version_is_220():
    assert server.VERSION == "2.2.0"
    assert server.app.version == "2.2.0"


# ─────────────────────────── 조회: 상세·이미지 ───────────────────────────
def test_get_product_includes_detail_content_and_images(client, stub):
    res = client.get(URL, headers=PIN)
    assert res.status_code == 200
    product = res.json()["product"]
    assert product["detailContent"] == "<div>상세 내용</div>"
    assert product["detailContentLength"] == len("<div>상세 내용</div>")
    assert product["images"] == {
        "representativeImage": {"url": "https://shop-phinf.pstatic.net/rep.jpg"},
        "optionalImages": [{"url": "https://shop-phinf.pstatic.net/opt1.jpg"}],
    }


def test_get_product_detail_content_missing_gives_empty_string(client, stub):
    snapshot = make_snapshot()
    snapshot["originProduct"].pop("detailContent")
    snapshot["originProduct"].pop("images")
    stub.snapshot = snapshot

    product = client.get(URL, headers=PIN).json()["product"]
    assert product["detailContent"] == ""
    assert product["detailContentLength"] == 0
    assert product["images"] == {"representativeImage": {"url": ""}, "optionalImages": []}


# ─────────────────────────── 수정: 상세페이지 ───────────────────────────
def test_patch_detail_content_is_sent_to_naver(client, stub):
    res = client.patch(URL, headers=PIN, json={"detailContent": DETAIL_HTML})
    assert res.status_code == 200
    body = res.json()
    assert body["changed"] is True
    assert stub.put_calls == 1
    assert stub.last_origin["detailContent"] == DETAIL_HTML
    # 긴 HTML 은 그대로 돌려주지 않고 요약(길이·해시·앞부분)만 돌려줍니다
    change = body["changes"]["detailContent"]
    assert change["after"]["length"] == len(DETAIL_HTML)
    assert change["before"]["length"] == len("<div>상세 내용</div>")
    assert change["after"]["preview"].startswith("<div class='detail'>")
    assert body["product"]["detailContent"] == DETAIL_HTML
    # 상세를 보낼 때도 다른 값은 유지
    assert stub.last_origin["salePrice"] == 32900
    assert stub.last_origin["images"]["representativeImage"]["url"].endswith("rep.jpg")


def test_patch_without_detail_content_omits_it(client, stub):
    """상세를 보내지 않으면 예전처럼 본문에서 빼서 스마트에디터 ONE 상세를 보존합니다."""
    res = client.patch(URL, headers=PIN, json={"name": "화로대 (리뉴얼)"})
    assert res.status_code == 200
    assert "detailContent" not in stub.last_origin
    assert "detailContent" not in res.json()["changes"]


def test_patch_detail_content_same_value_skips_naver(client, stub):
    res = client.patch(URL, headers=PIN, json={"detailContent": "<div>상세 내용</div>"})
    assert res.status_code == 200
    assert res.json()["changed"] is False
    assert stub.put_calls == 0


def test_patch_detail_content_null_rejected(client, stub):
    res = client.patch(URL, headers=PIN, json={"detailContent": None})
    assert res.status_code == 400
    assert "detailContent" in res.json()["detail"]
    assert stub.put_calls == 0


def test_patch_detail_content_empty_string_warns(client, stub):
    res = client.patch(URL, headers=PIN, json={"detailContent": ""})
    assert res.status_code == 200
    assert stub.last_origin["detailContent"] == ""
    assert any("상세페이지" in w for w in res.json()["warnings"])


def test_patch_dry_run_reports_detail_and_images(client, stub):
    res = client.patch(URL, headers=PIN, json={
        "detailContent": DETAIL_HTML,
        "images": {"representativeImage": REP_URL},
        "dryRun": True,
    })
    assert res.status_code == 200
    body = res.json()
    assert body["dryRun"] is True
    assert stub.put_calls == 0
    preview = body["requestPreview"]
    assert preview["detailContentIncluded"] is True
    assert preview["detailContentLength"] == len(DETAIL_HTML)
    assert preview["images"]["representativeImage"]["url"] == REP_URL
    assert body["changes"]["images"]["after"]["representativeImage"]["url"] == REP_URL


# ─────────────────────────── 수정: 이미지 ───────────────────────────
def test_patch_images_accepts_string_and_object_forms(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {
        "representativeImage": REP_URL,                      # 문자열
        "optionalImages": [OPT_URL_1, {"url": OPT_URL_2}],   # 둘 다 허용
    }})
    assert res.status_code == 200
    images = stub.last_origin["images"]
    assert images == {
        "representativeImage": {"url": REP_URL},
        "optionalImages": [{"url": OPT_URL_1}, {"url": OPT_URL_2}],
    }
    assert res.json()["product"]["images"] == images
    assert res.json()["changes"]["images"]["before"]["representativeImage"]["url"].endswith("rep.jpg")


def test_patch_optional_images_only_keeps_representative(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"optionalImages": [OPT_URL_1]}})
    assert res.status_code == 200
    images = stub.last_origin["images"]
    assert images["representativeImage"]["url"] == "https://shop-phinf.pstatic.net/rep.jpg"
    assert images["optionalImages"] == [{"url": OPT_URL_1}]


def test_patch_representative_image_only_keeps_optional(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"representativeImage": {"url": REP_URL}}})
    assert res.status_code == 200
    images = stub.last_origin["images"]
    assert images["representativeImage"]["url"] == REP_URL
    assert images["optionalImages"] == [{"url": "https://shop-phinf.pstatic.net/opt1.jpg"}]


def test_patch_images_shorthand_string(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": REP_URL})
    assert res.status_code == 200
    assert stub.last_origin["images"]["representativeImage"]["url"] == REP_URL


def test_patch_empty_optional_images_clears_list(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"optionalImages": []}})
    assert res.status_code == 200
    assert stub.last_origin["images"]["optionalImages"] == []
    assert stub.last_origin["images"]["representativeImage"]["url"].endswith("rep.jpg")


def test_patch_without_images_preserves_existing(client, stub):
    res = client.patch(URL, headers=PIN, json={"salePrice": 29900})
    assert res.status_code == 200
    assert stub.last_origin["images"]["representativeImage"]["url"].endswith("rep.jpg")
    assert stub.last_origin["images"]["optionalImages"] == [{"url": "https://shop-phinf.pstatic.net/opt1.jpg"}]
    assert "images" not in res.json()["changes"]


def test_patch_images_same_value_skips_naver(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {
        "representativeImage": "https://shop-phinf.pstatic.net/rep.jpg",
        "optionalImages": ["https://shop-phinf.pstatic.net/opt1.jpg"],
    }})
    assert res.status_code == 200
    assert res.json()["changed"] is False
    assert stub.put_calls == 0


def test_patch_images_rejects_too_many_optional(client, stub):
    res = client.patch(URL, headers=PIN, json={
        "images": {"optionalImages": ["https://shop-phinf.pstatic.net/{}.jpg".format(i) for i in range(10)]}})
    assert res.status_code == 400
    assert "9" in res.json()["detail"]
    assert stub.put_calls == 0


def test_patch_images_rejects_unknown_key(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"representative": REP_URL}})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_images_rejects_bad_url(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"representativeImage": "rep.jpg"}})
    assert res.status_code == 400
    assert "http" in res.json()["detail"]
    assert stub.put_calls == 0


def test_patch_images_rejects_empty_representative(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"representativeImage": None}})
    assert res.status_code == 400
    assert stub.put_calls == 0


def test_patch_images_outside_host_warns(client, stub):
    res = client.patch(URL, headers=PIN, json={"images": {"representativeImage": "https://example.com/a.jpg"}})
    assert res.status_code == 200
    assert any("상품 이미지 다건 등록" in w for w in res.json()["warnings"])


def test_patch_images_cache_reflects_new_urls(client, stub):
    client.get(URL, headers=PIN)                                  # 캐시 채움 (조회 1회)
    client.patch(URL, headers=PIN, json={"images": {"representativeImage": REP_URL}})
    res = client.get(URL, headers=PIN)
    assert stub.get_calls == 2                                    # 수정 응답으로 캐시 갱신 (추가 조회 없음)
    assert res.json()["cached"] is True
    assert res.json()["product"]["images"]["representativeImage"]["url"] == REP_URL


def test_patch_detail_and_images_together(client, stub):
    res = client.patch(URL, headers=PIN, json={
        "detailContent": DETAIL_HTML,
        "images": {"representativeImage": REP_URL, "optionalImages": [OPT_URL_1]},
        "stockQuantity": 7,
    })
    assert res.status_code == 200
    origin = stub.last_origin
    assert origin["detailContent"] == DETAIL_HTML
    assert origin["images"]["optionalImages"] == [{"url": OPT_URL_1}]
    assert origin["stockQuantity"] == 7
    assert set(res.json()["changes"]) == {"detailContent", "images", "stockQuantity"}


# ─────────────────────────── 이미지 업로드: 인증·검증 ───────────────────────────
def test_upload_requires_pin(client, stub):
    res = client.post(UPLOAD, files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 401
    assert stub.upload_calls == 0


def test_upload_rejects_wrong_pin(client, stub):
    res = client.post(UPLOAD, headers={"X-Dashboard-Pin": "0000"},
                      files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 401
    assert stub.upload_calls == 0


def test_upload_single_file(client, stub):
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("rep.png", png_bytes(), "image/png"))])
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["version"] == "2.2.0"
    assert body["count"] == 1
    assert body["urls"] == ["https://shop-phinf.pstatic.net/20261206/{}/rep.png".format(ORIGIN_NO)]
    assert body["images"] == [{"url": body["urls"][0]}]
    assert stub.upload_calls == 1
    name, data, mime = stub.last_uploads[0]
    assert name == "rep.png"
    assert data == png_bytes()
    assert mime == "image/png"


def test_upload_multiple_files_with_both_field_names(client, stub):
    res = client.post(UPLOAD, headers=PIN, files=[
        ("imageFiles", ("a.png", png_bytes(), "image/png")),
        ("imageFiles", ("b.jpg", jpeg_bytes(), "image/jpeg")),
        ("file", ("c.gif", gif_bytes(), "image/gif")),
    ])
    assert res.status_code == 200
    body = res.json()
    assert body["count"] == 3
    assert [image["url"].rsplit("/", 1)[-1] for image in body["images"]] == ["a.png", "b.jpg", "c.gif"]
    assert [mime for _n, _d, mime in stub.last_uploads] == ["image/png", "image/jpeg", "image/gif"]
    assert [name for name, _d, _m in stub.last_uploads] == ["a.png", "b.jpg", "c.gif"]


def test_upload_detects_mime_from_bytes_not_filename(client, stub):
    """확장자가 .txt 여도 실제 바이트가 PNG 면 image/png 로 올립니다 (네이버 검사 기준)."""
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("사진.txt", png_bytes(), "text/plain"))])
    assert res.status_code == 200
    name, _data, mime = stub.last_uploads[0]
    assert name == "사진.txt"
    assert mime == "image/png"


def test_upload_rejects_non_image(client, stub):
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("note.txt", b"hello world", "text/plain"))])
    assert res.status_code == 400
    assert "JPEG" in res.json()["detail"]
    assert stub.upload_calls == 0


def test_upload_rejects_empty_file(client, stub):
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("empty.png", b"", "image/png"))])
    assert res.status_code == 400
    assert stub.upload_calls == 0


def test_upload_without_file_rejected(client, stub):
    res = client.post(UPLOAD, headers=PIN, data={"memo": "파일 없음"})
    assert res.status_code == 400
    assert "multipart" in res.json()["detail"]
    assert stub.upload_calls == 0


def test_upload_multipart_without_file_part_rejected(client, stub):
    res = client.post(UPLOAD, headers=PIN, files=[("imageFiles", ("", b"", "image/png"))])
    assert res.status_code == 400
    assert stub.upload_calls == 0


def test_upload_too_many_files_rejected(client, stub):
    files = [("imageFiles", ("{}.png".format(i), png_bytes(bytes([i])), "image/png")) for i in range(11)]
    res = client.post(UPLOAD, headers=PIN, files=files)
    assert res.status_code == 400
    assert "10" in res.json()["detail"]
    assert stub.upload_calls == 0


def test_upload_dry_run_query_does_not_upload(client, stub):
    res = client.post(UPLOAD + "?dryRun=1", headers=PIN,
                      files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 200
    body = res.json()
    assert body["dryRun"] is True
    assert body["count"] == 1
    assert body["files"][0]["mimeType"] == "image/png"
    assert body["files"][0]["bytes"] == len(png_bytes())
    assert stub.upload_calls == 0


def test_upload_dry_run_form_field(client, stub):
    res = client.post(UPLOAD, headers=PIN, data={"dryRun": "true"},
                      files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 200
    assert res.json()["dryRun"] is True
    assert stub.upload_calls == 0


def test_upload_naver_error_passes_through(client, stub):
    stub.upload_error = server.NaverError(
        "네이버 API 오류 (BAD_REQUEST): 이미지 업로드중 오류가 발생하였습니다.",
        code="BAD_REQUEST", status=400)
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 400
    body = res.json()
    assert body["ok"] is False
    assert body["error"]["code"] == "BAD_REQUEST"
    assert stub.upload_calls == 1


def test_upload_naver_5xx_becomes_502(client, stub):
    stub.upload_error = server.NaverError("네이버 API 오류 (INTERNAL_SERVER_ERROR): 장애",
                                          code="INTERNAL_SERVER_ERROR", status=502)
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 502


def test_upload_empty_naver_response_is_error(client, stub, monkeypatch):
    async def empty(files):
        return {}

    monkeypatch.setattr(server.naver, "upload_images", empty)
    res = client.post(UPLOAD, headers=PIN,
                      files=[("imageFiles", ("a.png", png_bytes(), "image/png"))])
    assert res.status_code == 502
    assert res.json()["error"]["code"] == "BAD_RESPONSE"


# ─────────────────────────── NaverClient: multipart 전송 ───────────────────────────
def _client_with_transport(handler, secret: str = "secret") -> server.NaverClient:
    nc = server.NaverClient("id", secret, "https://api.commerce.naver.com/external")
    nc._token = "test-token"
    nc._token_exp = time.time() + 3600
    nc._rl = server._RateLimiter(0)
    nc._http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                                 base_url="https://api.commerce.naver.com/external")
    return nc


def test_naver_upload_sends_multipart_with_boundary():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["content_type"] = request.headers.get("content-type", "")
        seen["authorization"] = request.headers.get("authorization", "")
        seen["body"] = request.content
        return httpx.Response(200, json={"images": [{"url": "https://shop-phinf.pstatic.net/a.jpg"}]})

    nc = _client_with_transport(handler)
    result = asyncio.run(nc.upload_images([("a.png", png_bytes(), "image/png"),
                                           ("b.jpg", jpeg_bytes(), "image/jpeg")]))
    assert seen["method"] == "POST"
    assert seen["path"] == "/external/v1/product-images/upload"
    assert seen["content_type"].startswith("multipart/form-data; boundary=")
    assert seen["authorization"] == "Bearer test-token"          # boundary 는 토큰에 넣지 않습니다
    assert seen["body"].count(b'name="imageFiles"') == 2
    assert b'filename="a.png"' in seen["body"]
    assert png_bytes() in seen["body"]
    assert result["images"][0]["url"] == "https://shop-phinf.pstatic.net/a.jpg"


def test_naver_upload_maps_error_code():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={
            "code": "BAD_REQUEST",
            "message": "이미지 업로드중 오류가 발생하였습니다.",
            "invalidInputs": [{"name": "imageFiles[0]", "type": "PhotoInfraUpload.extension",
                               "message": "JPEG, JPG, GIF, PNG, BMP 파일만 업로드가 가능합니다."}],
        })

    nc = _client_with_transport(handler)
    with pytest.raises(server.NaverError) as captured:
        asyncio.run(nc.upload_images([("bad.txt", b"nope", "text/plain")]))
    assert captured.value.status == 400
    assert captured.value.code == "BAD_REQUEST"
    assert "imageFiles[0]" in captured.value.message


def test_naver_upload_retries_once_on_401():
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/external/v1/oauth2/token":
            return httpx.Response(200, json={"access_token": "fresh", "expires_in": 3600})
        if len(calls) <= 2:      # 첫 업로드는 만료된 토큰으로 401
            return httpx.Response(401, json={"code": "UNAUTHORIZED", "message": "expired"})
        return httpx.Response(200, json={"images": [{"url": "https://shop-phinf.pstatic.net/b.jpg"}]})

    nc = _client_with_transport(handler, secret=server.bcrypt.gensalt(rounds=4).decode("ascii"))
    result = asyncio.run(nc.upload_images([("b.jpg", jpeg_bytes(), "image/jpeg")]))
    assert result["images"][0]["url"] == "https://shop-phinf.pstatic.net/b.jpg"
    assert calls[0] == "/external/v1/product-images/upload"
    assert "/external/v1/oauth2/token" in calls


def test_naver_upload_rejects_more_than_ten_files():
    nc = _client_with_transport(lambda request: httpx.Response(200, json={}))
    with pytest.raises(server.NaverError) as captured:
        asyncio.run(nc.upload_images([("a.png", b"x", "image/png")] * 11))
    assert captured.value.status == 400


# ─────────────────────────── 끝까지: 업로드 → 상품 이미지 반영 ───────────────────────────
def test_upload_then_patch_images_round_trip(client, stub):
    up = client.post(UPLOAD, headers=PIN,
                     files=[("imageFiles", ("new.png", png_bytes(), "image/png"))])
    assert up.status_code == 200
    url = up.json()["urls"][0]

    saved = client.patch(URL, headers=PIN, json={"images": {"representativeImage": url}})
    assert saved.status_code == 200
    assert stub.last_origin["images"]["representativeImage"]["url"] == url
    assert saved.json()["product"]["images"]["representativeImage"]["url"] == url
