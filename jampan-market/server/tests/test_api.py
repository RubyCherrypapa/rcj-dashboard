"""좌판장터 API 자동 테스트.

실행:
    cd server && python -m pytest tests -q
    또는  python tests/run_tests.py
"""
from __future__ import annotations

import pytest

from conftest import auth, make_biz_no, register_business, register_personal


# ────────────────────────── 기본 ──────────────────────────
def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["app"] == "jampan-market"


def test_meta_lists_categories_and_domains(client):
    body = client.get("/api/meta").json()
    ids = [c["id"] for c in body["categories"]]
    assert "camping" in ids and "craft" in ids
    assert "smartstore.naver.com" in body["allowed_domains"]
    assert body["report_hide_threshold"] == 3
    assert {r["id"] for r in body["report_reasons"]} == {"scam", "spam", "illegal", "other"}


def test_seed_only_when_empty(seeded_client):
    items = seeded_client.get("/api/stalls").json()
    assert items["total"] == 6
    first = items["items"][0]
    assert first["shop"] == "RCJ 루체파파"
    assert first["url"].startswith("https://smartstore.naver.com/rubycherrypapa/")
    # 다시 시드해도 늘어나지 않아야 한다
    import server

    server.seed_if_empty()
    assert seeded_client.get("/api/stalls").json()["total"] == 6


# ────────────────────────── 가입 / 로그인 ──────────────────────────
def test_business_register_and_login(client):
    biz = make_biz_no("123456789")
    r = register_business(client, biz_no=biz, shop="루체 공방", pw="goodpass1")
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["token"]
    assert data["user"]["kind"] == "business"
    assert data["user"]["name"] == "루체 공방"
    # API 키가 없는 환경에서는 형식검증 상태로 가입 허용
    assert data["user"]["biz_status"] == "format_ok"
    assert "형식검증" in data["user"]["biz_detail"]

    ok = client.post("/api/auth/login", json={"kind": "business", "biz_no": biz, "password": "goodpass1"})
    assert ok.status_code == 200 and ok.json()["token"]
    bad = client.post("/api/auth/login", json={"kind": "business", "biz_no": biz, "password": "wrongpass"})
    assert bad.status_code == 401


def test_business_register_rejects_bad_checksum(client):
    biz = make_biz_no("123456789")
    wrong = biz[:9] + str((int(biz[9]) + 1) % 10)
    r = register_business(client, biz_no=wrong)
    assert r.status_code == 400
    assert "체크섬" in r.json()["detail"]


def test_business_register_rejects_short_number(client):
    r = register_business(client, biz_no="12345")
    assert r.status_code == 400


def test_duplicate_business_number(client):
    biz = make_biz_no("111222333")
    assert register_business(client, biz_no=biz).status_code == 200
    again = register_business(client, biz_no=biz, shop="다른상점")
    assert again.status_code == 409


def test_personal_register_login_and_duplicate(client):
    r = register_personal(client, phone="010-1234-5678")
    assert r.status_code == 200, r.text
    user = r.json()["user"]
    assert user["kind"] == "personal"
    assert user["phone_masked"] == "010-****-5678"
    assert register_personal(client, phone="01012345678").status_code == 409
    login = client.post("/api/auth/login", json={"kind": "personal", "phone": "01012345678", "password": "secret12"})
    assert login.status_code == 200


def test_personal_rejects_invalid_phone(client):
    assert register_personal(client, phone="02-123-4567").status_code == 400


def test_short_password_rejected(client):
    r = client.post(
        "/api/auth/register",
        json={"kind": "personal", "phone": "01099998888", "password": "123"},
    )
    assert r.status_code == 400


def test_me_and_logout(client):
    token = register_personal(client).json()["token"]
    me = client.get("/api/auth/me", headers=auth(token)).json()
    assert me["user"]["kind"] == "personal"
    assert client.post("/api/auth/logout", headers=auth(token)).status_code == 200
    assert client.get("/api/auth/me", headers=auth(token)).json()["user"] is None


def test_change_password(client):
    token = register_business(client, pw="oldpass1").json()["token"]
    changed = client.post(
        "/api/auth/password",
        headers=auth(token),
        json={"current_password": "oldpass1", "new_password": "newpass1"},
    )
    assert changed.status_code == 200
    # 비밀번호를 바꾸면 기존 토큰은 무효화된다
    assert client.get("/api/auth/me", headers=auth(token)).json()["user"] is None


