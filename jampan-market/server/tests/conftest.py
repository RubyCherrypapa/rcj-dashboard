"""pytest 공통 설정 — 테스트마다 임시 SQLite DB 를 새로 씁니다."""
from __future__ import annotations

import os
import pathlib
import sys

import pytest

SERVER_DIR = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SERVER_DIR))

# server.py 를 import 하기 전에 환경을 정합니다.
os.environ.setdefault("JAMPAN_DB", str(pathlib.Path(__file__).with_name("_bootstrap.db")))
os.environ["ADMIN_PIN"] = "9999"
os.environ["JAMPAN_SEED"] = "1"
os.environ["JAMPAN_CORS_ORIGINS"] = "https://rubycherrypapa.github.io"

import server  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402


def _fresh(tmp_path, seed: bool) -> TestClient:
    server.DB_PATH = str(tmp_path / f"jampan-{os.getpid()}-{id(object())}.db")
    server._rl_buckets.clear()
    old = server.SEED_ENABLED
    server.SEED_ENABLED = seed
    try:
        server.init_db()
        if seed:
            server.seed_if_empty()
        client = TestClient(server.app)
        client.__enter__()  # lifespan(startup) 이 이 안에서 돌기 때문에 flag 를 유지해야 합니다
    finally:
        server.SEED_ENABLED = old
    return client


@pytest.fixture()
def client(tmp_path):
    """빈 DB (시드 없음)."""
    c = _fresh(tmp_path, seed=False)
    yield c
    c.__exit__(None, None, None)


@pytest.fixture()
def seeded_client(tmp_path):
    """초기 시드가 들어간 DB."""
    c = _fresh(tmp_path, seed=True)
    yield c
    c.__exit__(None, None, None)


def make_biz_no(seed9: str = "123456789") -> str:
    """9자리로 체크섬이 맞는 사업자등록번호 10자리를 만듭니다."""
    b = (seed9 + "000000000")[:9]
    w = [1, 3, 7, 1, 3, 7, 1, 3, 5]
    total = sum(int(b[i]) * w[i] for i in range(9)) + (int(b[8]) * 5) // 10
    return b + str((10 - total % 10) % 10)


def register_business(client, biz_no=None, shop="테스트상점", pw="secret12"):
    biz_no = biz_no or make_biz_no()
    return client.post(
        "/api/auth/register",
        json={"kind": "business", "shop_name": shop, "biz_no": biz_no, "password": pw},
    )


def register_personal(client, phone="01012345678", pw="secret12", name=None):
    body = {"kind": "personal", "phone": phone, "password": pw}
    if name:
        body["shop_name"] = name
    return client.post("/api/auth/register", json=body)


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
