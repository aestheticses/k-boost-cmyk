# -*- coding: utf-8 -*-
"""最小 PSD 写入器（8BPS v1）—— CMYK + 图层透明，不经 Photoshop。

为什么自己写：pytoshop 写出的 PSD Photoshop 打开错色/全黑（通道顺序与合成数据不可控），
而 PS 脚本方案每次都要启动 Photoshop（批量时慢、易被占用、易崩）。

结构（与 Photoshop 保存的文档同构）：
  Header: channels=5（有透明）/ 4（无透明）, depth=8, mode=4(CMYK)
  Color Mode Data: 空
  Image Resources: ICC profile（resource 1039）
  Layer and Mask Info: 1 个普通图层，通道 id 顺序 = 0,1,2,3(C,M,Y,K) + -1(alpha)
  Image Data: 5 个平面（C,M,Y,K 反相存储 + alpha 不反相）；无透明时退化为 4 个平面

注意：有透明时合成图段含 alpha（header channels=5），与 Photoshop 保存的透明 CMYK 文档
一致——PS / InDesign / 只读合成图的下游都能直接拿到 alpha；无透明时 channels=4
（PS 对不透明文档同样不存 alpha 通道）。

压缩：默认 RLE（PackBits）。逐行独立编码，行内自适应：
  - 细节多的行 → 全 literal 快路径（合法 PackBits，几乎不膨胀）
  - 平坦行 → 精细 run 编码（大段重复压得很小）

用法：
    from psdwrite import write_psd
    write_psd('out.psd', cmyk01, alpha01, icc_bytes)   # cmyk01: (H,W,4) float 0..1
"""
import base64
import struct
import numpy as np

PSD_SIG = b'8BPS'
MODE_CMYK = 4

