# -*- coding: utf-8 -*-
"""ICC profile 工具：校验 / 指纹 / 同族判定。

用途：
- `build_lut.py` 在用你的 ICC 构建 LUT 前先校验一遍，给出人话的错误提示；
- 用指纹（md5）给 LUT 缓存目录命名，换 ICC 不会误用旧 LUT；
- 同族判定：源 CMYK 图的 profile 和目标 profile 的 A2B 差得够近时，可以走 E 方案
  （直接保留原 K，不重分色）。

用法：
    python icc_tools.py 某个.icc
"""
import os
import sys
import hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import numpy as np


def md5_of(path):
    h = hashlib.md5()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def portable_path(path, roots):
    """把绝对路径尽量写成可移植形式（不泄露用户名、换机器仍可解析）。

    在 roots 之一内部 → 相对该 root 的 POSIX 路径（如 scripts/JapanColor2001Coated.icc）；
    否则 → 仅文件名（配合 md5 仍能识别是哪个 ICC）。
    """
    if not path:
        return ''
    p = os.path.abspath(path)
    for r in roots:
        if not r:
            continue
        r = os.path.abspath(r)
        try:
            rel = os.path.relpath(p, r)
        except ValueError:
            continue
        if rel and not rel.startswith('..'):
            return rel.replace(os.sep, '/')
    return os.path.basename(p)


def resolve_icc(icc_meta, roots):
    """从 LUT meta 的 icc 段解析可用的 ICC 绝对路径（可移植，不依赖构建机路径）。

    meta 里的 `path` 可能是相对路径（v1.3.7 起）或旧版绝对路径；`name` 是文件名。
    依次尝试：
      1. path 为绝对路径且存在；
      2. path 为相对路径 → 相对每个 root 及其上一级解析；
      3. name（或 path 的 basename）→ 在每个 root 的 . / .. / scripts / ../scripts 下找。
    找到返回绝对路径，否则 None。
    """
    d = icc_meta or {}
    path = (d.get('path') or '').strip()
    name = (d.get('name') or '').strip() or (os.path.basename(path) if path else '')
    cands = []
    if path:
        if os.path.isabs(path):
            cands.append(path)
        else:
            for r in roots:
                if not r:
                    continue
                cands.append(os.path.join(r, path))
                cands.append(os.path.join(r, '..', path))
    if name:
        for r in roots:
            if not r:
                continue
            for sub in ('.', '..', 'scripts', os.path.join('..', 'scripts')):
                cands.append(os.path.join(r, sub, name))
    seen = set()
    for c in cands:
        try:
            c = os.path.abspath(c)
        except Exception:
            continue
        if c in seen:
            continue
        seen.add(c)
        if os.path.isfile(c):
            return c
    return None


def describe(path):
    """返回 ICC 的基本信息（不依赖 lcms 也能跑；失败时字段为 None）。"""
    from lcms16 import LCMS
    info = {'path': os.path.abspath(path), 'size': os.path.getsize(path), 'md5': md5_of(path)}
    lc = LCMS()
    try:
        h = lc.open(path)
        info['ok'] = True
        info['color_space'] = lc.color_space(h)
        info['desc'] = lc.desc(h)
    except Exception as e:
        info['ok'] = False
        info['error'] = repr(e)
        info['color_space'] = None
        info['desc'] = None
    return info


def validate(path):
    """校验能否作为**目标 CMYK profile** 使用。返回 (ok, [消息])。"""
    msgs = []
    if not os.path.isfile(path):
        return False, ['文件不存在：%s' % path]
    if os.path.getsize(path) < 128:
        return False, ['文件太小，不像 ICC profile（%d 字节）' % os.path.getsize(path)]
    info = describe(path)
    if not info.get('ok'):
        return False, ['无法解析：%s（不是合法 ICC，或缺少 lcms2 运行时）' % info.get('error')]
    cs = info.get('color_space')
    if cs != 'CMYK':
        msgs.append('[错误] 这是 %s profile，本工具需要 **CMYK 打印机 profile**' % cs)
        return False, msgs
    # 目标 profile 必须有 B2A（Lab→CMYK），否则无法分色
    from lcms16 import LCMS, TYPE_LAB16, TYPE_CMYK16
    lc = LCMS()
    try:
        h = lc.open(path)
        lc.xform(lc.h_lab, TYPE_LAB16, h, TYPE_CMYK16)
    except Exception as e:
        return False, ['[错误] 缺少 B2A（Lab→CMYK）表，不能当目标 profile：%r' % e]
    if not info.get('desc'):
        msgs.append('[提示] profile 没有描述名，按文件名处理')
    return True, msgs


def a2b_median_delta(icc_a, icc_b, n=9):
    """两个目标 profile 的 A2B 中位差（ΔE00 近似用 ΔLab 欧氏距离）。

    同族判定用：< 1.0 视为同族（源 CMYK 数字可以直接保留）。
    """
    from lcms16 import LCMS
    from kboost import KBooster
    lc = LCMS()
    grid = np.stack(np.meshgrid(*([np.linspace(0.0, 1.0, n)] * 4), indexing='ij'), -1).reshape(-1, 4)
    ka = KBooster(lc, icc_a, icc_a)
    kb_ = KBooster(lc, icc_b, icc_b)
    d = np.linalg.norm(ka._cmyk2lab(grid) - kb_._cmyk2lab(grid), axis=1)
    return float(np.median(d)), ka.cmax_source, kb_.cmax_source


def recommend_ink_limits(desc):
    """按印刷条件推荐 TAC 上限 / K 上限（启发式，基于 profile 描述名）。

    返回 (tac_pct, k_max_pct, reason)。用户可以在构建时覆盖。
    依据是各标准的常规油墨总量：Japan Color 2001 Coated 330~350%，美国 SWOP/GRACoL
    300~320%，欧洲 FOGRA/ISO 300~330%，非涂布纸更低。
    """
    d = (desc or '').lower()
    # 注意顺序：uncoated 必须先判，否则会被 "coated" 先命中
    if any(k in d for k in ('uncoated', 'newsprint', 'snap', 'paper')):
        if 'newsprint' in d or 'snap' in d:
            return 300, 88, '非涂布/新闻纸类 → 保守 300% / K 88%'
        return 300, 88, '非涂布纸 → TAC 300% / K 88%（暗部易糊）'
    if any(k in d for k in ('swop', 'us web', 'usweb', 'gracol')):
        return 300, 90, '美国 SWOP / GRACoL → TAC 300% / K 90%'
    if 'japan' in d:
        return 330, 93, 'Japan Color → TAC 330% / K 93%'
    if any(k in d for k in ('fogra', 'iso', 'pso', 'coated', 'eci')):
        return 330, 93, '欧洲 FOGRA/ISO/PSO 涂布纸 → TAC 330% / K 93%'
    return 300, 90, '未识别的印刷条件 → 取保守值 300% / K 90%（可用 --tac/--kmax 覆盖）'


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    p = sys.argv[1]
    info = describe(p)
    print('文件   :', info['path'])
    print('大小   : %.1f KB' % (info['size'] / 1024.0))
    print('md5    :', info['md5'])
    print('色彩空间:', info['color_space'])
    print('描述   :', info['desc'])
    ok, msgs = validate(p)
    for m in msgs:
        print('        ', m)
    print('可作为目标 profile:', '是' if ok else '否')
    return 0 if ok else 2


if __name__ == '__main__':
    sys.exit(main())
