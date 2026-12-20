#!/bin/sh
# 停掉 8097 上的压测实例（按 /proc cmdline 找，不靠 pkill 模式，避免误杀 ssh 自身）
for d in /proc/[0-9]*; do
  cmd=$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null)
  case "$cmd" in
    *"app.py --port 8097 --db"*) kill "${d#/proc/}" 2>/dev/null ;;
  esac
done
sleep 1
echo stopped
