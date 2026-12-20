#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按 姓名+手机号 把身份证号写进签到库（CSV：姓名,手机号,身份证号）。"""

import csv
import sqlite3
import sys

if len(sys.argv) < 3:
    sys.exit("用法: python3 fill_idno.py <db> <csv>")

db, path = sys.argv[1], sys.argv[2]

cols = [r[1] for r in sqlite3.connect(db).execute("PRAGMA table_info(people)")]
if "idno" not in cols:
    c0 = sqlite3.connect(db)
    c0.execute("ALTER TABLE people ADD COLUMN idno TEXT DEFAULT ''")
    c0.commit()
    c0.close()

rows = list(csv.DictReader(open(path, encoding="utf-8-sig")))
c = sqlite3.connect(db)
ok = miss = 0
missing = []
for r in rows:
    name = (r.get("姓名") or "").strip()
    phone = (r.get("手机号") or "").strip()
    idno = (r.get("身份证号") or "").strip().upper()
    if not name or not idno:
        continue
    cur = c.execute("UPDATE people SET idno=? WHERE name=? AND phone=?", (idno, name, phone))
    if cur.rowcount:
        ok += 1
    else:
        miss += 1
        missing.append((name, phone))
c.commit()
print("写入", ok, "条，未匹配", miss, "条")
for m in missing:
    print("  未匹配:", m)
print("库内带身份证号人数:", c.execute("SELECT COUNT(*) FROM people WHERE idno<>''").fetchone()[0])
print("库内总人数:", c.execute("SELECT COUNT(*) FROM people").fetchone()[0])