# ────────────────────────── 좌판 등록·수정·삭제 ──────────────────────────
def test_create_stall_and_auto_category(client):
    token = register_business(client, shop="캠핑상점").json()["token"]
    r = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "캠핑 화로대 그리들 세트 특가", "url": "https://smartstore.naver.com/abc/products/1"},
    )
    assert r.status_code == 200, r.text
    stall = r.json()["stall"]
    assert stall["category"] == "camping"  # 링크·문구로 자동 분류
    assert stall["platform"] == "스마트스토어"
    assert stall["shop"] == "캠핑상점"
    assert stall["mine"] is True

    # 카테고리를 직접 고르면 그 값이 우선
    r2 = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"category": "craft", "shout": "수제 가죽 지갑", "url": "https://smartstore.naver.com/abc/products/2"},
    )
    assert r2.json()["stall"]["category"] == "craft"

    listing = client.get("/api/stalls", params={"category": "craft"}).json()
    assert listing["total"] == 1
    assert listing["items"][0]["shout"] == "수제 가죽 지갑"


def test_stall_url_without_scheme_is_normalized(client):
    token = register_business(client).json()["token"]
    r = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "링크 테스트 상품", "url": "smartstore.naver.com/abc/products/3"},
    )
    assert r.status_code == 200
    assert r.json()["stall"]["url"].startswith("https://smartstore.naver.com/")


def test_personal_cannot_create_stall(client):
    token = register_personal(client).json()["token"]
    r = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "손님 등록 시도", "url": "https://smartstore.naver.com/abc/products/4"},
    )
    assert r.status_code == 403


def test_anonymous_cannot_create_stall(client):
    r = client.post(
        "/api/stalls",
        json={"shout": "비회원 등록 시도", "url": "https://smartstore.naver.com/abc/products/5"},
    )
    assert r.status_code == 401


def test_update_and_delete_own_stall(client):
    token = register_business(client).json()["token"]
    sid = client.post(
        "/api/stalls",
        headers=auth(token),
        json={"shout": "처음 문구", "url": "https://smartstore.naver.com/abc/products/6"},
    ).json()["stall"]["id"]
    upd = client.patch(
        f"/api/stalls/{sid}",
        headers=auth(token),
        json={"category": "food", "shout": "바뀐 문구", "url": "https://brand.naver.com/abc/products/6"},
    )
    assert upd.status_code == 200
    assert upd.json()["stall"]["shout"] == "바뀐 문구"
    assert upd.json()["stall"]["category"] == "food"
    assert client.delete(f"/api/stalls/{sid}", headers=auth(token)).status_code == 200
    assert client.get(f"/api/stalls/{sid}").status_code == 404


def test_cannot_touch_another_shop_stall(client):
    t1 = register_business(client, biz_no=make_biz_no("100000001"), shop="A상점").json()["token"]
    t2 = register_business(client, biz_no=make_biz_no("200000002"), shop="B상점").json()["token"]
    sid = client.post(
        "/api/stalls",
        headers=auth(t1),
        json={"shout": "A 상점 좌판", "url": "https://smartstore.naver.com/a/products/1"},
    ).json()["stall"]["id"]
    assert client.patch(
        f"/api/stalls/{sid}", headers=auth(t2),
        json={"shout": "가로채기", "url": "https://smartstore.naver.com/a/products/1"},
    ).status_code == 403
    assert client.delete(f"/api/stalls/{sid}", headers=auth(t2)).status_code == 403


def test_search_and_sort_and_click(client):
    token = register_business(client, shop="검색상점").json()["token"]
    s1 = client.post("/api/stalls", headers=auth(token),
                     json={"shout": "겨울 방한 귀마개", "url": "https://smartstore.naver.com/s/products/1"}).json()["stall"]["id"]
    client.post("/api/stalls", headers=auth(token),
                json={"shout": "여름 캠핑 의자", "url": "https://smartstore.naver.com/s/products/2"})

    found = client.get("/api/stalls", params={"q": "귀마개"}).json()
    assert found["total"] == 1 and found["items"][0]["id"] == s1

    by_shop = client.get("/api/stalls", params={"q": "검색상점"}).json()
    assert by_shop["total"] == 2

    for _ in range(3):
        assert client.post(f"/api/stalls/{s1}/click").status_code == 200
    hot = client.get("/api/stalls", params={"sort": "hot"}).json()["items"]
    assert hot[0]["id"] == s1 and hot[0]["clicks"] == 3


def test_max_stalls_per_user(client, monkeypatch):
    import server

    monkeypatch.setattr(server, "MAX_STALLS_PER_USER", 2)
    token = register_business(client).json()["token"]
    for i in range(2):
        assert client.post("/api/stalls", headers=auth(token),
                           json={"shout": f"상품 {i}", "url": f"https://smartstore.naver.com/m/products/{i}"}).status_code == 200
    over = client.post("/api/stalls", headers=auth(token),
                       json={"shout": "초과 상품", "url": "https://smartstore.naver.com/m/products/9"})
    assert over.status_code == 409


