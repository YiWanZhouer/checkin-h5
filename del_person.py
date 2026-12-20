#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从签到名单里删除指定人员（按姓名+手机号精确匹配），删前自动备份。"""

import sqlite3
import sys
import time

DB = sys.argv[1]
NAME = sys.argv[2]
PHONE = sys.argv[3] if len(sys.argv) > 3 else ""

src = sqlite3.connect(DB)
dst = sqlite3.connect(DB.replace(".db", "-before-del-%s.db" % time.strftime("%Y%m%d%H%M%S")))
src.backup(dst)
dst.close()
src.close()

c = sqlite3.connect(DB)
if PHONE:
    cur = c.execute("DELETE FROM people WHERE name=? AND phone=?", (NAME, PHONE))
else:
    cur = c.execute("DELETE FROM people WHERE name=?", (NAME,))
n = cur.rowcount
if n:
    c.execute(
        "INSERT INTO events(ts,kind,detail) VALUES(?,?,?)",
        (time.time(), "delete", "%s|%s" % (NAME, PHONE)),
    )
c.commit()

print("删除行数", n)
print("总数", c.execute("SELECT COUNT(*) FROM people").fetchone()[0])
for r in c.execute("SELECT grp, COUNT(*) FROM people GROUP BY grp ORDER BY grp"):
    print("  ", r[0], r[1])
print("残留同名", c.execute("SELECT COUNT(*) FROM people WHERE name LIKE ?", ("%" + NAME + "%",)).fetchone()[0])
