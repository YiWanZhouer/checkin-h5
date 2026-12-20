#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""签到系统并发压测：模拟 N 个观众各自完成「打开页面 → 查名字 → 确认签到」。

用法：
    python3 loadtest.py --base http://127.0.0.1:8097 --users 300 --conc 50
"""

import argparse
import json
import statistics
import threading
import time
import urllib.error
import urllib.request

lock = threading.Lock()
lat = {}          # 名字 -> [耗时]
codes = {}        # 状态码计数
errors = []


def record(name, dt, code):
    with lock:
        lat.setdefault(name, []).append(dt)
        codes[code] = codes.get(code, 0) + 1


def call(method, url, body=None, timeout=20):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
            return time.time() - t0, r.status, payload
    except urllib.error.HTTPError as e:
        return time.time() - t0, e.code, e.read()
    except Exception as e:  # noqa: BLE001
        return time.time() - t0, -1, str(e).encode()


def one_user(base, name, idx):
    dt, code, _ = call("GET", base + "/")
    record("page", dt, code)

    dt, code, payload = call("POST", base + "/api/search", {"q": name})
    record("search", dt, code)
    pid = None
    if code == 200:
        try:
            d = json.loads(payload)
            if d.get("status") == "found":
                pid = d["person"]["id"]
            elif d.get("status") == "many":
                pid = d["candidates"][0]["id"]
        except Exception:  # noqa: BLE001
            pass
    if pid is None:
        with lock:
            errors.append("search:%s:%s" % (name, code))
        return

    dt, code, payload = call("POST", base + "/api/checkin", {"id": pid})
    record("checkin", dt, code)
    if code != 200:
        with lock:
            errors.append("checkin:%s:%s:%s" % (name, code, payload[:120]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8097")
    ap.add_argument("--users", type=int, default=300)
    ap.add_argument("--conc", type=int, default=50)
    ap.add_argument("--prefix", default="压测")   # 名单姓名前缀
    args = ap.parse_args()

    names = ["%s%03d" % (args.prefix, i) for i in range(1, args.users + 1)]
    queue = list(enumerate(names))
    qlock = threading.Lock()
    t_start = time.time()

    def worker():
        while True:
            with qlock:
                if not queue:
                    return
                idx, name = queue.pop()
            one_user(args.base, name, idx)

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(args.conc)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.time() - t_start

    print("=" * 56)
    print("用户 %d，并发 %d，总耗时 %.2f 秒，合计请求 %d（%.1f 请求/秒）"
          % (args.users, args.conc, elapsed, sum(codes.values()), sum(codes.values()) / elapsed))
    for k in ("page", "search", "checkin"):
        arr = sorted(lat.get(k, []))
        if not arr:
            continue
        p50 = statistics.median(arr)
        p95 = arr[int(len(arr) * 0.95) - 1]
        print("  %-8s 次数 %4d  平均 %.0fms  p50 %.0fms  p95 %.0fms  最大 %.0fms"
              % (k, len(arr), sum(arr) / len(arr) * 1000, p50 * 1000, p95 * 1000, arr[-1] * 1000))
    print("状态码:", codes)
    if errors:
        print("失败样例:", errors[:5], "共", len(errors))
    else:
        print("失败: 0")


if __name__ == "__main__":
    main()
