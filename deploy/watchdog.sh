#!/bin/sh
# 看门狗：每 30 秒检查一次，进程不在就拉起来（适合没有 systemd / cron 的环境）
cd "$(dirname "$0")/.." || exit 1
PORT="${PORT:-8099}"
PREFIX="${PREFIX:-/checkin}"
RATE_LIMIT="${RATE_LIMIT:-600}"

running() {
  for d in /proc/[0-9]*; do
    if [ -r "$d/cmdline" ] && tr '\0' ' ' < "$d/cmdline" 2>/dev/null | grep -q 'app\.py --port'; then
      return 0
    fi
  done
  return 1
}

while true; do
  if ! running; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] 进程不在，重启" >> watchdog.log
    setsid nohup python3 app.py --port "$PORT" --prefix "$PREFIX" --rate-limit "$RATE_LIMIT" >> app.log 2>&1 < /dev/null &
    sleep 3
  fi
  sleep 30
done
