# -*- coding: utf-8 -*-
"""16bit PNG 解码器（纯 Python + zlib，不依赖 Pillow / imagecodecs）。

为什么自写：Pillow 的 PNG 解码器读 16bit RGB PNG 时只保留 8bit（其内部按 8bit 通道
存储），信息无法恢复；imagecodecs 能读但体积太大（约 46MB，exe 会翻倍）。
PNG 容器结构简单：IHDR + IDAT（zlib 压缩的过滤行）+ IEND，自己解析即可保真。

支持范围（其余返回 None，调用方回退 Pillow 8bit 路径）：
  - bit depth 16
  - color type 0（灰度）/ 2（RGB）/ 4（灰度+alpha）/ 6（RGBA）
  - interlace 0（非隔行）
  - 行过滤器 0/1/2/3/4（PNG 规范全集）
"""
import struct
import zlib

import numpy as np

_PNG_SIG = b'\x89PNG\r\n\x1a\n'


def _iter_chunks(data):
    pos = 8
    n = len(data)
    while pos + 12 <= n:
        ln = struct.unpack('>I', data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        payload = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        yield typ, payload


def _unfilter(raw, H, W, bpp):
    """还原 PNG 行过滤器，返回 (H, stride) uint8 数组（stride = W*bpp）。"""
    stride = W * bpp
    need = H * (stride + 1)
    if len(raw) < need:
        raise ValueError('PNG 图像数据不足：期望 %d 字节，实际 %d' % (need, len(raw)))
    out = np.zeros((H, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    pos = 0
    for y in range(H):
        ftype = raw[pos]
        pos += 1
        row = np.frombuffer(raw[pos:pos + stride], np.uint8).astype(np.int32).copy()
        pos += stride
        if ftype == 0:                       # None
            pass
        elif ftype == 1:                     # Sub：按「相位」累加（i 与 i-bpp 同相位）
            arr = row.reshape(-1, bpp)
            row = (np.cumsum(arr, axis=0, dtype=np.int64) & 0xFF).astype(np.int32).reshape(-1)
        elif ftype == 2:                     # Up
            row = (row + prev) & 0xFF
        elif ftype == 3:                     # Average（逐字节，行内顺序依赖）
            b = prev
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + int(b[i])) >> 1)) & 0xFF
        elif ftype == 4:                     # Paeth（逐字节，行内顺序依赖）
            b = prev
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                bi = int(b[i])
                c = int(b[i - bpp]) if i >= bpp else 0
                p = a + bi - c
                pa = abs(p - a)
                pb = abs(p - bi)
                pc = abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (bi if pb <= pc else c)
                row[i] = (row[i] + pr) & 0xFF
        else:
            raise ValueError('未知 PNG 行过滤器 %d' % ftype)
        out[y] = row
        prev = row
    return out


def read_png16(path):
    """读 16bit PNG → (uint16 ndarray, nch, warnings)；非 16bit/不支持返回 None。

    ndarray 形状 (H, W, nch)，nch = 1/2/3/4（灰度 / 灰度+alpha / RGB / RGBA）。
    """
    try:
        with open(path, 'rb') as fh:
            data = fh.read()
    except Exception:
        return None
    if not data.startswith(_PNG_SIG):
        return None
    ihdr = None
    idat = []
    for typ, payload in _iter_chunks(data):
        if typ == b'IHDR':
            ihdr = payload
        elif typ == b'IDAT':
            idat.append(payload)
        elif typ == b'IEND':
            break
    if ihdr is None or len(ihdr) < 13 or not idat:
        return None
    try:
        W, H, bd, ct, comp, filt, inter = struct.unpack('>IIBBBBB', ihdr[:13])
    except Exception:
        return None
    if bd != 16 or comp != 0 or filt != 0 or inter != 0:
        return None
    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(ct)
    if channels is None:
        return None
    try:
        raw = zlib.decompress(b''.join(idat))
        out = _unfilter(raw, H, W, 2 * channels)          # 16bit = 每样本 2 字节
    except Exception:
        return None
    a = out.reshape(H, W, channels * 2)
    px = ((a[..., 0::2].astype(np.uint16) << 8) | a[..., 1::2].astype(np.uint16))
    return px, channels, []
