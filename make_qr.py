#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成签到二维码 PNG（高分辨率，供打印与屏幕使用）。

用法：python3 make_qr.py [观众端 URL] [输出目录]
未传 URL 时默认使用本地 http://127.0.0.1:8099/checkin/。
"""
import os
import sys

import qrcode
from qrcode.constants import ERROR_CORRECT_M

URL = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8099/checkin/"
OUT = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), "qr")
os.makedirs(OUT, exist_ok=True)


def build(url, ec, box, border):
    q = qrcode.QRCode(version=None, error_correction=ec, box_size=box, border=border)
    q.add_data(url)
    q.make(fit=True)
    img = q.make_image(fill_color="#14110f", back_color="#ffffff")
    return q, img


# 打印用：每模块 20px，四边静区 4 模块，M 级纠错（抗污损又不至于太密）
q, img = build(URL, ERROR_CORRECT_M, 20, 4)
p1 = os.path.join(OUT, "checkin-qr-print.png")
img.save(p1)

# 屏幕/微信群用：小一点
q2, img2 = build(URL, ERROR_CORRECT_M, 8, 4)
p2 = os.path.join(OUT, "checkin-qr-screen.png")
img2.save(p2)

print("版本 v%d，模块 %dx%d 级纠错" % (q.version, q.modules_count, q.modules_count))
print("打印版 %s  %dx%d px" % (p1, img.size[0], img.size[1]))
print("屏幕版 %s  %dx%d px" % (p2, img2.size[0], img2.size[1]))
print("内容：%s" % URL)

# 校验：重新解码一遍，确认扫得出原串
try:
    from PIL import Image

    print("校验：", end="")
    ok = True
    for path in (p1, p2):
        try:
            from pyzbar.pyzbar import decode  # 可选依赖
        except ImportError:
            print("(未装 pyzbar，跳过解码校验)")
            ok = None
            break
        res = decode(Image.open(path))
        if not res or res[0].data.decode() != URL:
            ok = False
    if ok:
        print("解码一致")
except Exception as exc:
    print("跳过（%s）" % exc)