# ────────────────────────── 허용 도메인 화이트리스트 ──────────────────────────
@pytest.mark.parametrize(
    "url",
    [
        "https://smartstore.naver.com/rubycherrypapa/products/13895626283",
        "https://m.smartstore.naver.com/shop/products/1",        # 서브도메인
        "https://brand.naver.com/abc",
        "https://www.coupang.com/vp/products/123",
        "https://link.coupang.com/re/AFF",
        "https://www.11st.co.kr/products/1",
        "https://gmarket.co.kr/item/1",
        "https://www.auction.co.kr/x",
        "https://www.ssg.com/item/1",
        "https://www.idus.com/v2/product/1",
        "https://gift.kakao.com/product/1",
        "https://naver.me/abcdEF",
    ],
)
def test_whitelisted_domains_allowed(client, url):
    token = register_business(client).json()["token"]
    r = client.post("/api/stalls", headers=auth(token), json={"shout": "허용 도메인 확인", "url": url})
    assert r.status_code == 200, f"{url} -> {r.status_code} {r.text}"


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example.com/shop",
        "https://bit.ly/abc123",
        "http://192.168.0.10/admin",
        "javascript:alert(1)",
        "data:text/html;base64,PHNjcmlwdD4=",
        "https://smartstore.naver.com.evil.com/x",  # 접미사 위장
        "ftp://smartstore.naver.com/x",
        "https://rubycherrypapa.github.io/jampan-market/",
    ],
)
def test_non_whitelisted_domains_blocked(client, url):
    token = register_business(client).json()["token"]
    r = client.post("/api/stalls", headers=auth(token), json={"shout": "차단 도메인 확인", "url": url})
    assert r.status_code == 400, f"{url} -> {r.status_code} {r.text}"


def test_update_also_enforces_whitelist(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "정상 링크", "url": "https://smartstore.naver.com/u/products/1"}).json()["stall"]["id"]
    r = client.patch(f"/api/stalls/{sid}", headers=auth(token),
                     json={"shout": "바꿔치기", "url": "https://phishing.example.com/login"})
    assert r.status_code == 400


# ────────────────────────── 신고 / 자동 숨김 ──────────────────────────
def _report(client, sid, reason="scam", ip="1.1.1.1", token=None, detail=None):
    headers = {"x-forwarded-for": ip}
    if token:
        headers.update(auth(token))
    return client.post(f"/api/stalls/{sid}/report", headers=headers,
                       json={"reason": reason, "detail": detail})


def test_report_requires_valid_reason(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "신고 대상", "url": "https://smartstore.naver.com/r/products/1"}).json()["stall"]["id"]
    bad = client.post(f"/api/stalls/{sid}/report", json={"reason": "hack"}, headers={"x-forwarded-for": "9.9.9.9"})
    assert bad.status_code == 422 or bad.status_code == 400
    assert client.post("/api/stalls/99999/report", json={"reason": "spam"},
                       headers={"x-forwarded-for": "9.9.9.8"}).status_code == 404


def test_three_reports_auto_hide(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "신고 3회 대상", "url": "https://smartstore.naver.com/r/products/2"}).json()["stall"]["id"]

    first = _report(client, sid, ip="2.2.2.2")
    assert first.status_code == 200
    assert first.json()["reports"] == 1 and first.json()["hidden"] is False
    # 같은 IP 가 또 신고하면 막힌다
    assert _report(client, sid, ip="2.2.2.2").status_code == 409
    # 1건일 때는 경고 표시용 카운트만 남고 목록에는 보인다
    assert client.get("/api/stalls").json()["items"][0]["report_count"] == 1

    _report(client, sid, ip="3.3.3.3")
    third = _report(client, sid, ip="4.4.4.4")
    assert third.status_code == 200
    assert third.json()["hidden"] is True
    assert "숨김" in third.json()["message"]

    # 공개 목록/상세에서 사라진다
    assert client.get("/api/stalls").json()["total"] == 0
    assert client.get(f"/api/stalls/{sid}").status_code == 404
    # 사장님은 자기 좌판 목록에서 숨김 상태로 볼 수 있다
    mine = client.get("/api/me/stalls", headers=auth(token)).json()["items"]
    assert mine[0]["hidden"] is True and mine[0]["report_count"] == 3


def test_owner_cannot_report_own_stall(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "내 좌판", "url": "https://smartstore.naver.com/r/products/3"}).json()["stall"]["id"]
    assert _report(client, sid, ip="5.5.5.5", token=token).status_code == 400


