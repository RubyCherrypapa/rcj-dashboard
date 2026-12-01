#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
# RCJ 루체파파 — 네이버 커머스 API 중계 서버 원클릭 설치
#
#   curl -fsSL https://raw.githubusercontent.com/RubyCherrypapa/rcj-dashboard/main/server/install.sh -o install.sh
#   sudo bash install.sh
#
# 이 스크립트가 하는 일
#   1. 파이썬 가상환경 + 중계 서버 설치 (/opt/rcj-api)
#   2. Caddy 설치 → https://<DOMAIN> 자동 SSL 로 127.0.0.1:8000 프록시
#   3. OS 방화벽(80/443)과 Oracle iptables 규칙 열기
#   4. systemd 서비스 등록 (재부팅해도 자동 실행)
#   5. 네이버 Client ID / Secret 을 물어 .env 에 저장 (화면에 남기지 않음)
#
# 어떤 시크릿도 이 파일에 들어 있지 않습니다.
# ─────────────────────────────────────────────────────────────
set -Eeuo pipefail

APP_NAME="rcj-api"
APP_DIR="${RCJ_APP_DIR:-/opt/rcj-api}"
APP_USER="${RCJ_APP_USER:-rcj}"
SERVICE="${RCJ_SERVICE_FILE:-/etc/systemd/system/rcj-api.service}"
CADDYFILE="${RCJ_CADDYFILE:-/etc/caddy/Caddyfile}"
CADDY_LOG_DIR="${RCJ_CADDY_LOG_DIR:-/var/log/caddy}"
DEFAULT_DOMAIN="129-203-181-176.sslip.io"
DOMAIN="${RCJ_DOMAIN:-$DEFAULT_DOMAIN}"
SRC_BASE="${RCJ_SRC_BASE:-https://raw.githubusercontent.com/RubyCherrypapa/rcj-dashboard/main/server}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || echo "")"
NONINTERACTIVE="${RCJ_NONINTERACTIVE:-0}"

C_OK=$'\033[32m'; C_WARN=$'\033[33m'; C_ERR=$'\033[31m'; C_B=$'\033[1m'; C_0=$'\033[0m'
step() { printf '\n%s▶ %s%s\n' "$C_B" "$*" "$C_0"; }
ok()   { printf '%s✔%s %s\n' "$C_OK" "$C_0" "$*"; }
warn() { printf '%s!%s %s\n' "$C_WARN" "$C_0" "$*"; }
die()  { printf '%s✘ %s%s\n' "$C_ERR" "$*" "$C_0" >&2; exit 1; }

trap 'die "설치 중 오류가 발생했습니다. 위 메시지를 확인해 주세요."' ERR

if [ "${RCJ_TEST_MODE:-0}" != "1" ]; then
  [ "$(id -u)" = "0" ] || die "sudo 로 실행해 주세요:  sudo bash $0"
fi

# ── 입력 받기 (curl | bash 로 실행해도 터미널에서 읽도록 /dev/tty 사용) ──
ask() { # $1=질문 $2=기본값 $3= 숨김(1) 여부
  local q="$1" def="${2:-}" secret="${3:-0}" answer=""
  if [ -r /dev/tty ]; then
    if [ "$secret" = "1" ]; then
      printf '%s' "$q" > /dev/tty
      IFS= read -rs answer < /dev/tty || true
      printf '\n' > /dev/tty
    else
      printf '%s' "$q" > /dev/tty
      IFS= read -r answer < /dev/tty || true
    fi
  fi
  if [ -z "$answer" ]; then answer="$def"; fi
  printf '%s' "$answer"
}

# ── OS 판별 ──
step "서버 환경 확인"
OS_ID="unknown"; OS_LIKE=""
if [ -r /etc/os-release ]; then
  # shellcheck disable=SC1091
  . /etc/os-release
  OS_ID="${ID:-unknown}"; OS_LIKE="${ID_LIKE:-}"
fi
ARCH="$(uname -m)"
printf '  OS: %s (%s) · %s\n' "$OS_ID" "$OS_LIKE" "$ARCH"
case "$OS_ID $OS_LIKE" in
  *debian*|*ubuntu*) PKG="apt" ;;
  *rhel*|*fedora*|*centos*|*ol*|*oracle*) PKG="dnf" ;;
  *) PKG="" ;;
esac
if [ -z "$PKG" ]; then
  if command -v apt-get >/dev/null 2>&1; then PKG="apt"
  elif command -v dnf >/dev/null 2>&1; then PKG="dnf"
  elif command -v yum >/dev/null 2>&1; then PKG="yum"
  else die "지원하지 않는 리눅스입니다. Ubuntu 또는 Oracle Linux 에서 실행해 주세요."; fi
fi
ok "패키지 관리자: $PKG"

