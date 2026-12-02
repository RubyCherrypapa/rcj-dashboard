"""pytest 없이도 핵심 흐름을 확인하는 간단 실행기.

    cd server
    python tests/run_tests.py

pytest 가 설치돼 있으면 전체 테스트(52개)를 그대로 돌리고,
없으면 내장 점검(가입 → 좌판 등록 → 필터 → 신고 → 관리자)을 실행합니다.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
SERVER_DIR = HERE.parent
sys.path.insert(0, str(SERVER_DIR))
sys.path.insert(0, str(HERE))


def run_pytest() -> int:
    import pytest

    return pytest.main([str(HERE), "-q"])


def run_builtin() -> int:
    tmp = tempfile.mkdtemp()
    os.environ["JAMPAN_DB"] = os.path.join(tmp, "jampan.db")
    os.environ["ADMIN_PIN"] = "9999"
    os.environ["JAMPAN_SEED"] = "0"

    import server
    from fastapi.testclient import TestClient

    def make_biz_no(seed9: str = "123456789") -> str:
        b = (seed9 + "000000000")[:9]
        w = [1, 3, 7, 1, 3, 7, 1, 3, 5]
        total = sum(int(b[i]) * w[i] for i in range(9)) + (int(b[8]) * 5) // 10
        return b + str((10 - total % 10) % 10)

    def auth(token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    fails = []

    def check(name, cond, extra=""):
        print(("  ✔ " if cond else "  ✘ ") + name + (f"  {extra}" if extra and not cond else ""))
        if not cond:
            fails.append(name)

    with TestClient(server.app) as c:
        print("[기본]")
        check("health", c.get("/health").json().get("ok") is True)
        check("meta", "camping" in [x["id"] for x in c.get("/api/meta").json()["categories"]])

        print("[사업자 가입/로그인]")
        biz = make_biz_no("123456789")
        r = c.post("/api/auth/register", json={"kind": "business", "shop_name": "테스트상점", "biz_no": biz, "password": "secret12"})
        check("사업자 가입", r.status_code == 200, r.text)
        token = r.json()["token"]
        check("사업자 로그인", c.post("/api/auth/login", json={"kind": "business", "biz_no": biz, "password": "secret12"}).status_code == 200)
        check("잘못된 비밀번호 401", c.post("/api/auth/login", json={"kind": "business", "biz_no": biz, "password": "nope"}).status_code == 401)

        print("[개인 가입]")
        p = c.post("/api/auth/register", json={"kind": "personal", "phone": "010-1234-5678", "password": "secret12"})
        check("개인 가입", p.status_code == 200, p.text)
        check("개인은 좌판 등록 불가", c.post("/api/stalls", headers=auth(p.json()["token"]),
              json={"shout": "손님", "url": "https://smartstore.naver.com/a/1"}).status_code == 403)

        print("[좌판 등록·조회·수정·삭제]")
        r = c.post("/api/stalls", headers=auth(token),
                   json={"shout": "겨울 캠핑 화로대 특가", "url": "https://smartstore.naver.com/abc/products/1"})
        check("좌판 등록", r.status_code == 200, r.text)
        sid = r.json()["stall"]["id"]
        check("자동 카테고리(camping)", r.json()["stall"]["category"] == "camping", r.text)
        check("카테고리 필터", c.get("/api/stalls?category=camping").json()["total"] == 1)
        check("검색", c.get("/api/stalls?q=화로대").json()["total"] == 1)
        check("수정", c.patch(f"/api/stalls/{sid}", headers=auth(token),
              json={"category": "craft", "shout": "수정된 문구", "url": "https://smartstore.naver.com/abc/products/1"}).status_code == 200)
        check("삭제", c.delete(f"/api/stalls/{sid}", headers=auth(token)).status_code == 200)

        print("[허용 도메인]")
        bad = c.post("/api/stalls", headers=auth(token), json={"shout": "피싱", "url": "https://phishing.example.com/login"})
        check("화이트리스트 밖 차단", bad.status_code == 400, bad.text)
        js = c.post("/api/stalls", headers=auth(token), json={"shout": "스크립트", "url": "javascript:alert(1)"})
        check("javascript: 차단", js.status_code == 400)

        print("[신고 → 자동 숨김]")
        sid = c.post("/api/stalls", headers=auth(token),
                     json={"shout": "신고 대상 좌판", "url": "https://smartstore.naver.com/abc/products/2"}).json()["stall"]["id"]
        codes = [c.post(f"/api/stalls/{sid}/report", headers={"x-forwarded-for": ip}, json={"reason": "scam"}).status_code
                 for ip in ("1.1.1.1", "2.2.2.2", "3.3.3.3")]
        check("신고 3건 접수", codes == [200, 200, 200], str(codes))
        check("자동 숨김", c.get("/api/stalls").json()["total"] == 0)

        print("[관리자]")
        h = {"X-Admin-Pin": "9999"}
        check("PIN 없으면 401", c.get("/api/admin/reports").status_code == 401)
        check("신고 목록", len(c.get("/api/admin/reports", headers=h).json()["items"]) == 3)
        check("강제 삭제", c.delete(f"/api/admin/stalls/{sid}", headers=h).status_code == 200)
        check("삭제 확인", c.get(f"/api/stalls/{sid}").status_code == 404)

    print()
    if fails:
        print(f"실패 {len(fails)}건: {', '.join(fails)}")
        return 1
    print("전체 통과 ✔")
    return 0


if __name__ == "__main__":
    try:
        import pytest  # noqa: F401

        sys.exit(run_pytest())
    except ImportError:
        sys.exit(run_builtin())
