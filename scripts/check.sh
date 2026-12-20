#!/usr/bin/env bash
# 签到系统一键自检：
#   1) Python 语法   2) 内联 JS 语法 (node --check)   3) 100+ 项接口冒烟（临时 20 人库，不碰 data/checkin.db）
# 用法：bash scripts/check.sh   （可设 CHECK_PORT，默认 18099）
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== 1/3 Python 语法 =="
python3 -m py_compile app.py smoke_test.py
echo "   OK"

echo "== 2/3 内联 JS 语法 =="
python3 - <<'PY'
import os, re, subprocess, sys, tempfile
bad = 0
for f in ("static/admin.html", "static/index.html"):
    html = open(f, encoding="utf-8").read()
    blocks = re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S | re.I)
    for i, body in enumerate(blocks):
        fd, path = tempfile.mkstemp(suffix=".js")
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            fp.write(body)
        r = subprocess.run(["node", "--check", path], capture_output=True, text=True)
        os.unlink(path)
        if r.returncode:
            bad += 1
            print("   FAIL %s script#%d\n%s" % (f, i, r.stderr))
    print("   %s: %d block(s)" % (f, len(blocks)))
sys.exit(1 if bad else 0)
PY
echo "   OK"

echo "== 3/3 接口冒烟（临时库 · test-roster.csv 20 人 · 限流 100） =="
TMP="$(mktemp -d "${TMPDIR:-/tmp}/checkin-check-XXXXXX")"
PORT="${CHECK_PORT:-18099}"
SPID=""
cleanup() {
  if [ -n "$SPID" ]; then kill "$SPID" 2>/dev/null || true; wait "$SPID" 2>/dev/null || true; fi
  rm -rf "$TMP"
}
trap cleanup EXIT

# 冒烟要 token；CI 里没有 data/（被 gitignore），就写一个本地临时 token 文件
if [ ! -s data/admin_token.txt ]; then
  mkdir -p data
  printf 'local-check-token\n' > data/admin_token.txt
  echo "   (data/admin_token.txt 不存在，已写入本地临时 token)"
fi
TOKEN="$(cat data/admin_token.txt)"

python3 - "$TMP/checkin.db" <<'PY'
import csv, sys
import app

db = sys.argv[1]
app.init_db(db)
conn = app.connect(db)
with open("test-roster.csv", encoding="utf-8-sig") as f:
    rows = list(csv.DictReader(f))
for i, r in enumerate(rows, 1):
    conn.execute(
        "INSERT INTO people(name, phone, grp, no) VALUES(?,?,?,?)",
        (r["姓名"].strip(), r["手机号"].strip(), (r.get("组别") or "").strip(), i),
    )
conn.commit()
conn.close()
print("   临时库: %d 人" % len(rows))
PY

python3 app.py --port "$PORT" --host 127.0.0.1 --db "$TMP/checkin.db" --rate-limit 100 --prefix "" \
  > "$TMP/server.log" 2>&1 &
SPID=$!
ready=0
for _ in $(seq 1 100); do
  if curl -fsS -m 1 "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1; then ready=1; break; fi
  sleep 0.2
done
if [ "$ready" != 1 ]; then echo "   服务未启动:"; cat "$TMP/server.log"; exit 1; fi

set +e
python3 smoke_test.py "http://127.0.0.1:$PORT" "$TOKEN" > "$TMP/smoke.out" 2>&1
RC=$?
set -e
tail -3 "$TMP/smoke.out"
if [ "$RC" -ne 0 ]; then
  echo "   FAIL："
  grep -E "FAIL|失败|✗|Exception|Traceback" "$TMP/smoke.out" | head -20 || true
  exit 1
fi
echo "   OK"
echo "全部通过 ✅"