PKG_INSTALL=()
if [ "$PKG" = "apt" ]; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  PKG_INSTALL=(apt-get install -y -qq)
else
  PM="$PKG"
  PKG_INSTALL=("$PM" install -y -q)
  command -v dnf >/dev/null 2>&1 && PKG_INSTALL=(dnf install -y -q)
fi

# ── 기본 패키지 ──
step "기본 패키지 설치 (python3, venv, curl, ca-certificates)"
if [ "$PKG" = "apt" ]; then
  "${PKG_INSTALL[@]}" python3 python3-venv python3-pip curl ca-certificates openssl || \
    die "파이썬 패키지 설치에 실패했습니다."
else
  "${PKG_INSTALL[@]}" python3 python3-pip curl ca-certificates || die "파이썬 패키지 설치에 실패했습니다."
  if ! python3 -c 'import venv' >/dev/null 2>&1; then
    "${PKG_INSTALL[@]}" python3-libs || true
  fi
fi
PY_VER="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
ok "python3 $PY_VER"

# ── 앱 사용자/폴더 ──
step "서비스 계정 및 폴더 준비"
if ! id "$APP_USER" >/dev/null 2>&1; then
  useradd --system --create-home --shell /usr/sbin/nologin "$APP_USER" 2>/dev/null || \
    adduser -S -H -s /sbin/nologin "$APP_USER" 2>/dev/null || \
    useradd -r -s /sbin/nologin "$APP_USER"
fi
mkdir -p "$APP_DIR" "$APP_DIR/data" "$APP_DIR/data/cache"
ok "$APP_DIR"

# ── 서버 코드 내려받기 ──
step "중계 서버 코드 준비"
fetch_file() { # $1=파일명
  local name="$1"
  if [ -n "$SCRIPT_DIR" ] && [ -f "$SCRIPT_DIR/$name" ] && [ "$SCRIPT_DIR" != "$APP_DIR" ]; then
    cp "$SCRIPT_DIR/$name" "$APP_DIR/$name"; return 0
  fi
  [ -f "$APP_DIR/$name" ] && return 0
  # 저장소에서 폴더 이름이 server 가 아니어도 찾아갑니다.
  local base
  for base in "$SRC_BASE" "${SRC_BASE%/server}/rcj-api-server"; do
    if curl -fsSL "$base/$name" -o "$APP_DIR/$name" 2>/dev/null; then return 0; fi
  done
  return 1
}
fetch_file server.py || die "server.py 를 내려받지 못했습니다. 주소를 확인해 주세요: $SRC_BASE/server.py"
fetch_file requirements.txt || die "requirements.txt 를 내려받지 못했습니다."
[ -f "$APP_DIR/costs.json" ] || { [ -f "$SCRIPT_DIR/costs.example.json" ] && cp "$SCRIPT_DIR/costs.example.json" "$APP_DIR/data/costs.example.json" || true; }
ok "server.py $(wc -c < "$APP_DIR/server.py" | tr -d ' ') bytes"

# ── 파이썬 가상환경 ──
step "파이썬 패키지 설치 (가상환경)"
if [ ! -x "$APP_DIR/.venv/bin/python" ]; then
  python3 -m venv "$APP_DIR/.venv" || die "가상환경 생성 실패. python3-venv 패키지를 확인해 주세요."
fi
"$APP_DIR/.venv/bin/pip" install -q --upgrade pip
"$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt" || die "파이썬 패키지 설치에 실패했습니다."
ok "fastapi · uvicorn · httpx · bcrypt"

# ── Caddy ──
step "Caddy(HTTPS 자동 SSL) 설치"
install_caddy_apt() {
  "$PKG_INSTALL" debian-keyring debian-archive-keyring apt-transport-https gnupg || true
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' \
    | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' \
    > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update -qq
  apt-get install -y -qq caddy
}
install_caddy_dnf() {
  if command -v dnf >/dev/null 2>&1; then
    dnf install -y -q 'dnf-command(copr)' || true
    dnf copr enable -y "@caddy/caddy" && dnf install -y -q caddy
  else
    yum install -y -q epel-release || true
    yum install -y -q caddy
  fi
}
install_caddy_static() {
  warn "패키지 설치 실패 → 공식 바이너리로 설치합니다."
  local url="https://caddyserver.com/api/download?os=linux&arch=amd64"
  [ "$ARCH" = "aarch64" ] && url="https://caddyserver.com/api/download?os=linux&arch=arm64"
  curl -fsSL "$url" -o /usr/local/bin/caddy
  chmod +x /usr/local/bin/caddy
}

CADDY_BIN="$(command -v caddy || true)"
if [ -z "$CADDY_BIN" ]; then
  if [ "$PKG" = "apt" ]; then install_caddy_apt || install_caddy_static
  else install_caddy_dnf || install_caddy_static; fi
  CADDY_BIN="$(command -v caddy || echo /usr/local/bin/caddy)"
