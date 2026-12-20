#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成压测用名单库：python3 seed_lt.py <db> <人数>"""

import sqlite3
import sys

db = sys.argv[1]
n = int(sys.argv[2]) if len(sys.argv) > 2 else 300

c = sqlite3.connect(db)
c.executescript(
    """
    CREATE TABLE IF NOT EXISTS people(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        phone TEXT DEFAULT '',
        grp TEXT DEFAULT '',
        no INTEGER DEFAULT 0,
        checked_at REAL DEFAULT 0,
        method TEXT DEFAULT '',
        note TEXT DEFAULT ''
    );
    CREATE INDEX IF NOT EXISTS idx_people_phone ON people(phone);
    CREATE INDEX IF NOT EXISTS idx_people_name ON people(name);
    CREATE TABLE IF NOT EXISTS events(
        id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, kind TEXT, detail TEXT
    );
    """
)
c.execute("DELETE FROM people")
c.execute("DELETE FROM events")
c.execute("DELETE FROM sqlite_sequence WHERE name='people'")
rows = []
groups = ["1组", "2组", "3组", "4组", "5组", "第6组"]
for i in range(1, n + 1):
    rows.append(("压测%03d" % i, "139%08d" % i, groups[i % 6], i))
c.executemany("INSERT INTO people(name,phone,grp,no) VALUES(?,?,?,?)", rows)
c.commit()
print("seeded", c.execute("SELECT COUNT(*) FROM people").fetchone()[0], "->", db)
