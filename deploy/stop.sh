#!/bin/sh
# 停止签到服务
cd "$(dirname "$0")/.." || exit 1
if [ -f run.pid ]; then
  PID="$(cat run.pid)"
  kill "$PID" 2>/dev/null && echo "已停止 pid $PID"
  rm -f run.pid
else
  PIDS="$(ps | grep '[a]pp.py --port' | awk '{print $1}')"
  if [ -n "$PIDS" ]; then kill $PIDS && echo "已停止 $PIDS"; else echo "没在运行"; fi
fi