fi
[ -x "$CADDY_BIN" ] || die "Caddy 설치에 실패했습니다."
"$CADDY_BIN" version | head -n1

# ── Caddy 설정 ──
step "Caddy 설정 ($DOMAIN → 127.0.0.1:8000)"
mkdir -p "$(dirname "$CADDYFILE")"
if [ -f "$CADDYFILE" ] && ! grep -q "RCJ 루체파파" "$CADDYFILE"; then
  cp "$CADDYFILE" "$CADDYFILE.bak.$(date +%Y%m%d%H%M%S)"
  warn "기존 Caddyfile 을 백업했습니다."
fi
cat > "$CADDYFILE" <<CADDYEOF
# RCJ 루체파파 네이버 API 중계 — 자동 생성 (install.sh)
# 수정 후에는:  systemctl reload caddy
$DOMAIN {
	encode zstd gzip
	reverse_proxy 127.0.0.1:8000
	log {
		output file $CADDY_LOG_DIR/rcj-api.log
		format console
	}
}
CADDYEOF
mkdir -p "$CADDY_LOG_DIR"
chown -R caddy:caddy "$CADDY_LOG_DIR" 2>/dev/null || chown -R root:root "$CADDY_LOG_DIR"
ok "$CADDYFILE"

# Caddy 서비스 (패키지가 없으면 직접 등록)
if systemctl list-unit-files 2>/dev/null | grep -q '^caddy.service'; then
  systemctl enable caddy >/dev/null 2>&1 || true
else
  cat > /etc/systemd/system/caddy.service <<'UNIT'
[Unit]
Description=Caddy web server (RCJ relay)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/local/bin/caddy run --environ --config /etc/caddy/Caddyfile --adapter caddyfile
ExecReload=/usr/local/bin/caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
TimeoutStopSec=5s
LimitNOFILE=1048576
PrivateTmp=true
ProtectSystem=full
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable caddy >/dev/null 2>&1 || true
fi

# ── 방화벽 ──
step "OS 방화벽에서 80·443 포트 열기"
open_firewall() {
  if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi active; then
    ufw allow 80/tcp >/dev/null 2>&1 || true
    ufw allow 443/tcp >/dev/null 2>&1 || true
    ok "ufw: 80, 443 허용"
  fi
  if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld; then
    firewall-cmd --permanent --add-service=http >/dev/null 2>&1 || true
    firewall-cmd --permanent --add-service=https >/dev/null 2>&1 || true
    firewall-cmd --reload >/dev/null 2>&1 || true
    ok "firewalld: http, https 허용"
  fi
  if command -v iptables >/dev/null 2>&1; then
    # Oracle Cloud 이미지의 기본 REJECT 규칙보다 앞에 넣습니다.
    local inserted=0
    for port in 80 443; do
      if ! iptables -C INPUT -p tcp --dport "$port" -j ACCEPT >/dev/null 2>&1; then
        local pos
        pos="$(iptables -L INPUT --line-numbers -n 2>/dev/null | awk '/REJECT/{print $1; exit}')"
        if [ -n "${pos:-}" ]; then
          iptables -I INPUT "$pos" -p tcp --dport "$port" -j ACCEPT
        else
          iptables -I INPUT 1 -p tcp --dport "$port" -j ACCEPT
        fi
        ok "iptables: $port 허용"
        inserted=1
      fi
    done
    if [ "$inserted" = "1" ]; then
      if command -v netfilter-persistent >/dev/null 2>&1; then
        netfilter-persistent save >/dev/null 2>&1 || true
      elif [ -d /etc/iptables ]; then
        iptables-save > /etc/iptables/rules.v4 2>/dev/null || true
      elif [ "$PKG" = "apt" ]; then
        DEBIAN_FRONTEND=noninteractive apt-get install -y -qq iptables-persistent >/dev/null 2>&1 || true
        command -v netfilter-persistent >/dev/null 2>&1 && netfilter-persistent save >/dev/null 2>&1 || true
      elif command -v service >/dev/null 2>&1; then
        service iptables save >/dev/null 2>&1 || true
      fi
    fi
  fi
}
open_firewall
warn "Oracle Cloud 콘솔의 VCN 보안목록(Ingress)에도 80, 443 이 열려 있어야 인증서가 발급됩니다."

# ── .env ──
step "네이버 API 키 입력"
EXISTING_ENV="$APP_DIR/.env"
CID=""; CSEC=""; DPIN="0514"
if [ -f "$EXISTING_ENV" ]; then
  CID="$(grep -E '^NAVER_CLIENT_ID=' "$EXISTING_ENV" | head -n1 | cut -d= -f2- || true)"
  CSEC="$(grep -E '^NAVER_CLIENT_SECRET=' "$EXISTING_ENV" | head -n1 | cut -d= -f2- || true)"
  DPIN="$(grep -E '^DASHBOARD_PIN=' "$EXISTING_ENV" | head -n1 | cut -d= -f2- || true)"
  DPIN="${DPIN:-0514}"
  [ -n "$CID" ] && ok "이미 저장된 Client ID 를 사용합니다 (엔터로 유지)"