# 与 Photoshop「最大兼容（Maximize Compatibility）」保存的 PSD 同构的文档级 Image Resources。
# 取自 PS 最大兼容保存的透明 CMYK 文档（关闭最大兼容时 PS 不写 1006/1045）。
# InDesign 依据这些资源判断合成图/alpha 是否完整，缺失时会提示「未开启最佳兼容性」。
# 关键：1006 = Alpha Channel Names、1045 = Unicode Alpha Names、1036 = Alpha Identifiers。
_PSD_EXTRA_RESOURCES = (
    (1061, 'AAAAAAAAAAAAAAAAAAAAAA=='),
    (1062, 'AAAAAAAAAAAAAD+AAAA='),
    (1006, 'Bs24w/e2yA=='),
    (1045, 'AAAABJAPZg5epgAA'),
    (1077, 'AAAAAQAA//8AAAAAAAAAZAE='),
    (1053, 'AAAAAA=='),
    (1037, 'AAAAWg=='),
    (1049, 'AAAAHg=='),
    (1011, 'AAAAAAAAAAAB'),
    (10000, 'AAEAAAAAAAAAAg=='),
    (1013, 'AC9mZgABAGxmZgAGAAAAAAABAC9mZgABAKGZmgAGAAAAAAABADIAAAABAFoAAAAGAAAAAAABADUAAAABAC0AAAAGAAAAAAAB'),
    (1016, 'AAD/////////////////////////////A+gAAAAA/////////////////////////////wPoAAAAAP////////////////////////////8D6AAAAAD/////////////////////////////A+gAAA=='),
    (1024, 'AAA='),
    (1026, 'AAA='),
    (1072, 'AQ=='),
    (1069, 'AAEAAAAC'),
    (1032, 'AAAAAQAAAkAAAAJAAAAAAA=='),
    (1054, 'AAAAAA=='),
    (1050, 'AAAABgAAAAAAAAAAAAAC1gAAAtYAAAAFAGIAZQBuAGMAaAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAC1gAAAtYAAAAAAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAAAAAAQAAAAAQAAAAAAAG51bGwAAAACAAAABmJvdW5kc09iamMAAAABAAAAAAAAUmN0MQAAAAQAAAAAVG9wIGxvbmcAAAAAAAAAAExlZnRsb25nAAAAAAAAAABCdG9tbG9uZwAAAtYAAAAAUmdodGxvbmcAAALWAAAABnNsaWNlc1ZsTHMAAAABT2JqYwAAAAEAAAAAAAVzbGljZQAAABIAAAAHc2xpY2VJRGxvbmcAAAAAAAAAB2dyb3VwSURsb25nAAAAAAAAAAZvcmlnaW5lbnVtAAAADEVTbGljZU9yaWdpbgAAAA1hdXRvR2VuZXJhdGVkAAAAAFR5cGVlbnVtAAAACkVTbGljZVR5cGUAAAAASW1nIAAAAAZib3VuZHNPYmpjAAAAAQAAAAAAAFJjdDEAAAAEAAAAAFRvcCBsb25nAAAAAAAAAABMZWZ0bG9uZwAAAAAAAAAAQnRvbWxvbmcAAALWAAAAAFJnaHRsb25nAAAC1gAAAAN1cmxURVhUAAAAAQAAAAAAAG51bGxURVhUAAAAAQAAAAAAAE1zZ2VURVhUAAAAAQAAAAAABmFsdFRhZ1RFWFQAAAABAAAAAAAOY2VsbFRleHRJc0hUTUxib29sAQAAAAhjZWxsVGV4dFRFWFQAAAABAAAAAAAJaG9yekFsaWduZW51bQAAAA9FU2xpY2VIb3J6QWxpZ24AAAAHZGVmYXVsdAAAAAl2ZXJ0QWxpZ25lbnVtAAAAD0VTbGljZVZlcnRBbGlnbgAAAAdkZWZhdWx0AAAAC2JnQ29sb3JUeXBlZW51bQAAABFFU2xpY2VCR0NvbG9yVHlwZQAAAABOb25lAAAACXRvcE91dHNldGxvbmcAAAAAAAAACmxlZnRPdXRzZXRsb25nAAAAAAAAAAxib3R0b21PdXRzZXRsb25nAAAAAAAAAAtyaWdodE91dHNldGxvbmcAAAAA'),
    (1064, 'AAAAAj/wAAAAAAAA'),
    (1044, 'AAAAAg=='),
    (1036, 'AAAAAQAAAKAAAACgAAAB4AABLAAAAAPkABgAAf/Y/+0ADEFkb2JlX0NNAAL/7gAOQWRvYmUAZIAAAAAB/9sAhAAMCAgICQgMCQkMEQsKCxEVDwwMDxUYExMVExMYEQwMDAwMDBEMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMAQ0LCw0ODRAODhAUDg4OFBQODg4OFBEMDAwMDBERDAwMDAwMEQwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAz/wAARCACgAKADASIAAhEBAxEB/90ABAAK/8QBPwAAAQUBAQEBAQEAAAAAAAAAAwABAgQFBgcICQoLAQABBQEBAQEBAQAAAAAAAAABAAIDBAUGBwgJCgsQAAEEAQMCBAIFBwYIBQMMMwEAAhEDBCESMQVBUWETInGBMgYUkaGxQiMkFVLBYjM0coLRQwclklPw4fFjczUWorKDJkSTVGRFwqN0NhfSVeJl8rOEw9N14/NGJ5SkhbSVxNTk9KW1xdXl9VZmdoaWprbG1ub2N0dXZ3eHl6e3x9fn9xEAAgIBAgQEAwQFBgcHBgU1AQACEQMhMRIEQVFhcSITBTKBkRShsUIjwVLR8DMkYuFygpJDUxVjczTxJQYWorKDByY1wtJEk1SjF2RFVTZ0ZeLys4TD03Xj80aUpIW0lcTU5PSltcXV5fVWZnaGlqa2xtbm9ic3R1dnd4eXp7fH/9oADAMBAAIRAxEAPwDpUkklec5SSSSKlJJJJKUkkkkpSSSSSlJJJJKUkkkkpSSSSSlJJJJKUkkkkp//0OlSSSV9zlJJJJKUkkkkpSSSSSlJJJIKUkkkipSSSSClJJJIqUkkkkpSSSSSn//R6VJJJXnOUkkkipSSSSClJJJIqUkkkkpSSSSSlJJJJKUkkkgpSSSSKlJJJJKf/9LpUkklfc5SSSSSlJJJIKUkkkkpSSSSKlJJJJKUkkkkpSSSSClJJJIqUkkkkp//0+lSSSV9zlJJJJKUkkkgpSSSSKlJJJJKUkkkkpSSSSSlJJJJKUkkkkpSSSSCn//U6VJJJX3OUkkkgpSSSSKlJJJJKUkkkkpSSSSClJJJJKUkkkipSSSSClJJJIqf/9XpUkklfc5SSSSSlJJJIKUkkkipSSSSSlJJJIKUkkkkpSSSSKlJJJJKUkkkgp//1ulSSSV9zlJJJJKUkkkkpSSSSSlJJJIKUkkkipSSSSClJJJIqUkkkgpSSSSSn//X6VJJJX3OUkkkkpSSSSClJJJIqUkkkkpSSSSClJJJIqUkkkgpSSSSKlJJJJKf/9DpUkklfc5SSSSClJJJJKUkkkkpSSSSSlJJJIqUkkkkpSSSSSlJJJJKUkkkkp//2Q=='),
)


