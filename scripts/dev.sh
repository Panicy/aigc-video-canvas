#!/usr/bin/env bash
# AI 漫剧制作平台 —— 一键启动/停止/状态
#   ./scripts/dev.sh start     启动前后端（已在跑则跳过）
#   ./scripts/dev.sh stop      停止
#   ./scripts/dev.sh restart   重启
#   ./scripts/dev.sh status    查看状态
#   ./scripts/dev.sh logs      跟踪两边日志
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT/.run"
LOG_DIR="$RUN_DIR/logs"
BACKEND_PORT="${BACKEND_PORT:-8000}"
FRONTEND_PORT="${FRONTEND_PORT:-5273}"
# 本机代理会劫持 localhost 请求，统一绕开
export NO_PROXY='*'
export no_proxy='*'

mkdir -p "$LOG_DIR"

green() { printf '\033[32m%s\033[0m\n' "$*"; }
yellow() { printf '\033[33m%s\033[0m\n' "$*"; }
red() { printf '\033[31m%s\033[0m\n' "$*"; }

port_pid() { lsof -ti ":$1" 2>/dev/null | head -1; }

alive() { # $1=pidfile
  local f="$1" pid
  [ -f "$f" ] || return 1
  pid="$(cat "$f" 2>/dev/null)"
  [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null
}

wait_http() { # $1=url $2=名字 $3=次数
  local url="$1" name="$2" n="${3:-30}" code i
  for ((i = 1; i <= n; i++)); do
    code="$(curl -s -o /dev/null -w '%{http_code}' -m 2 --noproxy '*' "$url" 2>/dev/null)"
    [ "$code" = "200" ] && return 0
    sleep 1
  done
  red "✗ ${name} 启动超时（最后状态码 ${code}），看日志：$LOG_DIR"
  return 1
}

start_backend() {
  if [ -n "$(port_pid "$BACKEND_PORT")" ]; then
    yellow "· 后端已在 $BACKEND_PORT 运行（pid $(port_pid "$BACKEND_PORT")），跳过"
    return 0
  fi
  echo "→ 启动后端 :$BACKEND_PORT"
  if command -v uv >/dev/null 2>&1; then
    (cd "$ROOT/backend" && nohup uv run uvicorn app.main:app \
      --host 127.0.0.1 --port "$BACKEND_PORT" \
      >"$LOG_DIR/backend.log" 2>&1 & echo $! >"$RUN_DIR/backend.pid")
  elif [ -x "$ROOT/backend/.venv/bin/python" ]; then
    (cd "$ROOT/backend" && nohup .venv/bin/python -m uvicorn app.main:app \
      --host 127.0.0.1 --port "$BACKEND_PORT" \
      >"$LOG_DIR/backend.log" 2>&1 & echo $! >"$RUN_DIR/backend.pid")
  else
    red "✗ 找不到 uv 或 backend/.venv/bin/python"
    return 1
  fi
  wait_http "http://127.0.0.1:$BACKEND_PORT/healthz" "后端" || return 1
  green "✓ 后端就绪 http://127.0.0.1:$BACKEND_PORT"
}

start_frontend() {
  if [ -n "$(port_pid "$FRONTEND_PORT")" ]; then
    yellow "· 前端已在 $FRONTEND_PORT 运行（pid $(port_pid "$FRONTEND_PORT")），跳过"
    return 0
  fi
  echo "→ 启动前端 :$FRONTEND_PORT"
  # 直接托管 Vite，避免 npm 外层进程退出后把实际服务一并带停。
  (cd "$ROOT/frontend" && nohup node node_modules/vite/bin/vite.js \
    --host 0.0.0.0 --port "$FRONTEND_PORT" --strictPort \
    >"$LOG_DIR/frontend.log" 2>&1 & echo $! >"$RUN_DIR/frontend.pid")
  wait_http "http://127.0.0.1:$FRONTEND_PORT/" "前端" 60 || return 1
  green "✓ 前端就绪 http://127.0.0.1:$FRONTEND_PORT"
}

do_start() {
  start_backend || exit 1
  start_frontend || exit 1
  echo
  green "全部就绪"
  echo "  舞台   http://127.0.0.1:$FRONTEND_PORT"
  echo "  API    http://127.0.0.1:$BACKEND_PORT/docs"
  echo "  MCP    http://127.0.0.1:$BACKEND_PORT/mcp"
  echo "  日志   $LOG_DIR"
}

do_stop() {
  local name f pid
  for name in frontend backend; do
    f="$RUN_DIR/$name.pid"
    if alive "$f"; then
      pid="$(cat "$f")"
      pkill -P "$pid" 2>/dev/null
      kill "$pid" 2>/dev/null
      echo "→ 已停 $name (pid $pid)"
    fi
    rm -f "$f"
  done
  # 兜底：按端口清理残留
  for p in "$FRONTEND_PORT" "$BACKEND_PORT"; do
    pid="$(port_pid "$p")"
    [ -n "$pid" ] && { kill "$pid" 2>/dev/null; echo "→ 清理端口 $p (pid $pid)"; }
  done
  sleep 1
  green "✓ 已停止"
}

do_status() {
  local p
  for p in "$BACKEND_PORT" "$FRONTEND_PORT"; do
    if [ -n "$(port_pid "$p")" ]; then
      green "✓ :$p 在跑 (pid $(port_pid "$p"))"
    else
      red "✗ :$p 未启动"
    fi
  done
  echo "--- 后端健康 ---"
  curl -s --noproxy '*' -m 3 "http://127.0.0.1:$BACKEND_PORT/healthz" \
    | python3 -m json.tool 2>/dev/null || echo "（拿不到，后端可能没起）"
}

do_logs() {
  tail -f "$LOG_DIR/backend.log" "$LOG_DIR/frontend.log"
}

case "${1:-start}" in
start) do_start ;;
stop) do_stop ;;
restart) do_stop && do_start ;;
status) do_status ;;
logs) do_logs ;;
*)
  echo "用法: $0 {start|stop|restart|status|logs}"
  exit 1
  ;;
esac