fi

if [ "$NONINTERACTIVE" != "1" ]; then
  in_cid="$(ask "네이버 Client ID: " "$CID")"
  [ -n "$in_cid" ] && CID="$in_cid"
  if [ -n "$CSEC" ]; then
    in_csec="$(ask "네이버 Client Secret (엔터=기존 유지): " "" 1)"
    [ -n "$in_csec" ] && CSEC="$in_csec"
  else
    CSEC="$(ask "네이버 Client Secret (입력값은 화면에 보이지 않습니다): " "" 1)"
  fi
  in_pin="$(ask "현황판 PIN [기본 0514]: " "$DPIN")"
  [ -n "$in_pin" ] && DPIN="$in_pin"
else
  CID="${RCJ_CLIENT_ID:-$CID}"
  CSEC="${RCJ_CLIENT_SECRET:-$CSEC}"
  DPIN="${RCJ_PIN:-$DPIN}"
fi

[ -n "$CID" ] || die "Client ID 가 비어 있습니다. 커머스API센터 > 내 스토어 애플리케이션 에서 확인해 주세요."
[ -n "$CSEC" ] || die "Client Secret 이 비어 있습니다."

umask 077
cat > "$EXISTING_ENV" <<ENVEOF
# RCJ 루체파파 네이버 API 중계 — 자동 생성 (install.sh)
NAVER_CLIENT_ID=$CID
NAVER_CLIENT_SECRET=$CSEC
DASHBOARD_PIN=$DPIN
NAVER_FEE_RATE=0.056
BOX_FEE=3000
RCJ_DATA_DIR=$APP_DIR/data
REFRESH_DAYS=2
ENVEOF
chmod 600 "$EXISTING_ENV"
umask 022
ok ".env 저장 완료 (권한 600)"
[ -f "$APP_DIR/data/costs.json" ] || echo '{}' > "$APP_DIR/data/costs.json"

# ── systemd ──
step "systemd 서비스 등록 (부팅 시 자동 시작)"
cat > "$SERVICE" <<UNIT
[Unit]
Description=RCJ 루체파파 네이버 커머스 API 중계
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$APP_USER
Group=$APP_USER
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/uvicorn server:app --host 127.0.0.1 --port 8000 --proxy-headers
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
chown -R "$APP_USER":"$APP_USER" "$APP_DIR"
chown -R root:root "$APP_DIR/.venv" 2>/dev/null || true
systemctl daemon-reload
systemctl enable rcj-api >/dev/null 2>&1
systemctl restart rcj-api
ok "rcj-api.service 실행"

step "서비스 상태 확인"
for i in $(seq 1 20); do
  if curl -fsS --max-time 2 http://127.0.0.1:8000/api/health >/dev/null 2>&1; then
    ok "중계 서버 응답 정상"
    break
  fi
  sleep 1
  [ "$i" = "20" ] && { journalctl -u rcj-api -n 30 --no-pager || true; die "중계 서버가 응답하지 않습니다."; }
done

systemctl reload caddy 2>/dev/null || systemctl restart caddy 2>/dev/null || true
ok "Caddy 재적용"

printf '\n%s━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━%s\n' "$C_B" "$C_0"
printf '%s설치 완료!%s\n' "$C_B" "$C_0"
printf '  · 현황판 설정에 넣을 주소:  %shttps://%s%s\n' "$C_B" "$DOMAIN" "$C_0"
printf '  · 상태 확인:  curl https://%s/api/health\n' "$DOMAIN"
printf '  · 로그:       journalctl -u rcj-api -f\n'
printf '  · 키 교체:    sudo nano %s  →  sudo systemctl restart rcj-api\n' "$EXISTING_ENV"
printf '%s━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━%s\n\n' "$C_B" "$C_0"
printf '다음 할 일\n'
printf '  1) 네이버 커머스API센터 > 내 스토어 애플리케이션 > API 호출 IP 에\n'
printf '     이 서버의 공인 IP 를 추가했는지 확인 (최대 3개)\n'
printf '  2) 폰에서 현황판 열기 → 우측 상단 설정 → 서버 주소 https://%s\n' "$DOMAIN"
printf '  3) 잠금 PIN(%s) 입력 → 상단 "실시간 새로고침" 누르기\n' "$DPIN"
printf '  ※ 인증서 발급에 1~2분 걸릴 수 있습니다. 안 되면: sudo systemctl status caddy\n'
