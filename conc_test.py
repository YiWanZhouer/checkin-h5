#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""并发与规模测试：造 300 人名单，40 线程并发签到，校验计数无重复无漏。"""
import csv
import json
import os
import random
import sqlite3
import subprocess
import sys
import threading
import urllib.request

BASE = "http://127.0.0.1:8099"
DB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "checkin.db")
N = 300


def make_roster(path):
    sur = "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜"
    giv = ["伟", "芳", "娜", "敏", "静", "丽", "强", "磊", "洋", "艳", "勇", "军", "杰", "娟", "涛", "明"]
    rows = [["姓名", "手机号", "组别"]]
    for i in range(N):
        name = sur[i % len(sur)] + random.choice(giv)
        phone = "139%08d" % (10000000 + i)
        rows.append([name, phone, "第%d组" % (i % 5 + 1)])
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerows(rows)


def post(path, data):
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


def main():
    roster = "/tmp/checkin-conc-roster.csv"
    os.makedirs("/tmp", exist_ok=True)
    make_roster(roster)
    subprocess.check_call([sys.executable, "import_roster.py", roster, "--reset"], stdout=subprocess.DEVNULL)
    c = sqlite3.connect(DB)
    phones = [r[0] for r in c.execute("SELECT phone FROM people").fetchall()]
    c.close()
    print("名单 %d 人" % len(phones))

    results = []
    lock = threading.Lock()

    def worker(chunk):
        for ph in chunk:
            st, d = post("/api/search", {"q": ph})
            with lock:
                results.append((ph, st, d.get("status"), d.get("order")))

    k = 40
    size = (len(phones) + k - 1) // k
    threads = [threading.Thread(target=worker, args=(phones[i * size:(i + 1) * size],)) for i in range(k)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    c = sqlite3.connect(DB)
    checked = c.execute("SELECT COUNT(*) FROM people WHERE checked_at>0").fetchone()[0]
    orders = [r[0] for r in c.execute("SELECT COUNT(*) FROM people GROUP BY checked_at HAVING COUNT(*)>1")]
    c.close()

    okk = sum(1 for r in results if r[2] == "ok")
    already = sum(1 for r in results if r[2] == "already")
    other = [r for r in results if r[2] not in ("ok", "already")]
    print("请求 %d 条，ok %d，already %d，其他 %d" % (len(results), okk, already, len(other)))
    if other:
        print("异常样本：", other[:5])
    print("库内已签到：%d" % checked)
    print("同一时间戳重复：%d 组" % len(orders))
    good = checked == N and okk == N and already == 0
    print("结果：" + ("通过" if good else "失败"))
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
