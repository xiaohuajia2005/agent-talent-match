#!/usr/bin/env bash
# 一键临时公网穿透（免注册 Cloudflare Quick Tunnel）— macOS / Linux / WSL 版。
#
#   ./scripts/share_public.sh              # 起隧道（必要时拉起前端），打印 https 演示链接
#   ./scripts/share_public.sh -p 8502 -a 8080
#   ./scripts/share_public.sh --local-only # 只暴露前端（后端已有公网地址）
#   ./scripts/share_public.sh --stop       # 关掉上次起的隧道 / 前端
#
# 两条隧道的原因：Streamlit 进程（服务端）调 FastAPI 走的是服务器网络，而简历 PDF 的
# iframe 是访客浏览器直接请求后端。所以后端也要公网地址，并注入
# ATM_API_BASE_URL（服务端视角）与 ATM_PUBLIC_API_BASE_URL（浏览器视角）。
#
# 安装 cloudflared：
#   macOS        brew install cloudflared
#   Debian/Ubuntu  curl -L https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64.deb -o cf.deb && sudo dpkg -i cf.deb
#   Windows      winget install --id Cloudflare.cloudflared

set -euo pipefail

FRONT_PORT=8502
API_PORT=8080
PROTOCOL=http2          # 国内不少网络封 UDP 7844，QUIC 会拿不到域名；走 TCP 的 http2 更稳
LOCAL_ONLY=0
DO_STOP=0
NO_START_WEB=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    -p|--port) FRONT_PORT="$2"; shift 2 ;;
    -a|--api-port) API_PORT="$2"; shift 2 ;;
    --protocol) PROTOCOL="$2"; shift 2 ;;
    --local-only) LOCAL_ONLY=1; shift ;;
    --no-start-web) NO_START_WEB=1; shift ;;
    --stop) DO_STOP=1; shift ;;
    -h|--help) sed -n '1,20p' "$0"; exit 0 ;;
    *) echo "未知参数：$1" >&2; exit 2 ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

STATE="$ROOT/.share-pids.txt"
LOG_DIR="${TMPDIR:-/tmp}/atm-tunnel"
mkdir -p "$LOG_DIR"

stop_previous() {
  [[ -f "$STATE" ]] || return 0
  while IFS='=' read -r _ pid; do
    [[ -n "${pid:-}" ]] || continue
    if kill -0 "$pid" 2>/dev/null; then
      echo "结束进程 $pid"
      kill "$pid" 2>/dev/null || true
    fi
  done < "$STATE"
  rm -f "$STATE"
}

if [[ "$DO_STOP" == "1" ]]; then
  stop_previous
  echo "已停止上次的公网穿透进程。"
  exit 0
fi

if ! command -v cloudflared >/dev/null 2>&1; then
  echo "没找到 cloudflared。安装：brew install cloudflared / dpkg -i cloudflared-linux-amd64.deb" >&2
  exit 1
fi

lan_ip() {
  if command -v ip >/dev/null 2>&1; then
    ip route get 1.1.1.1 2>/dev/null | awk '{for(i=1;i<=NF;i++) if($i=="src"){print $(i+1); exit}}'
  elif command -v ipconfig >/dev/null 2>&1; then
    ipconfig getifaddr en0 2>/dev/null || true
  fi
}

