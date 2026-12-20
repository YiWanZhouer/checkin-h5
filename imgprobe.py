#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""查看图片尺寸，并按需生成网页用副本。用法：python3 imgprobe.py <源图> [输出] [最长边]"""
import sys

from PIL import Image

src = sys.argv[1]
print("源图:", src)
im = Image.open(src)
print("尺寸:", im.size, "模式:", im.mode)

if len(sys.argv) > 2:
    out = sys.argv[2]
    max_side = int(sys.argv[3]) if len(sys.argv) > 3 else 480
    im = im.convert("RGB")
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.LANCZOS)
    im.save(out, "JPEG", quality=88, optimize=True)
    print("输出:", out, im.size)