def _pascal(s, pad=4, enc='latin-1'):
    b = s.encode(enc, 'replace')[:255]
    out = bytes([len(b)]) + b
    if pad > 1:
        while len(out) % pad:
            out += b'\x00'
    return out


def _res(res_id, data, name=''):
    """Image Resource block: '8BIM' + id + Pascal name(pad2) + size + data(pad2)。"""
    b = b'8BIM' + struct.pack('>H', res_id) + _pascal(name, 2)
    b += struct.pack('>I', len(data)) + data
    if len(data) % 2:
        b += b'\x00'
    return b


def _literal(row):
    """全 literal 编码：每 128 字节一个 header(127)，合法 PackBits，速度最快。"""
    n = len(row)
    if n == 0:
        return b''
    full = (n // 128) * 128
    parts = []
    if full:
        blocks = np.ascontiguousarray(row[:full]).reshape(-1, 128)
        hdr = np.full((blocks.shape[0], 1), 127, np.uint8)
        parts.append(np.concatenate([hdr, blocks], axis=1).tobytes())
    rest = row[full:]
    if len(rest):
        parts.append(bytes([len(rest) - 1]) + rest.tobytes())
    return b''.join(parts)


def _rle_row_fine(row):
    """精细 PackBits：run 边界用 numpy 一次算好，再逐 run 输出。"""
    n = len(row)
    idx = np.flatnonzero(row[1:] != row[:-1]) + 1
    starts = np.concatenate(([0], idx))
    lens = np.diff(np.concatenate((starts, [n]))).astype(np.int64)
    vals = row[starts]
    out = bytearray()
    i = 0
    nrun = len(lens)
    while i < nrun:
        L = int(lens[i])
        if L >= 3:
            v = int(vals[i])
            while L > 0:
                k = min(L, 128)
                if k >= 3:
                    out.append(257 - k)
                    out.append(v)
                else:
                    out.append(k - 1)
                    out += bytes([v]) * k
                L -= k
            i += 1
        else:
            lit = bytearray()
            while i < nrun and lens[i] < 3:
                lit += bytes([int(vals[i])]) * int(lens[i])
                i += 1
                if len(lit) >= 128:
                    break
            for j in range(0, len(lit), 128):
                c = lit[j:j + 128]
                out.append(len(c) - 1)
                out += c
    return bytes(out)


def _rle_row(row):
    """行内自适应：变化多的行走 literal（快），变化少的行走精细 run（小）。"""
    n = len(row)
    if n == 0:
        return b''
    if n < 64:
        return _rle_row_fine(row)
    nch = int((row[1:] != row[:-1]).sum())
    if nch * 16 > n:          # 细节行：平均每 16 像素就有跳变
        return _literal(row)
    return _rle_row_fine(row)


def unpackbits_row(buf, n):
    """PackBits 解码（仅用于自测）。"""
    out = bytearray()
    i = 0
    while i < len(buf):
        h = buf[i]
        i += 1
        if h < 128:
            cnt = h + 1
            out += buf[i:i + cnt]
            i += cnt
        elif h > 128:
            cnt = 257 - h
            out += bytes([buf[i]]) * cnt
            i += 1
    return bytes(out[:n])


def _chan_block(plane, compress):
    """单通道「compression + 行长度表 + 数据」块。供单通道调试/自测；
    主流程 build_psd 内联同一套编码（图层与合成图共用一次行编码结果）。"""
    H = plane.shape[0]
    if compress == 0:
        return struct.pack('>H', 0) + np.ascontiguousarray(plane, np.uint8).tobytes()
    rows = [_rle_row(plane[y]) for y in range(H)]
    table = b''.join(struct.pack('>H', len(r)) for r in rows)
    return struct.pack('>H', 1) + table + b''.join(rows)


def _res_dpi(dpi):
    """Image Resource 1005 ResolutionInfo：hRes(16.16) hUnit widthUnit vRes vUnit heightUnit。"""
    v = int(round(float(dpi) * 65536))
    return struct.pack('>IHHIHH', v, 1, 1, v, 1, 1)


def build_psd(cmyk8, alpha8, icc_bytes=None, name='CMYK', compress=1, dpi=300, depth=8):
    """构建 PSD 字节流。

    depth=8:  cmyk8 (H,W,4) uint8、alpha8 (H,W) uint8（255=不透明）；
    depth=16: cmyk8/alpha8 为 uint16（65535=不透明）。PSD 规范 16bit 不支持 RLE，
              自动用 raw（compression=0）并且样本按 big-endian 存储。
    """
    if depth == 16:
        cmyk = np.ascontiguousarray(cmyk8, np.uint16)
        alpha = np.ascontiguousarray(alpha8, np.uint16)
        full = 65535
        compress = 0                      # 16bit PSD 只能 raw（或 ZIP，这里用 raw）
    else:
        cmyk = np.ascontiguousarray(cmyk8, np.uint8)
        alpha = np.ascontiguousarray(alpha8, np.uint8)
        full = 255
    H, W = alpha.shape
    assert cmyk.shape == (H, W, 4), (cmyk.shape, (H, W, 4))

    # 与 Photoshop 保存的文档同构：有透明 → 合成图（Image Data 段）为 5 通道
    # （C,M,Y,K + alpha）；无透明 → 4 通道（PS 对不透明文档同样不存 alpha 通道）。
    # 图层通道 ID 顺序必须与 PSD 规范/Photoshop 一致：0,1,2,3 = C,M,Y,K，-1 = alpha 在最后。
    # 修 v1.3.0 及之前：写成 [-1,0,1,2,3] 会把合成图的 A 当 C、C 当 M……下游（InDesign /
    # psd-tools / 系统预览）读合成图时颜色全错（实测纯黑读成纯白）。Photoshop 按通道 ID
    # 解析图层，所以错序在 PS 里看不出来，问题一直隐身。
    has_alpha = bool(np.any(alpha < full))
    n_syn = 5 if has_alpha else 4     # 合成图通道数（与 PS 一致）
    # 关键：PSD 里 CMYK 通道是**反相存储**的（满值 = 0% 墨量）。
    # 不反相 → PS 打开后颜色正好相反（白变黑、青变红）。alpha 不反相。
    inv = full - cmyk
    # 合成图（Image Data 段）通道顺序 = C,M,Y,K(,alpha)
    planes_syn = [inv[..., 0], inv[..., 1], inv[..., 2], inv[..., 3]]
    if has_alpha:
        planes_syn.append(alpha)
    # 图层通道顺序与 Photoshop 一致：有透明时 alpha(-1) 排第一，其余 0,1,2,3
    if has_alpha:
        chan_ids = [-1, 0, 1, 2, 3]
        planes_layer = [alpha, inv[..., 0], inv[..., 1], inv[..., 2], inv[..., 3]]
    else:
        chan_ids = [0, 1, 2, 3]
        planes_layer = planes_syn
    n_layer = len(chan_ids)

    # 图层通道：每平面「表+数据」；合成图：全部行计数先排、再全部数据
    if depth == 16:
        # 16bit：raw，样本 big-endian
        def _be(p):
            return np.ascontiguousarray(p, dtype='>u2').tobytes()
        blocks = [struct.pack('>H', 0) + _be(p) for p in planes_layer]
        img = struct.pack('>H', 0) + b''.join(_be(p) for p in planes_syn)
    elif compress == 0:
        blocks = [struct.pack('>H', 0) + np.ascontiguousarray(p, np.uint8).tobytes()
                  for p in planes_layer]
        img = struct.pack('>H', 0) + b''.join(
            np.ascontiguousarray(p, np.uint8).tobytes() for p in planes_syn)
    else:
        layer_rows = [[_rle_row(p[y]) for y in range(H)] for p in planes_layer]
        chan_table = [b''.join(struct.pack('>H', len(r)) for r in rows) for rows in layer_rows]
        chan_data = [b''.join(rows) for rows in layer_rows]
        blocks = [struct.pack('>H', 1) + chan_table[i] + chan_data[i]
                  for i in range(n_layer)]
        # PSD 规范：image data 的 RLE 是「所有行（rows×channels）的字节计数先全部排列，再全部数据」
        syn_rows = [[_rle_row(p[y]) for y in range(H)] for p in planes_syn]
        all_rows = [r for rows in syn_rows for r in rows]
        img = struct.pack('>H', 1)
        img += b''.join(struct.pack('>H', len(r)) for r in all_rows)
        img += b''.join(all_rows)

    # 图层记录
    rec = struct.pack('>4i', 0, 0, H, W)
    rec += struct.pack('>H', len(chan_ids))
    for cid, blk in zip(chan_ids, blocks):
        rec += struct.pack('>hI', cid, len(blk))
    rec += b'8BIM' + b'norm'
    rec += struct.pack('>BBBB', 255, 0, 0, 0)      # opacity, clipping, flags, filler
    extra = struct.pack('>I', 0)                   # layer mask data
    extra += struct.pack('>I', 0)                  # blending ranges
    extra += _pascal(name, 4)
    rec += struct.pack('>I', len(extra)) + extra

    # Layer count 为负 = 「第一个 alpha 通道是合并结果（合成图）的透明数据」。
    # PS 保存透明文档时写负数，打开时因此不把它当独立 Alpha 通道显示（透明体现在图层）；
    # 写正数会让 PS 把合成图的 alpha 当成文档 Alpha 通道，打开可见多出的通道。
    layer_info = struct.pack('>h', -1 if has_alpha else 1) + rec + b''.join(blocks)
    if len(layer_info) % 2:
        layer_info += b'\x00'
    # Layer and Mask Information 是「长度前缀 + body」：body = layer info + global mask info
    lm_body = struct.pack('>I', len(layer_info)) + layer_info
    lm_body += struct.pack('>I', 0)                # global layer mask info（空）
    if len(lm_body) % 2:
        lm_body += b'\x00'
    layer_and_mask = struct.pack('>I', len(lm_body)) + lm_body

    # 头
    hdr = PSD_SIG + struct.pack('>H', 1) + b'\x00' * 6
    hdr += struct.pack('>HIIHH', n_syn, H, W, depth, MODE_CMYK)
    color_mode = struct.pack('>I', 0)

    res = b''
    if icc_bytes:
        res += _res(1039, icc_bytes, '')
    res += _res(1005, _res_dpi(dpi), '')
    # 与 PS 最大兼容保存同构的文档级资源（InDesign 靠 1006/1045/1036 判断合成图完整性）
    for _rid, _b64 in _PSD_EXTRA_RESOURCES:
        res += _res(_rid, base64.b64decode(_b64), '')
    if len(res) % 2:
        res += b'\x00'
    resources = struct.pack('>I', len(res)) + res

    return hdr + color_mode + resources + layer_and_mask + img


def write_psd(path, cmyk01, alpha01, icc_bytes=None, name='CMYK', compress=1, dpi=300):
    """cmyk01: (H,W,4) float 0..1 或 uint8；alpha01: (H,W) float 0..1 或 uint8。"""
    cmyk01 = np.asarray(cmyk01)
    alpha01 = np.asarray(alpha01)
    cmyk8 = (cmyk01 if cmyk01.dtype == np.uint8
             else (np.clip(cmyk01, 0, 1) * 255.0).round().astype(np.uint8))
    alpha8 = (alpha01 if alpha01.dtype == np.uint8
              else (np.clip(alpha01, 0, 1) * 255.0).round().astype(np.uint8))
    data = build_psd(cmyk8, alpha8, icc_bytes, name, compress, dpi)
    with open(path, 'wb') as f:
        f.write(data)


def write_psd16(path, cmyk16, alpha16, icc_bytes=None, name='CMYK', dpi=300):
    """16bit CMYK+alpha PSD（uint16 输入，raw 压缩，PSD 16bit 同构；不降位）。"""
    cmyk16 = np.ascontiguousarray(cmyk16, np.uint16)
    alpha16 = np.ascontiguousarray(alpha16, np.uint16)
    data = build_psd(cmyk16, alpha16, icc_bytes, name, 0, dpi, depth=16)
    with open(path, 'wb') as f:
        f.write(data)
    return len(data)
