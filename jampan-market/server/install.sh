#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# 좌판장터(jampan-market) API 원클릭 설치
#
#   한 줄 설치:
#   curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/jampan-market/main/server/install.sh | sudo bash
#
# 이 스크립트가 하는 일
#   1. 파이썬 가상환경 + 좌판장터 API 설치 (/opt/jampan-api)
#   2. systemd 서비스 등록 (127.0.0.1:8001, 재부팅해도 자동 실행)
#   3. 기존 Caddyfile 의 사이트 블록 안에 /market-api/* 프록시만 덧붙임
#      · 기존 /opt/rcj-api · rcj-api.service · 루트(/) 경로는 절대 건드리지 않습니다.
#      · 수정 전 백업 + caddy validate + 실패 시 자동 원복 + reload
#   4. https://<도메인>/market-api/health 로 동작 확인
#
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

APP_NAME="jampan-api"
APP_DIR="${JAMPAN_APP_DIR:-/opt/jampan-api}"
APP_USER="${JAMPAN_APP_USER:-jampan}"
SERVICE="${JAMPAN_SERVICE_FILE:-/etc/systemd/system/jampan-api.service}"
CADDYFILE="${JAMPAN_CADDYFILE:-/etc/caddy/Caddyfile}"
DOMAIN="${JAMPAN_DOMAIN:-129-203-181-176.sslip.io}"
PORT="${JAMPAN_PORT:-8001}"
SRC_BASE="${JAMPAN_SRC_BASE:-https://raw.githubusercontent.com/RubyCherrypapa/jampan-market/main/server}"
# 정식 저장소가 아직 없을 때를 대비한 예비 주소 (기존 현황판 저장소 하위 폴더)
SRC_FALLBACK="${JAMPAN_SRC_FALLBACK:-https://raw.githubusercontent.com/RubyCherrypapa/rcj-dashboard/main/jampan-market/server}"
SRC_BASES="$SRC_BASE $SRC_FALLBACK"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || echo "")"
NONINTERACTIVE="${JAMPAN_NONINTERACTIVE:-0}"

C_OK=$'\033[32m'; C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_B=$'\033[1m'; C_0=$'\033[0m'
step() { printf '\n%s▶ %s%s\n' "$C_B" "$*" "$C_0"; }
ok()   { printf '%s✔%s %s\n' "$C_OK" "$C_0" "$*"; }
warn() { printf '%s!%s %s\n' "$C_WARN" "$C_0" "$*"; }
die()  { printf '%s✘ %s%s\n' "$C_ERR" "$*" "$C_0" >&2; exit 1; }

# ── 사전 확인 ──
[ "$(id -u)" = "0" ] || die "sudo 로 실행해 주세요:  sudo bash $0"

command -v systemctl >/dev/null 2>&1 || die "systemd 가 없는 환경입니다. (Oracle Linux / Ubuntu 서버에서 실행해 주세요)"

if ss -ltn 2>/dev/null | grep -q ":${PORT} " ; then
  warn "${PORT} 포트를 이미 다른 프로그램이 쓰고 있습니다."
  warn "기존 서비스를 건드리지 않기 위해 여기서 멈춥니다. JAMPAN_PORT=8002 로 다시 실행할 수 있습니다."
  exit 1
fi

# ── 입력 받기 ──
ask() { # $1=질문 $2=기본값 $3=숨김(1)
  local q="$1" def="${2:-}" secret="${3:-0}" answer=""
  if [ "$NONINTERACTIVE" != "1" ] && [ -r /dev/tty ]; then
    if [ "$secret" = "1" ]; then
      printf '%s' "$q" > /dev/tty; IFS= read -rs answer < /dev/tty || true; printf '\n' > /dev/tty
    else
      printf '%s' "$q" > /dev/tty; IFS= read -r answer < /dev/tty || true
    fi
  fi
  [ -n "$answer" ] || answer="$def"
  printf '%s' "$answer"
}

