"""설치된 서버가 실제로 응답하는지 확인하는 스모크 테스트.

    python smoke_http.py                       # 기본 http://127.0.0.1:8001
    python smoke_http.py https://129-203-181-176.sslip.io/market-api

가입·좌판 등록 같은 쓰기 동작은 하지 않고, 읽기만 확인합니다.
"""
from __future__ import annotations

import json
import sys
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8001").rstrip("/")
CHECKS = 0
FAILED = []


def get(path):
    global CHECKS
    CHECKS += 1
    url = BASE + path
    with urllib.request.urlopen(url, timeout=10) as resp:
        body = resp.read().decode("utf-8")
        return resp.status, json.loads(body) if body.strip().startswith("{") else body


def check(name, cond, extra=""):
    print(("  ✔ " if cond else "  ✘ ") + name + ("" if cond else f"   {extra}"))
    if not cond:
        FAILED.append(name)


def main() -> int:
    print(f"대상: {BASE}")
    try:
        status, health = get("/health")
        check("GET /health 200", status == 200)
        check("ok=true", health.get("ok") is True, health)
        check("버전", bool(health.get("version")), health)
    except Exception as exc:
        print(f"  ✘ 서버에 연결하지 못했습니다: {exc}")
        return 1

    status, meta = get("/api/meta")
    check("GET /api/meta", status == 200 and "categories" in meta)
    check("허용 도메인 목록", "smartstore.naver.com" in meta.get("allowed_domains", []))
    check("신고 자동숨김 기준", meta.get("report_hide_threshold", 0) >= 1)

    status, stalls = get("/api/stalls")
    check("GET /api/stalls", status == 200 and "items" in stalls)
    print(f"    좌판 {stalls.get('total', 0)}개")

    if stalls.get("items"):
        first = stalls["items"][0]
        check("좌판 링크 http(s)", str(first.get("url", "")).startswith(("http://", "https://")))
        check("좌판 카드 필드", all(k in first for k in ("shop", "category_label", "shout", "platform")))

    status, stats = get("/api/stats")
    check("GET /api/stats", status == 200 and "stalls" in stats)

    print()
    if FAILED:
        print(f"실패 {len(FAILED)}건 / 확인 {CHECKS}건: {', '.join(FAILED)}")
        return 1
    print(f"전체 통과 ✔ ({CHECKS}건)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