def test_owner_edit_clears_reports_and_unhides(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "신고 후 수정", "url": "https://smartstore.naver.com/r/products/4"}).json()["stall"]["id"]
    for ip in ("6.6.6.1", "6.6.6.2", "6.6.6.3"):
        _report(client, sid, ip=ip)
    assert client.get("/api/stalls").json()["total"] == 0
    fixed = client.patch(f"/api/stalls/{sid}", headers=auth(token),
                         json={"shout": "문제 수정 완료", "url": "https://smartstore.naver.com/r/products/4"})
    assert fixed.status_code == 200
    assert client.get("/api/stalls").json()["total"] == 1


def test_report_rate_limit(client):
    token = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(token),
                      json={"shout": "도배 신고", "url": "https://smartstore.naver.com/r/products/5"}).json()["stall"]["id"]
    codes = [_report(client, sid, ip="7.7.7.7").status_code for _ in range(3)]
    assert codes[0] == 200
    assert all(c in (409, 429) for c in codes[1:])


# ────────────────────────── 관리자 ──────────────────────────
ADMIN = {"X-Admin-Pin": "9999"}


def test_admin_requires_pin(client):
    assert client.get("/api/admin/reports").status_code == 401
    assert client.get("/api/admin/reports", headers={"X-Admin-Pin": "0000"}).status_code == 401
    assert client.get("/api/admin/reports", headers=ADMIN).status_code == 200


def test_admin_sees_reports_and_can_delete_any_stall(client):
    owner = register_business(client, shop="신고당한상점").json()["token"]
    sid = client.post("/api/stalls", headers=auth(owner),
                      json={"shout": "사기 의심 좌판", "url": "https://smartstore.naver.com/a/products/9"}).json()["stall"]["id"]
    _report(client, sid, reason="scam", ip="8.8.8.1", detail="입금 후 연락 두절")
    _report(client, sid, reason="spam", ip="8.8.8.2")

    reports = client.get("/api/admin/reports", headers=ADMIN).json()["items"]
    assert len(reports) == 2
    assert {r["reason"] for r in reports} == {"scam", "spam"}
    assert reports[1]["stall"]["id"] == sid
    assert reports[1]["stall"]["shop"] == "신고당한상점"

    assert client.delete(f"/api/admin/stalls/{sid}", headers={"X-Admin-Pin": "1111"}).status_code == 401
    deleted = client.delete(f"/api/admin/stalls/{sid}", headers=ADMIN)
    assert deleted.status_code == 200
    assert client.get(f"/api/stalls/{sid}").status_code == 404
    assert client.get("/api/admin/reports?status=open", headers=ADMIN).json()["items"] == []


def test_admin_can_restore_hidden_stall(client):
    owner = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(owner),
                      json={"shout": "복구 대상", "url": "https://smartstore.naver.com/a/products/10"}).json()["stall"]["id"]
    for ip in ("8.8.8.3", "8.8.8.4", "8.8.8.5"):
        _report(client, sid, ip=ip)
    assert client.get("/api/stalls").json()["total"] == 0
    restored = client.post(f"/api/admin/stalls/{sid}/restore", headers=ADMIN)
    assert restored.status_code == 200
    assert client.get("/api/stalls").json()["total"] == 1
    hidden = client.get("/api/admin/stalls?status=hidden", headers=ADMIN).json()
    assert hidden["items"] == []


def test_admin_lists_hidden_stalls(client):
    owner = register_business(client).json()["token"]
    sid = client.post("/api/stalls", headers=auth(owner),
                      json={"shout": "숨김 목록 대상", "url": "https://smartstore.naver.com/a/products/11"}).json()["stall"]["id"]
    for ip in ("8.8.8.6", "8.8.8.7", "8.8.8.8"):
        _report(client, sid, ip=ip)
    hidden = client.get("/api/admin/stalls?status=hidden", headers=ADMIN).json()
    assert [s["id"] for s in hidden["items"]] == [sid]


def test_admin_disabled_when_pin_not_configured(client, monkeypatch):
    import server

    monkeypatch.setattr(server, "ADMIN_PIN", "")
    assert client.get("/api/admin/reports", headers=ADMIN).status_code == 503


# ────────────────────────── CORS ──────────────────────────
def test_cors_allows_github_pages_origin(client):
    r = client.options(
        "/api/stalls",
        headers={
            "Origin": "https://rubycherrypapa.github.io",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "https://rubycherrypapa.github.io"

    evil = client.options(
        "/api/stalls",
        headers={"Origin": "https://evil.example.com", "Access-Control-Request-Method": "POST"},
    )
    assert evil.headers.get("access-control-allow-origin") in (None, "https://rubycherrypapa.github.io")
    assert evil.headers.get("access-control-allow-origin") != "https://evil.example.com"