port_busy() {
  (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && exec 3>&- && return 0
  return 1
}

_start_tunnel_once() {  # $1=target $2=name -> 打印 pid:url
  local target="$1" name="$2" log="$LOG_DIR/$name.log"
  : > "$log"
  cloudflared tunnel --url "$target" --no-autoupdate --protocol "$PROTOCOL" \
    --loglevel info --logfile "$log" >/dev/null 2>&1 &
  local pid=$!
  for _ in $(seq 1 120); do
    sleep 0.5
    local url
    url=$(grep -Eo 'https://[a-z0-9-]+\.trycloudflare\.com' "$log" 2>/dev/null | head -n1 || true)
    if [[ -n "$url" ]]; then
      echo "$pid:$url"
      return 0
    fi
    kill -0 "$pid" 2>/dev/null || break
  done
  echo "隧道 $name 没拿到地址，日志：$log" >&2
  tail -n 15 "$log" >&2 || true
  kill "$pid" 2>/dev/null || true
  return 1
}

start_tunnel() {  # 带 429 退避：quick tunnel 按出口 IP 限流，短时间连开会拿到 429
  local target="$1" name="$2" attempt res wait
  for attempt in 1 2 3; do
    if res=$(_start_tunnel_once "$target" "$name"); then
      echo "$res"
      return 0
    fi
    if grep -q "429" "$LOG_DIR/$name.log" 2>/dev/null && [[ "$attempt" -lt 3 ]]; then
      wait=$((30 * attempt))
      echo "  Cloudflare 限流（429）：等 ${wait}s 重试（第 $attempt/3 次）" >&2
      sleep "$wait"
      continue
    fi
    [[ "$attempt" -ge 3 ]] && echo "  连续被限流：等 10 分钟再跑，或改用命名隧道（需 Cloudflare 账号）" >&2
    return 1
  done
  return 1
}

RECORDS=()

# ---------- 后端隧道 ----------
BACKEND_URL="${ATM_API_BASE_URL:-}"
if [[ "$LOCAL_ONLY" == "0" ]]; then
  echo "起后端隧道 → http://localhost:$API_PORT"
  out=$(start_tunnel "http://localhost:$API_PORT" api) || exit 1
  api_pid="${out%%:*}"; BACKEND_URL="${out#*:}"
  RECORDS+=("api=$api_pid")
  export ATM_API_BASE_URL="$BACKEND_URL"
  export ATM_PUBLIC_API_BASE_URL="$BACKEND_URL"
  echo "  后端公网：$BACKEND_URL"
else
  export ATM_API_BASE_URL="${ATM_API_BASE_URL:-http://localhost:$API_PORT}"
  export ATM_PUBLIC_API_BASE_URL="${ATM_PUBLIC_API_BASE_URL:-$ATM_API_BASE_URL}"
fi

# ---------- 前端：没跑就带着注入的环境变量拉起来 ----------
if [[ "$NO_START_WEB" == "0" ]]; then
  if port_busy "$FRONT_PORT"; then
    echo "端口 $FRONT_PORT 已有前端在跑：它启动时用的是旧地址，PDF 预览可能失效（建议关掉后重跑）。"
  else
    PY=".venv/bin/python"
    [[ -x "$PY" ]] || PY="python3"
    export PYTHONPATH="$ROOT"
    nohup "$PY" -m streamlit run app/web/app.py \
      --server.port "$FRONT_PORT" --server.address 0.0.0.0 --server.headless true \
      >"$LOG_DIR/web.out.log" 2>&1 &
    RECORDS+=("web=$!")
    echo "拉起前端（pid=$!，日志 $LOG_DIR/web.out.log）"
    for _ in $(seq 1 40); do
      sleep 0.5
      port_busy "$FRONT_PORT" && break
    done
  fi
fi

# ---------- 前端隧道 ----------
echo "起前端隧道 → http://localhost:$FRONT_PORT"
out=$(start_tunnel "http://localhost:$FRONT_PORT" web) || exit 1
web_pid="${out%%:*}"; FRONT_URL="${out#*:}"
RECORDS+=("web-tunnel=$web_pid")

if [[ "$LOCAL_ONLY" == "0" ]]; then
  ok=0
  for _ in $(seq 1 20); do
    if curl -fsS -m 5 "$BACKEND_URL/healthz" >/dev/null 2>&1; then ok=1; break; fi
    sleep 0.75
  done
  if [[ "$ok" == "1" ]]; then echo "后端公网自检：/healthz 200 OK"; else
    echo "后端公网自检未通过：确认 uvicorn 在 $API_PORT 上跑着（--host 0.0.0.0）"
  fi
fi

printf '%s\n' "${RECORDS[@]}" > "$STATE"
{
  echo "web=$FRONT_URL"
  echo "api=$BACKEND_URL"
  echo "started=$(date '+%Y-%m-%d %H:%M:%S')"
} > "$ROOT/.share-urls.txt"

IP="$(lan_ip || true)"
echo
echo "==================== 分享下面这条链接 ===================="
echo "  公网 Demo   $FRONT_URL"
echo "  后端        $BACKEND_URL"
echo
echo "  本机        http://localhost:$FRONT_PORT"
[[ -n "${IP:-}" ]] && echo "  局域网      http://$IP:$FRONT_PORT"
echo "  关闭隧道    ./scripts/share_public.sh --stop"
echo "========================================================="