gen_pin() { head -c 32 /dev/urandom | tr -dc '1-9' | head -c 6; }

EXISTING_ENV="$APP_DIR/.env"
EX_PIN=""; EX_NTS=""; EX_CORS=""
if [ -f "$EXISTING_ENV" ]; then
  EX_PIN="$(grep -E '^ADMIN_PIN=' "$EXISTING_ENV" | head -n1 | cut -d= -f2- || true)"
  EX_NTS="$(grep -E '^NTS_API_KEY=' "$EXISTING_ENV" | head -n1 | cut -d= -f2- || true)"
  EX_CORS="$(grep -E '^JAMPAN_CORS_ORIGINS=' "$EXISTING_ENV" | head -n1 | cut -d= -f2- || true)"
fi
[ -n "$EX_PIN" ] || EX_PIN="$(gen_pin)"

ADMIN_PIN_IN="$(ask "관리자 PIN (신고 확인·좌판 삭제) [${EX_PIN}]: " "$EX_PIN")"
ADMIN_PIN_IN="${ADMIN_PIN_IN:-$EX_PIN}"
NTS_KEY_IN="$(ask "국세청 사업자 상태조회 API 키 (없으면 엔터, 나중에 .env 에 추가 가능): " "$EX_NTS" 1)"
CORS_IN="${EX_CORS:-https://rubycherrypapa.github.io}"

# ── OS 확인 ──
step "서버 환경 확인"
OS_ID="unknown"; OS_LIKE=""
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_ID="${ID:-unknown}"; OS_LIKE="${ID_LIKE:-}"
fi
ARCH="$(uname -m)"
printf '  OS: %s (%s) · %s\n' "$OS_ID" "$OS_LIKE" "$ARCH"

PKG=""
if command -v apt-get >/dev/null 2>&1; then PKG=apt
elif command -v dnf >/dev/null 2>&1; then PKG=dnf
elif command -v yum >/dev/null 2>&1; then PKG=yum
fi
[ -n "$PKG" ] || die "지원하지 않는 리눅스입니다. Ubuntu 또는 Oracle Linux 에서 실행해 주세요."
ok "패키지 관리자: $PKG"

# ── 기본 패키지 (이미 있으면 건너뜀) ──
step "기본 패키지 확인 (python3, venv, curl)"
NEED=()
command -v curl >/dev/null 2>&1 || NEED+=("curl")
command -v python3 >/dev/null 2>&1 || NEED+=("python3")
if [ "${#NEED[@]}" -gt 0 ]; then
  if [ "$PKG" = "apt" ]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq || true
    apt-get install -y -qq "${NEED[@]}" python3-venv python3-pip ca-certificates || die "패키지 설치에 실패했습니다."
  else
    "$PKG" install -y -q "${NEED[@]}" python3-pip ca-certificates || die "패키지 설치에 실패했습니다."
  fi
fi
if ! python3 -c 'import venv' >/dev/null 2>&1; then
  if [ "$PKG" = "apt" ]; then
    export DEBIAN_FRONTEND=noninteractive
    apt-get install -y -qq python3-venv || die "python3-venv 설치에 실패했습니다."
  fi
fi
ok "python3 $(python3 -c 'import sys;print("%d.%d"%sys.version_info[:2])')"

# ── 서비스 계정 / 폴더 ──
step "서비스 계정 및 폴더 준비"
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --shell /usr/sbin/nologin "$APP_USER" 2>/dev/null || \
    useradd -r -s /sbin/nologin "$APP_USER" 2>/dev/null || true
fi
mkdir -p "$APP_DIR" "$APP_DIR/data"
ok "$APP_DIR"

