#!/bin/sh
# 重启签到服务：/proc 扫 cmdline 定位旧实例（busybox ps 看不到完整命令行）
cd "$(dirname "$0")/.." || exit 1
PIDS=""
for d in /proc/[0-9]*; do
  if [ -r "$d/cmdline" ] && tr '\0' ' ' < "$d/cmdline" 2>/dev/null | grep -q 'app\.py --port'; then
    PIDS="$PIDS ${d#/proc/}"
  fi
done
if [ -n "$PIDS" ]; then
  kill $PIDS 2>/dev/null
  sleep 1.5
  for d in /proc/[0-9]*; do
    if [ -r "$d/cmdline" ] && tr '\0' ' ' < "$d/cmdline" 2>/dev/null | grep -q 'app\.py --port'; then
      kill -9 "${d#/proc/}" 2>/dev/null
    fi
  done
  sleep 0.5
  echo "已停旧实例：$PIDS"
else
  echo "没有旧实例"
fi
rm -f run.pid
sh deploy/start.sh
