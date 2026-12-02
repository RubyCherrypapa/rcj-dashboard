#!/usr/bin/env python3
"""기존 Caddyfile 을 건드리지 않고 /market-api/* 경로만 안전하게 덧붙입니다.

  · 이미 있으면 아무것도 하지 않습니다(--check 로 확인).
  · 기존 사이트 블록 안에 handle_path 를 넣습니다. (다른 경로 · 루트 프록시는 그대로)
  · 사이트 블록이 없으면 새 블록을 파일 끝에 추가합니다.
  · 바꾸기 전에 Caddyfile 을 백업하고, 쓰기 후 caddy validate 로 검사합니다.
  · 검사에 실패하면 원본을 되돌리고 0 이 아닌 코드로 끝납니다.

사용:
  python3 caddy_add_market_api.py --caddyfile /etc/caddy/Caddyfile \\
      --domain 129-203-181-176.sslip.io --upstream 127.0.0.1:8001 [--dry-run|--check]
"""
from __future__ import annotations

import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys

PATH_TOKEN = "/market-api/*"
BLOCK_TEMPLATE = [
    "handle_path /market-api/* {",
    "reverse_proxy {upstream}",
    "}",
]


def read_text(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def find_site_block(lines, domain: str):
    """도메인 사이트 블록의 시작 줄 번호를 찾습니다."""
    for idx, raw in enumerate(lines):
        line = raw.split("#", 1)[0].strip()
        if not line.endswith("{"):
            continue
        header = line[:-1].strip()
        if not header:
            continue  # 전역 옵션 블록 `{`
        hosts = [h.strip() for h in header.split(",")]
        for h in hosts:
            h = re.sub(r"^https?://", "", h)
            h = h.split("/")[0].strip()
            if h == domain:
                return idx
    return None


def already_configured(text: str) -> bool:
    return PATH_TOKEN in text


def build_insert(upstream: str, indent: str):
    return [
        indent + "handle_path /market-api/* {",
        indent + indent + "reverse_proxy " + upstream,
        indent + "}",
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--caddyfile", required=True)
    ap.add_argument("--domain", required=True)
    ap.add_argument("--upstream", default="127.0.0.1:8001")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--check", action="store_true", help="이미 설정돼 있으면 exit 0")
    ap.add_argument("--caddy-bin", default="")
    args = ap.parse_args()

    path = args.caddyfile
    if not os.path.exists(path):
        print(f"[caddy] Caddyfile 이 없습니다: {path}", file=sys.stderr)
        return 2

    text = read_text(path)
    if already_configured(text):
        if args.check:
            print("[caddy] 이미 /market-api/* 설정이 있습니다.")
            return 0
        print("[caddy] 이미 /market-api/* 설정이 있어 그대로 둡니다.")
        return 0

    lines = text.splitlines()
    start = find_site_block(lines, args.domain)

    if start is None:
        block = ["", f"https://{args.domain} {{"] + build_insert(args.upstream, "\t") + ["}", ""]
        new_lines = lines + block
        mode = "새 사이트 블록 추가"
    else:
        # 블록 안쪽 들여쓰기를 기존 스타일에 맞춥니다 (탭 우선).
        body_indent = "\t"
        for probe in lines[start + 1:start + 6]:
            if probe.strip():
                body_indent = probe[: len(probe) - len(probe.lstrip())] or "\t"
                break
        insert = build_insert(args.upstream, body_indent)
        new_lines = lines[: start + 1] + insert + lines[start + 1:]
        mode = f"기존 사이트 블록({lines[start].strip()}) 안에 추가"

    new_text = "\n".join(new_lines)
    if not new_text.endswith("\n"):
        new_text += "\n"

    if args.dry_run:
        print(f"[caddy] ({mode}) 적용 예정 내용:\n")
        for line in new_text.splitlines():
            print("   " + line)
        return 0

    stamp = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
    backup = f"{path}.bak.jampan.{stamp}"
    shutil.copy2(path, backup)
    print(f"[caddy] 백업: {backup}")

    with open(path, "w", encoding="utf-8") as fh:
        fh.write(new_text)
    print(f"[caddy] {mode} 완료")

    caddy_bin = args.caddy_bin or shutil.which("caddy") or ""
    if not caddy_bin:
        print("[caddy] caddy 실행 파일을 찾지 못해 문법 검사를 건너뜁니다.", file=sys.stderr)
        return 0

    proc = subprocess.run(
        [caddy_bin, "validate", "--config", path, "--adapter", "caddyfile"],
        capture_output=True, text=True,
    )
    if proc.returncode != 0:
        shutil.copy2(backup, path)
        print("[caddy] ✘ Caddyfile 검사 실패 — 원본으로 되돌렸습니다.", file=sys.stderr)
        print(proc.stderr.strip() or proc.stdout.strip(), file=sys.stderr)
        return 3
    print("[caddy] ✔ caddy validate 통과")
    return 0


if __name__ == "__main__":
    sys.exit(main())