# ── 코드 준비 ──
step "좌판장터 API 코드 준비"
fetch_file() {
  local name="$1" base
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/$name" ] && [ "$SCRIPT_DIR" != "$APP_DIR" ]; then
    cp "$SCRIPT_DIR/$name" "$APP_DIR/$name"; return 0
  fi
  [ -f "$APP_DIR/$name" ] && return 0
  for base in $SRC_BASES; do
    if curl -fsSL "$base/$name" -o "$APP_DIR/$name.tmp" 2>/dev/null; then
      mv "$APP_DIR/$name.tmp" "$APP_DIR/$name"
      return 0
    fi
    rm -f "$APP_DIR/$name.tmp"
  done
  return 1
}
fetch_file server.py || die "server.py 를 내려받지 못했습니다: $SRC_BASE/server.py"
fetch_file requirements.txt || die "requirements.txt 를 내려받지 못했습니다."
fetch_file caddy_add_market_api.py || die "caddy_add_market_api.py 를 내려받지 못했습니다."
ok "server.py ($(wc -c < "$APP_DIR/server.py" | tr -d ' ') bytes)"

# ── 가상환경 ──
step "파이썬 패키지 설치 (가상환경)"
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/.venv" || die "가상환경 생성 실패. python3-venv 패키지를 확인해 주세요."
fi
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt" || die "파이썬 패키지 설치에 실패했습니다."
ok "fastapi · uvicorn 설치 완료"

# ── .env ──
step "설정 파일 (.env)"
umask 077
cat > "$EXISTING_ENV" <<ENVEOF
# 좌판장터 API — install.sh 가 생성 (수정 후: sudo systemctl restart jampan-api)
JAMPAN_DB=$APP_DIR/data/jampan.db
ADMIN_PIN=$ADMIN_PIN_IN
NTS_API_KEY=$NTS_KEY_IN
JAMPAN_CORS_ORIGINS=$CORS_IN
JAMPAN_SEED=1
REPORT_HIDE_THRESHOLD=3
MAX_STALLS_PER_USER=30
ENVEOF
chmod 600 "$EXISTING_ENV"
umask 022
ok "$EXISTING_ENV (권한 600)"

# ── systemd ──
step "systemd 서비스 등록 ($APP_NAME · 127.0.0.1:$PORT)"
cat > "$SERVICE" <<UNIT
[Unit]
Description=좌판장터 API (jampan-market)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/uvicorn server:app --host 127.0.0.1 --port $PORT --proxy-headers
Restart=always
RestartSec=3
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full
ProtectHome=true
ReadWritePaths=$APP_DIR/data

[Install]
WantedBy=multi-user.target
UNIT
chown -R "$APP_USER":"$APP_USER" "$APP_DIR/data"
chown "$APP_USER":"$APP_USER" "$EXISTING_ENV"
chown -R root:root "$APP_DIR/.venv" 2>/dev/null || true
systemctl daemon-reload
systemctl enable "$APP_NAME" >/dev/null 2>&1 || true
systemctl restart "$APP_NAME"
ok "$APP_NAME.service 실행"

step "서비스 응답 확인 (127.0.0.1:$PORT)"
UP=0
for i in $(seq 1 25); do
  if curl -fsS --max-time 2 "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then UP=1; break; fi
  sleep 1
done
if [ "$UP" != "1" ]; then
  journalctl -u "$APP_NAME" -n 30 --no-pager || true
  die "좌판장터 API 가 응답하지 않습니다. 위 로그를 확인해 주세요."
fi
ok "API 정상 응답: $(curl -fsS --max-time 3 "http://127.0.0.1:$PORT/health")"

# ── Caddy (기존 설정 보존) ──
step "Caddy 에 /market-api/* 경로 추가 (기존 설정 보존)"
if [ ! -f "$CADDYFILE" ]; then
  warn "$CADDYFILE 이 없습니다. Caddy 가 설치되어 있는지 확인해 주세요."
  die "Caddyfile 을 찾지 못했습니다. (JAMPAN_CADDYFILE 로 지정할 수 있습니다)"
