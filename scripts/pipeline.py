# -*- coding: utf-8 -*-
"""颜色管线工具：PCHIP 提亮曲线 + 部分色域压缩（R2）+ Cmax 查表。

从旧批处理脚本 batch_all_formats.py 里抽出的纯工具部分（2026-12-01）。
这里**没有**任何批处理入口：文件扫描、排除清单、mp.Pool 全部移除，
批处理统一走 core.process_files_parallel()。
"""
import os
import sys
import numpy as np
from lcms16 import LCMS
from kboost import KBooster, SRGB_PATH


def find_resource(name):
    """在开发目录 / PyInstaller 打包目录里找资源文件。

    打包后本模块被放进 _internal/，而资源在 _internal/scripts/，
    不能用 __file__ 直接拼（v4.8 踩过：FileNotFoundError JapanColor2001Coated.icc）。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    mp = getattr(sys, '_MEIPASS', '')
    bases = [here, os.path.join(here, 'scripts')]
    if mp:
        bases += [mp, os.path.join(mp, 'scripts')]
    bases.append(os.path.join(os.path.dirname(sys.executable), 'scripts'))
    for b in bases:
        p = os.path.join(b, name)
        if os.path.exists(p):
            return p
    return os.path.join(here, name)


HERE = os.path.dirname(os.path.abspath(__file__))
JC = find_resource('JapanColor2001Coated.icc')      # 目标印刷 profile（技能自带）

_ICC_BYTES = None


def icc_bytes():
    """惰性读目标 ICC（模块导入时不碰文件；目标 ICC 由 core 统一管理）。"""
    global _ICC_BYTES
    if _ICC_BYTES is None:
        import core
        _ICC_BYTES = core.jicc()
    return _ICC_BYTES

XK = [0, 15, 40, 100]
YK = [8, 23, 40, 100]


def pchip(xk, yk, x):
    xk = np.asarray(xk, float); yk = np.asarray(yk, float)
    h = np.diff(xk); d = np.diff(yk) / h
    m = np.zeros(len(xk)); m[0] = d[0]; m[-1] = d[-1]
    for i in range(1, len(xk) - 1):
        if d[i - 1] * d[i] > 0:
            w1 = 2 * h[i] + h[i - 1]; w2 = h[i] + 2 * h[i - 1]
            m[i] = (w1 + w2) / (w1 / d[i - 1] + w2 / d[i])
    idx = np.clip(np.searchsorted(xk, x) - 1, 0, len(xk) - 2)
    t = (x - xk[idx]) / h[idx]
    return ((2 * t ** 3 - 3 * t ** 2 + 1) * yk[idx] + (t ** 3 - 2 * t ** 2 + t) * h[idx] * m[idx]
            + (-2 * t ** 3 + 3 * t ** 2) * yk[idx + 1] + (t ** 3 - t ** 2) * h[idx] * m[idx + 1])


class PchipCurve:
    """PCHIP 提亮曲线的一维查表版：预计算 0.01 L* 步长的表，之后只做线性插值。

    与逐点 pchip() 的 L* 差异 < 1e-5（1 个 8bit 灰阶 = 0.392 L*），
    但 24MP 图从 3.8s 降到 0.15s。
    """
    def __init__(self, xk=XK, yk=YK, step=0.01):
        self.step = float(step)
        xs = np.arange(0.0, 100.0 + self.step * 0.5, self.step, dtype=np.float64)
        self.table = np.asarray(pchip(xk, yk, xs), np.float32)
        self.n = len(self.table) - 1

    def __call__(self, lab):
        L = np.clip(lab[:, 0], 0.0, 100.0)
        pos = L * (1.0 / self.step)
        i0 = np.minimum(pos.astype(np.int32), self.n - 1)
        frac = pos - i0
        L2 = self.table[i0] * (1.0 - frac) + self.table[i0 + 1] * frac
        return np.stack([L2, lab[:, 1], lab[:, 2]], axis=1)


_CURVE_CACHE = None


def apply_curve(lab):
    """L* 提亮（0→8, 15→23, 40→40, 100→100），a*/b* 不动。仅 RGB 源调用。

    用查表 + 线性插值（v4.7），比逐点 pchip 快 ~25 倍，L* 误差 < 1e-5。
    **v5.7 起 RGB 源不再用这条**（改用 apply_rgb_add_curve，保饱和度更好），
    仅保留给对照 / CMYK 源以外的手工调用。
    """
    global _CURVE_CACHE
    if _CURVE_CACHE is None:
        _CURVE_CACHE = PchipCurve(XK, YK)
    return _CURVE_CACHE(lab)


# ---------- v5.7 RGB 加性提亮（三通道加同一鼓包）----------
# 旧做法在 Lab 空间只改 L*（a/b 不动），等价于「加白」：转回 sRGB 后饱和度会掉。
# #011c4b 实测 (1,28,75) -> (28,45,95)，HSV 饱和度 0.987 -> 0.705（−29%）。
# 新做法把同一条曲线换算成 RGB 空间的加性增量，三通道加同一个数：
#   (1,28,75) -> (18,45,91)，HSV 饱和度 0.796（−19%），色相不变。
# 幅度仍由原曲线决定（L* 0→8、15→23、40→40），只是在低亮度是个平滑鼓包、高亮度归零。


def _srgb_to_lin(x):
    """sRGB 0-1 → 线性 0-1。"""
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def _lin_to_srgb8(y):
    """线性 0-1 → sRGB 0-255。"""
    y = np.clip(y, 0.0, 1.0)
    x = np.where(y <= 0.0031308, y * 12.92, 1.055 * np.power(y, 1.0 / 2.4) - 0.055)
    return np.clip(x * 255.0, 0.0, 255.0)


def _y_to_Lstar(Y):
    """CIE Y (0-1) → L*。"""
    Y = np.asarray(Y, np.float64)
    f = np.where(Y > 216.0 / 24389.0, np.cbrt(np.maximum(Y, 0.0)),
                 (24389.0 / 27.0 * Y + 16.0) / 116.0)
    return 116.0 * f - 16.0


def _Lstar_to_Y(L):
    """L* → CIE Y (0-1)。"""
    L = np.asarray(L, np.float64)
    f = (L + 16.0) / 116.0
    return np.where(L > 8.0, f ** 3, L / (24389.0 / 27.0))


_RGB_ADD_CACHE = None

# ---- v5.12（2026-12-02）RGB 提亮：按图定锚点的分段映射 ----
# 旧做法（v5.7，见 _build_rgb_add_lut）是静态 PCHIP 鼓包：L*=0 处 +8 L*（≈+24 码值），L*≥40 归零。
# 实测问题（DK.jpg）：它把码值 0–5 整段抬到 24，最暗 1% 的跨度只剩 0.4 L*；
#   而 Japan 2001 Coated 的可印下限是 L*≈12（TAC 326 / de 0.15，实测见 SKILL §4.3），
#   提亮后仍有 3–12 个 L* 的缺口，暗部照样印不出来。
# 新做法：取这张图的 Lmin8per 作锚点，把 [anchor, 40] 线性映射到 [floor, 40]，
#   anchor 以下压到 floor；仍只用「三通道同加一个增量」在 RGB 域实现（保色相）。
LIFT_PCT = 8.0        # 锚点百分位（Lmin8per）
LIFT_FLOOR = 12.0     # 目标 profile 的最低可印亮度（Japan 2001 Coated 实测 12.0）
LIFT_TOP = 40.0       # 映射上端：L*≥40 完全不动
LIFT_MODE = 'anchor'  # 'anchor' = v5.12 新方案；'legacy' = v5.7 静态鼓包（回归对照用）
# 只做一次加性修正，**不迭代**（2026-12-03 定）。理由：残差均 0.13 L* / p99 0.34，
# 第二次只把 max 从 1.52 压到 0.47，却要多算一遍全图 L*（15MP 3.6s→7.0s），
# 且二次 round 会让平均误差微升到 0.176。用户确认此误差可接受。
_LAST_ANCHOR = None   # 最近一次提亮用到的 Lmin<pct>，供上层报告


# ---- v1.3.1：RGB 提亮查表化 ----
# 原实现逐像素算 sRGB→线性（pow 2.4）、Y→L*（cbrt，还转 float64）、L*→sRGB8（pow 1/2.4），
# 12.8MP 上约 1 亿次超越函数 → 实测 3.95s。改为三张预计算表 + 线性插值：
#   sRGB8→线性 256 项（输入本来就只有 256 种取值）、Y→L* 4096 项、L*→sRGB8 10001 项。
# 实测 12.8MP 3.95s → 1.49s，与原实现最大差 1 个码值。
_LIN = None          # uint8 sRGB -> 线性 0..1
_LIN16 = None        # uint16 sRGB -> 线性 0..1（65536 项，16bit 精确）
_YL = None           # Y 0..1 -> L*（4096 级，线性插值）
_LS = None           # L* 0..100（0.01 步）-> sRGB 8bit 浮点
_LG = None           # L* 网格（10001 点）


def _lift_tables():
    global _LIN, _YL, _LS, _LG, _LIN16
    if _LIN is not None:
        return
    x = np.arange(256, dtype=np.float64) / 255.0
    _LIN = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)
    x16 = np.arange(65536, dtype=np.float64) / 65535.0
    _LIN16 = np.where(x16 <= 0.04045, x16 / 12.92,
                      ((x16 + 0.055) / 1.055) ** 2.4).astype(np.float32)
    _YL = _y_to_Lstar(np.arange(4096, dtype=np.float64) / 4095.0).astype(np.float32)
    _LG = np.arange(0.0, 100.0 + 0.005, 0.01, dtype=np.float32)
    _LS = _lin_to_srgb8(_Lstar_to_Y(_LG.astype(np.float64))).astype(np.float32)


def _lstar_of(rgb8):
    """uint8 RGB → L*（查表版；与逐点计算差 <0.005 L*）。"""
    _lift_tables()
    lin = _LIN[rgb8]
    Y = (np.float32(0.2126) * lin[..., 0] + np.float32(0.7152) * lin[..., 1] +
         np.float32(0.0722) * lin[..., 2])
    q = np.clip(Y, 0.0, 1.0) * np.float32(4095.0)
    i0 = q.astype(np.int32)
    fr = q - i0
    i1 = np.minimum(i0 + 1, 4095)
    return _YL[i0] * (1.0 - fr) + _YL[i1] * fr


def _lstar_of16(rgb16):
    """uint16 RGB → L*（16bit 精确查表，_lstar_of 的 16bit 对应）。"""
    _lift_tables()
    lin = _LIN16[rgb16]
    Y = (np.float32(0.2126) * lin[..., 0] + np.float32(0.7152) * lin[..., 1] +
         np.float32(0.0722) * lin[..., 2])
    q = np.clip(Y, 0.0, 1.0) * np.float32(4095.0)
    i0 = q.astype(np.int32)
    fr = q - i0
    i1 = np.minimum(i0 + 1, 4095)
    return _YL[i0] * (1.0 - fr) + _YL[i1] * fr


def _lift_percentile(L):
    """取 Lmin<pct>。步长 8 子采样：实测与全像素一致（DK 0.685 / otto 1.685 都不漂）。"""
    flat = (L[::8, ::8] if L.ndim == 2 else L).ravel()
    n = max(1, int(round(flat.size * LIFT_PCT / 100.0)))
    return float(np.partition(flat, n - 1)[n - 1])


def _lift_map(L, anchor):
    """分段映射：[anchor, 40] → [floor, 40]；L ≤ anchor 压到 floor；L ≥ 40 不动。

    anchor ≥ 40 时说明这张图没有需要抬的暗部，直接返回恒等（不提亮）。
    """
    if anchor >= LIFT_TOP:
        return L
    k = (LIFT_TOP - LIFT_FLOOR) / (LIFT_TOP - anchor)
    mid = LIFT_FLOOR + (L - anchor) * k
    return np.where(L <= anchor, LIFT_FLOOR, np.where(L >= LIFT_TOP, L, mid))


def _build_rgb_add_lut():
    """由 PCHIP 曲线的 ΔL* 反推「中性灰的 sRGB 码值增量」，得到加性鼓包表。

    只保留正向增量：原 PCHIP 在 L*>40 段是轻微下凹（L*=60 时 −1.9 L*），
    但需求是「只在低亮度加鼓包、高光不动」，所以负值一律截断为 0。
    """
    global _CURVE_CACHE
    if _CURVE_CACHE is None:
        _CURVE_CACHE = PchipCurve(XK, YK)
    Lg = np.arange(0.0, 100.0 + 0.25, 0.5, dtype=np.float64)
    lab = np.stack([Lg, np.zeros_like(Lg), np.zeros_like(Lg)], axis=1)
    L_new = _CURVE_CACHE(lab)[:, 0]
    dL = np.maximum(L_new - Lg, 0.0)          # 只提亮，不压暗
    def gray(L):
        return _lin_to_srgb8(_Lstar_to_Y(L))
    delta = gray(np.clip(Lg + dL, 0.0, 100.0)) - gray(Lg)
    return Lg.astype(np.float32), np.maximum(delta, 0.0).astype(np.float32)


def apply_rgb_add_curve(rgb8):
    """RGB 源提亮。返回 uint8 HxWx3；本次用到的锚点记在 pipeline._LAST_ANCHOR。

    LIFT_MODE='anchor'（v5.12，默认）：
        锚点 = 该图 Lmin8per，把 [anchor, 40] 线性映射到 [12, 40]，
        anchor 以下压到 12（Japan 2001 Coated 的可印下限）。
        仍然只是「三通道同加一个增量」，所以色相不动、饱和度只轻微下降。
    LIFT_MODE='legacy'（v5.7）：静态 PCHIP 鼓包，保留作回归对照。
    """
    global _RGB_ADD_CACHE, _LAST_ANCHOR
    _lift_tables()
    L = _lstar_of(rgb8)
    if LIFT_MODE == 'legacy':
        if _RGB_ADD_CACHE is None:
            _RGB_ADD_CACHE = _build_rgb_add_lut()
        Lg, delta = _RGB_ADD_CACHE
        d = np.interp(L, Lg, delta).astype(np.float32)
        _LAST_ANCHOR = None
        return np.clip(rgb8.astype(np.float32) + d[..., None], 0.0, 255.0).round().astype(np.uint8)

    anchor = _lift_percentile(L)
    _LAST_ANCHOR = anchor
    # 锚点已经在可印下限之上 → 这张图的暗部本来就能印，提亮只会把阴影拖暗（Marilyn 实测锚点 24.2，
    # 强行映射会让 Lmin1 从 11.9 掉到 11.8、L*<12 占比从 1.0% 涨到 3.8%），直接不动。
    if anchor >= LIFT_FLOOR:
        return rgb8
    # 合并增量表：d(L) = srgb8(lift_map(L)) - srgb8(L)。anchor 每图一个值，
    # 表只有 10001 项，比「两次全图查表」省一半 gather（实测 1.90s → 1.49s）。
    Lp = _lift_map(_LG, anchor)
    idx = np.clip(Lp * np.float32(100.0) + 0.5, 0, 10000).astype(np.int32)
    dtab = (_LS[idx] - _LS).astype(np.float32)
    q = np.clip(L, 0.0, 100.0) * np.float32(100.0)
    i0 = q.astype(np.int32)
    fr = q - i0
    i1 = np.minimum(i0 + 1, 10000)
    d = dtab[i0] * (1.0 - fr) + dtab[i1] * fr
    out = np.clip(rgb8.astype(np.float32) + d[..., None], 0.0, 255.0)
    return out.round().astype(np.uint8)


def apply_rgb_add_curve16(rgb16):
    """16bit RGB 源提亮：与 8bit 版同曲线/同锚点，增量按 16bit 精度叠加（不降位）。

    8bit 版的增量以「sRGB 码值」为单位；16bit 值 = 8bit 码值 ×257，所以增量同样 ×257，
    加到 16bit 数值上，量化步长仍为 1/65535，不会经过 8bit 中间量。
    """
    global _RGB_ADD_CACHE, _LAST_ANCHOR
    _lift_tables()
    L = _lstar_of16(rgb16)
    if LIFT_MODE == 'legacy':
        if _RGB_ADD_CACHE is None:
            _RGB_ADD_CACHE = _build_rgb_add_lut()
        Lg, delta = _RGB_ADD_CACHE
        d = np.interp(L, Lg, delta).astype(np.float32)
        _LAST_ANCHOR = None
        d16 = d * np.float32(257.0)
        return np.clip(rgb16.astype(np.float32) + d16[..., None], 0.0, 65535.0).round().astype(np.uint16)

    anchor = _lift_percentile(L)
    _LAST_ANCHOR = anchor
    if anchor >= LIFT_FLOOR:
        return rgb16
    Lp = _lift_map(_LG, anchor)
    idx = np.clip(Lp * np.float32(100.0) + 0.5, 0, 10000).astype(np.int32)
    dtab = (_LS[idx] - _LS).astype(np.float32)
    q = np.clip(L, 0.0, 100.0) * np.float32(100.0)
    i0 = q.astype(np.int32)
    fr = q - i0
    i1 = np.minimum(i0 + 1, 10000)
    d = dtab[i0] * (1.0 - fr) + dtab[i1] * fr
    d16 = d * np.float32(257.0)
    out = np.clip(rgb16.astype(np.float32) + d16[..., None], 0.0, 65535.0)
    return out.round().astype(np.uint16)


_G = {}


def _build_cmax(kb):
    """色域边界 Cmax(L,h) 查表（L 每 2、h 每 6°）。"""
    Lg = np.arange(0, 101, 2.0); hg = np.arange(0, 360, 6.0)
    LL, HH = np.meshgrid(Lg, hg, indexing='ij')
    lo = np.zeros(LL.size); hi = np.full(LL.size, 200.0)
    for _ in range(11):
        mid = (lo + hi) / 2
        hh = np.deg2rad(HH.ravel())
        labg = np.stack([LL.ravel(), mid * np.cos(hh), mid * np.sin(hh)], 1)
        lg = kb._cmyk2lab(kb.lab_to_cmyk(labg))
        ok = np.linalg.norm(lg - labg, axis=1) < 1.2
        lo[ok] = mid[ok]; hi[~ok] = mid[~ok]
    return ((lo + hi) / 2).reshape(LL.shape), Lg, hg


def init_worker():
    """建 Cmax 查表（单线程调用一次，结果全局只读）。

    **目标 ICC 统一由 core 决定**（core.configure_target 可切换）：发布版不内置 ICC，
    这里不能再硬编码 pipeline 自己的 JC，否则换目标/首次运行会 open profile failed。
    """
    import core
    lc = core._tls()[0]
    kb = core._get_kb(None)
    _G['lc'] = lc; _G['kb'] = kb
    _G['cmax'], _G['Lg'], _G['hg'] = _build_cmax(kb)


def _interp2(Lq, hq):
    tab = _G['cmax']; Lg = _G['Lg']; hg = _G['hg']
    li = np.clip((Lq - Lg[0]) / 2.0, 0, len(Lg) - 1.001)
    hj = np.clip((hq - hg[0]) / 6.0, 0, len(hg) - 1.001)
    l0 = np.floor(li).astype(int); l1 = np.minimum(l0 + 1, len(Lg) - 1)
    h0 = np.floor(hj).astype(int); h1 = np.minimum(h0 + 1, len(hg) - 1)
    fl = li - l0; fh = hj - h0
    return (tab[l0, h0] * (1 - fl) * (1 - fh) + tab[l1, h0] * fl * (1 - fh) +
            tab[l0, h1] * (1 - fl) * fh + tab[l1, h1] * fl * fh)


def partial_compress(lab, k=0.5):
    """R2 部分色域压缩：只把超出 Cmax 的部分收 k 倍，色域内不动。"""
    if 'cmax' not in _G:
        init_worker()
    L0, a0, b0 = lab[:, 0], lab[:, 1], lab[:, 2]
    C0 = np.sqrt(a0 * a0 + b0 * b0)
    h0 = (np.degrees(np.arctan2(b0, a0)) + 360) % 360
    Cmq = _interp2(L0, h0)
    reach = Cmq > 1.0
    Cc = np.where(reach & (C0 > Cmq), Cmq + (C0 - Cmq) * k, C0)
    return np.stack([L0, Cc * np.cos(np.deg2rad(h0)), Cc * np.sin(np.deg2rad(h0))], 1)
