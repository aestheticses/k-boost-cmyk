# -*- coding: utf-8 -*-
"""PSD 读取器（只读合成图 / Image Data 段）—— 不需要 Photoshop。

为什么不用「合成图层」：PSD 保存时 Photoshop 已经把图层合成好写在 Image Data 段里，
这份数据**就是 PS flatten 的结果**（实测与 PS 拼合导出的 TIFF 逐像素相同，ΔE=0）。
psd-tools 的 composite() 会重走一遍合成 + 自己把 CMYK 转成 RGB（非 ICC），
所以对 CMYK 图有 ~2 的 ΔE 偏差。直接读合成图就没有这个问题。

两个必须知道的 PSD 事实：
- **CMYK 通道是反相存储的**（255 = 0% 墨量），读出来要 `255 - x` 才是真实墨量。
- 8bit 只有 raw(0) / RLE(1)；ZIP(2/3) 只在 16/32bit 出现。

用法：
    from psdread import read_composite
    px, mode, depth, icc, ch = read_composite('a.psd')   # px: (H,W,ch) uint8/uint16
"""
import struct
import zlib
import numpy as np

MODE_BITMAP, MODE_GRAY, MODE_RGB, MODE_CMYK = 0, 1, 3, 4


def _u16(b, o):
    return struct.unpack('>H', b[o:o + 2])[0]


def _u32(b, o):
    return struct.unpack('>I', b[o:o + 4])[0]


def _u64(b, o):
    return struct.unpack('>Q', b[o:o + 8])[0]


def _parse_icc(res, start, length):
    """在 Image Resources 段里找 ICC（id 1039）。"""
    pos = start
    end = start + length
    while pos + 12 <= end:
        if res[pos:pos + 4] != b'8BIM':
            break
        rid = _u16(res, pos + 4)
        nlen = res[pos + 6]
        npad = 1 + nlen
        if npad % 2:
            npad += 1
        size = _u32(res, pos + 6 + npad)
        body = pos + 10 + npad
        if rid == 1039:
            return res[body:body + size]
        pos = body + size + (size % 2)
    return None


def _decode_channel(data, ch_count, H, W, depth, version, comp):
    """返回 (ch_count, H, W) 的 planar 数组。"""
    bpc = depth // 8
    row_bytes = W * bpc
    if comp == 0:
        need = ch_count * H * row_bytes
        if len(data) < need:
            raise ValueError('raw 数据不足: %d < %d' % (len(data), need))
        raw = data[:need]
    elif comp == 1:
        from psd_tools import compression as PSC     # Cython 版 PackBits，14MP 约 0.3s
        raw = PSC.decode_rle(data, W, H * ch_count, depth, version)
    elif comp in (2, 3):
        raw = zlib.decompress(data)
        if comp == 3:                                 # ZIP + prediction
            raise NotImplementedError('ZIP with prediction 暂不支持')
    else:
        raise ValueError('未知压缩方式 %d' % comp)
    if depth == 8:
        arr = np.frombuffer(raw, np.uint8)
    else:
        arr = np.frombuffer(raw, '>u2').astype(np.uint16)
    return arr.reshape(ch_count, H, W)


def read_size(path):
    """只读文件头取 (H, W)，用于并行调度估算，不碰像素（比 psd-tools 快几十倍）。"""
    with open(path, 'rb') as f:
        head = f.read(26)
    if len(head) < 26 or head[:4] != b'8BPS':
        raise ValueError('不是 PSD/PSB 文件')
    ch, H, W, depth, mode = struct.unpack('>HIIHH', head[12:26])
    return H, W


def read_dpi(path):
    """读 Image Resource 1005（ResolutionInfo）的水平分辨率，单位 ppi。读不到返回 None。"""
    with open(path, 'rb') as f:
        head = f.read(26)
        if len(head) < 26 or head[:4] != b'8BPS':
            return None
        version = _u16(head, 4)
        off = 26
        cmlen = _u32(head, 8) if version == 1 else _u64(head, 8)
        f.seek(off + (4 if version == 1 else 8) + cmlen)
        raw = f.read(4 if version == 1 else 8)
        if len(raw) < 4:
            return None
        rlen = _u32(raw, 0) if version == 1 else _u64(raw, 0)
        buf = f.read(min(rlen, 8_000_000))
    pos = 0
    end = len(buf)
    while pos + 12 <= end:
        if buf[pos:pos + 4] != b'8BIM':
            break
        rid = _u16(buf, pos + 4)
        nlen = buf[pos + 6]
        npad = 1 + nlen
        if npad % 2:
            npad += 1
        size = _u32(buf, pos + 6 + npad)
        body = pos + 10 + npad
        if rid == 1005 and size >= 8:
            hres = struct.unpack('>I', buf[body:body + 4])[0]
            return hres / 65536.0
        pos = body + size + (size % 2)
    return None


def read_composite(path, undo_invert=True, flatten_white=True):
    """读 PSD 的合成图（Image Data 段）。

    返回 (pixels, mode, depth, icc_bytes, channels)
      pixels: (H, W, channels)，8/16bit；CMYK 模式已把反相还原成正墨量
      flatten_white: 合成图带 alpha 时按白底拼合（等价 PS 的 Flatten），CMYK 白=0 墨
    """
    with open(path, 'rb') as f:
        data = f.read()
    if data[:4] != b'8BPS':
        raise ValueError('不是 PSD/PSB 文件')
    version = _u16(data, 4)
    ch, H, W, depth, mode = struct.unpack('>HIIHH', data[12:26])
    pos = 26
    # Color Mode Data
    cmlen = _u32(data, pos) if version == 1 else _u64(data, pos)
    pos += (4 if version == 1 else 8) + cmlen
    # Image Resources
    rlen = _u32(data, pos) if version == 1 else _u64(data, pos)
    pos += (4 if version == 1 else 8)
    icc = _parse_icc(data, pos, rlen)
    pos += rlen
    # Layer and Mask Information（跳过，不合成图层）
    lmlen = _u32(data, pos) if version == 1 else _u64(data, pos)
    pos += (4 if version == 1 else 8) + lmlen
    # Image Data
    comp = _u16(data, pos)
    pos += 2
    arr = _decode_channel(data[pos:], ch, H, W, depth, version, comp)
    px = np.transpose(arr, (1, 2, 0))
    maxv = 255 if depth == 8 else 65535
    base = {MODE_CMYK: 4, MODE_RGB: 3, MODE_GRAY: 1}.get(mode, ch)
    if mode == MODE_CMYK and undo_invert:
        # PSD 的 CMYK 是反相存储（255 = 0% 墨），换回正墨量。
        # 只反相颜色通道：alpha 通道也是 0~255 正存储，一起反相会把 alpha 翻成
        # 255-alpha，flatten_white 时整图被乘成 0（实测读回 [0,0,0,0]）。
        px = px.copy()
        px[..., :base] = maxv - px[..., :base]
    if flatten_white and ch > base:
        alpha = px[..., base].astype(np.float32) / maxv
        color = px[..., :base].astype(np.float32) * alpha[..., None]
        if mode != MODE_CMYK:
            color += maxv * (1.0 - alpha[..., None])
        px = np.clip(color, 0, maxv).round().astype(np.uint8 if depth == 8 else np.uint16)
        ch = base
    return px, mode, depth, icc, ch