fi
CADDY_BIN="$(command -v caddy || true)"
[ -n "$CADDY_BIN" ] || die "caddy 실행 파일을 찾지 못했습니다."

cp "$CADDYFILE" "${CADDYFILE}.bak.jampan.before-edit" 2>/dev/null || true
"$APP_DIR/.venv/bin/python" "$APP_DIR/caddy_add_market_api.py" \
  --caddyfile "$CADDYFILE" --domain "$DOMAIN" --upstream "127.0.0.1:$PORT" --caddy-bin "$CADDY_BIN" \
  || die "Caddyfile 수정에 실패했습니다. (원본은 그대로입니다)"
ok "Caddyfile 확인 완료"

if systemctl list-unit-files 2>/dev/null | grep -q '^caddy.service'; then
  systemctl reload caddy 2>/dev/null || systemctl restart caddy 2>/dev/null || \
    warn "Caddy 재적용에 실패했습니다. 'sudo systemctl status caddy' 로 확인해 주세요."
  ok "Caddy 재적용"
else
  warn "caddy.service 를 찾지 못했습니다. Caddy 를 직접 재시작해 주세요."
fi

# ── 외부 주소 확인 ──
step "외부 주소 확인 (https://$DOMAIN/market-api/health)"
EXT=0
for i in $(seq 1 12); do
  if curl -fsS --max-time 5 "https://$DOMAIN/market-api/health" >/dev/null 2>&1; then EXT=1; break; fi
  sleep 2
done
if [ "$EXT" = "1" ]; then
  ok "외부 접속 정상: $(curl -fsS --max-time 5 "https://$DOMAIN/market-api/health")"
else
  warn "외부 주소로 아직 응답이 없습니다. (인증서 발급에 1~2분 걸릴 수 있습니다)"
  warn "확인: curl https://$DOMAIN/market-api/health"
  warn "안 되면: sudo systemctl status caddy · sudo journalctl -u jampan-api -n 30"
fi

printf '\n%s━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━%s\n' "$C_B" "$C_0"
printf '%s좌판장터 서버 설치 완료!%s\n' "$C_B" "$C_0"
printf '  · API 주소      : %shttps://%s/market-api%s\n' "$C_B" "$DOMAIN" "$C_0"
printf '  · 사이트(화면)  : %shttps://rubycherrypapa.github.io/jampan-market/%s\n' "$C_B" "$C_0"
printf '  · 관리자 PIN    : %s%s%s  (footer 의 "관리자" 버튼에서 사용)\n' "$C_B" "$ADMIN_PIN_IN" "$C_0"
printf '  · 서비스 상태   : sudo systemctl status %s\n' "$APP_NAME"
printf '  · 로그          : sudo journalctl -u %s -f\n' "$APP_NAME"
printf '  · 데이터(회원·좌판): %s/data/jampan.db\n' "$APP_DIR"
printf '  · PIN/키 변경   : sudo nano %s  →  sudo systemctl restart %s\n' "$EXISTING_ENV" "$APP_NAME"
printf '%s━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━%s\n\n' "$C_B" "$C_0"
printf '다음 할 일\n'
printf '  1) https://rubycherrypapa.github.io/jampan-market/ 를 폰에서 열어 확인\n'
printf '  2) 사업자로 가입 → 좌판 올리기 (스마트스토어 링크)\n'
printf '  3) 국세청 자동 검증을 켜려면 공공데이터포털에서 "국세청_사업자등록 상태조회" 활용신청 후\n'
printf '     위 .env 의 NTS_API_KEY 에 인증키를 넣고 재시작\n'
printf '  ※ 기존 RCJ 현황판 서버(rcj-api)를 다시 설치하면 Caddyfile 이 새로 만들어져\n'
printf '     /market-api 설정이 빠질 수 있습니다. 그때는 이 스크립트를 다시 실행하면 됩니다.\n'
