# -*- coding: utf-8 -*-
"""
make_icon.py —— 生成 app.ico（纯标准库，不依赖 Pillow）
=======================================================
PyInstaller 需要一个 .ico。这里直接按 ICO/BMP 规范拼字节：
多尺寸（16/32/48/64/128/256）32 位带 alpha，Windows 各场景都能取到合适的尺寸。

图案：深蓝渐变圆角方块 + 白色播放三角 + 底部进度条，
和"视频课程 + 进度"这个主题对得上，16px 下也不会糊成一团。
"""

import math
import os
import struct

SIZES = [16, 32, 48, 64, 128, 256]
BG_TOP = (37, 99, 235)      # #2563eb
BG_BOT = (15, 23, 42)       # #0f172a
FG = (255, 255, 255)


def _clamp01(v):
    return 0.0 if v < 0 else (1.0 if v > 1 else v)


def _rounded_alpha(x, y, w, h, r):
    """圆角矩形的覆盖率（1px 抗锯齿）。"""
    qx = abs(x - w / 2.0) - (w / 2.0 - r)
    qy = abs(y - h / 2.0) - (h / 2.0 - r)
    outside = math.hypot(max(qx, 0.0), max(qy, 0.0))
    inside = min(max(qx, qy), 0.0)
    d = outside + inside - r
    return _clamp01(0.5 - d)


def _in_tri(px, py, ax, ay, bx, by, cx, cy):
    d1 = (px - bx) * (ay - by) - (ax - bx) * (py - by)
    d2 = (px - cx) * (by - cy) - (bx - cx) * (py - cy)
    d3 = (px - ax) * (cy - ay) - (cx - ax) * (py - ay)
    neg = (d1 < 0) or (d2 < 0) or (d3 < 0)
    pos = (d1 > 0) or (d2 > 0) or (d3 > 0)
    return not (neg and pos)


def render(size):
    """返回 size*size 的 RGBA 像素（行优先，顶行在前）。"""
    w = h = size
    radius = size * 0.22
    # 播放三角（视觉重心略偏右）
    cx0, cy0 = size * 0.41, size * 0.31
    cx1, cy1 = size * 0.41, size * 0.69
    cx2, cy2 = size * 0.71, size * 0.50
    # 底部进度条
    bar_y0, bar_y1 = size * 0.845, size * 0.885
    bar_x0, bar_x1 = size * 0.24, size * 0.58
    px = []
    for y in range(h):
        row = []
        t = y / max(1, h - 1)
        base = tuple(int(BG_TOP[i] + (BG_BOT[i] - BG_TOP[i]) * t) for i in range(3))
        for x in range(w):
            a_bg = _rounded_alpha(x + 0.5, y + 0.5, w, h, radius)
            if a_bg <= 0.001:
                row.append((0, 0, 0, 0))
                continue
            r, g, b = base
            # 三角
            if _in_tri(x + 0.5, y + 0.5, cx0, cy0, cx1, cy1, cx2, cy2):
                r, g, b = FG
            # 进度条
            elif bar_y0 <= y + 0.5 <= bar_y1 and bar_x0 <= x + 0.5 <= bar_x1:
                r, g, b = FG[0], FG[1], FG[2]
            row.append((r, g, b, int(a_bg * 255)))
        px.append(row)
    return px


def bmp_entry(size):
    """一帧 32bpp BMP（ICO 内的 DIB）：BITMAPINFOHEADER + BGRA + AND 掩码。"""
    px = render(size)
    hdr = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0,
                      size * size * 4, 0, 0, 0, 0)
    pixels = []
    for y in range(size - 1, -1, -1):          # BMP 自下而上
        for x in range(size):
            r, g, b, a = px[y][x]
            pixels.append(struct.pack("<BBBB", b, g, r, a))
    mask_stride = ((size + 31) // 32) * 4
    mask = b"\x00" * (mask_stride * size)      # alpha 通道已足够，掩码全零
    return hdr + b"".join(pixels) + mask


def build(path="app.ico"):
    frames = [bmp_entry(s) for s in SIZES]
    offset = 6 + 16 * len(SIZES)
    entries, blobs = b"", []
    for s, data in zip(SIZES, frames):
        entries += struct.pack("<BBBBHHII",
                               0 if s >= 256 else s,   # 256 记 0
                               0 if s >= 256 else s,
                               0, 0, 1, 32, len(data), offset)
        offset += len(data)
        blobs.append(data)
    with open(path, "wb") as fh:
        fh.write(struct.pack("<HHH", 0, 1, len(SIZES)))
        fh.write(entries)
        for b in blobs:
            fh.write(b)
    return path


if __name__ == "__main__":
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.ico")
    build(out)
    print("生成 %s  (%d 字节, 尺寸 %s)" % (out, os.path.getsize(out), SIZES))
