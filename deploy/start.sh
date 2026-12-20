#!/bin/sh
# 启动签到服务（setsid 脱离会话；适配无 systemd 的环境）
cd "$(dirname "$0")/.." || exit 1
PORT="${PORT:-8099}"
PREFIX="${PREFIX:-/checkin}"
RATE_LIMIT="${RATE_LIMIT:-600}"
if [ -f run.pid ] && kill -0 "$(cat run.pid)" 2>/dev/null; then
  echo "已在运行，pid $(cat run.pid)"
  exit 0
fi
if command -v setsid >/dev/null 2>&1; then
  setsid nohup python3 app.py --port "$PORT" --prefix "$PREFIX" --rate-limit "$RATE_LIMIT" >> app.log 2>&1 < /dev/null &
else
  nohup python3 app.py --port "$PORT" --prefix "$PREFIX" --rate-limit "$RATE_LIMIT" >> app.log 2>&1 < /dev/null &
fi
echo $! > run.pid
sleep 2
echo "pid $(cat run.pid)"
echo "日志：$(pwd)/app.log（启动横幅含管理员 token，请勿公开日志）"
