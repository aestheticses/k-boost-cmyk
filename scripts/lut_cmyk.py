# -*- coding: utf-8 -*-
"""Lab→CMYK LUT 构建（v5.11：lo 193³ / hi 128³）。

LUT 输入 = 曲线后（含 R2 压缩后）的 Lab；内部只做 B2A 分色 + K 策略 + 求解 + TAC≤330。
两条路径各一个 NPZ：低饱和（强增黑）/ 高饱和（彩度优先 + 中性灰补 K）。
构建一次后所有图共用；17.7MP 转换约 5.5s（float32 + 线性索引）。

构建（**lo 先、hi 后**，hi 要读 lo 的 K 做中性灰补 K）：
    import lut_cmyk as L
    L.build_lut(193, smooth=0, k_boost_max=None)    # lo
    L.build_lut(128, smooth=0, k_boost_max=0.10)    # hi（出厂，实测 1068 秒）
用法：
    sep = LUTSeparator(path)
    out = sep.transform(lab_c)      # lab_c = 曲线(+R2压缩)后的 Lab (N,3)
"""
import sys, os, threading
import numpy as np
from lcms16 import LCMS
from kboost import KBooster, SRGB_PATH, smoothstep
import pipeline as bf

JC = bf.JC
HERE = os.path.dirname(os.path.abspath(__file__))
N = 129
LUT_PATH = os.path.join(HERE, 'lut_lab_to_cmyk_129_nocurve.npz')            # 低饱和路径（强增黑）
LUT_PATH_HI = os.path.join(HERE, 'lut_lab_to_cmyk_129_nocurve_hi.npz')     # 高饱和路径（弱增黑，K 提升≤+10pp）


def smooth3d(x):
    """3×3×3 邻域平均一次（相邻点位互相传导，消个别跳变点）。
    用 edge padding，绝不环绕——否则 L=100（白）会与 L=0（黑）相邻被污染。"""
    p = np.pad(x, ((1, 1), (1, 1), (1, 1), (0, 0)), mode='edge')
    H, W, D = x.shape[:3]
    acc = np.zeros_like(x)
    for dx in (-1, 0, 1):
        for dy in (-1, 0, 1):
            for dz in (-1, 0, 1):
                acc += p[1 + dx:1 + dx + H, 1 + dy:1 + dy + W, 1 + dz:1 + dz + D]
    return acc / 27.0


# ---- v5.8 扫描构建参数 ----
SCAN_STEP = 0.05      # k_t 扫描步长（在每点自己的 [lo,hi] 范围内按比例扫）
DE_TOL = 1.0          # de 达标阈值
K_MAX = 0.93          # K 硬上限
LUT_SAVE_UINT16 = True  # uint16 存储：体积减 36%，额外 ΔE 实测 max +0.0048

# 浅灰掺 CMY（K 上限鼓包）：L*≥73 起平滑压 K，峰值在 85，逼 CMY 补位
K_DIP_A = 0.30        # 鼓包深度
K_DIP_MU = 85.0       # 峰值亮度
K_DIP_SIG = 9.0       # 高斯宽度
K_DIP_L0 = 73.0       # 起点
K_DIP_GATE = 6.0      # 起点平滑宽度

# ---- F 方案：木色保护（两个高斯鼓包：浅木 + 秘鲁）----
# 背景：高 GCR 会把木色的青版清零（行业经验：海德堡「降低 K+GCR 改善肤色与木头」），
# 而 TAC 最小化本身没有理由保留 C。这里在木色区把 K 乘一个衰减系数，迫使 CMY 补位。
# 验证：浅木/卡其/秘鲁/柚木 的 C 从 0~1 恢复到 6~8，de 全部改善到 0.00~0.01；
#       非木色最大 bump=0.119（卡其绿），其余 <=0.041。
# 注意：构建后需重解 CMY（K 变了），de 会重新计算。
WOOD_F_ENABLE = True                                           # F 方案：木色保护，下次构建应用

# ---- 超色域兜底：平均方案 ----
# de 不达标的格点，原来直接用「de 最小」解，实测色相偏移很大
#（纯品红 Δh=28.6°、纯青 21.8°，因为 Lab 欧氏距离对色相不敏感）。
# 改为把「de 最小解」与「色相保持 clip 解」平均：
#   纯品红 Δh 28.6°→19.4°、纯青 21.8°→16.8°、纯蓝 10.1°→4.9°，
#   彩度损失介于两者之间（纯品红 C* 65.9 / 35.4 → 49.7）。
# clip 解直接用 B2A 直出（免第二轮扫描，与扫描最优差 0.08~0.84，平均后 Δh 差 <0.3°）。
OOG_AVG_FALLBACK = True

# ---- v5.10 hi 路径：彩度优先 + r 自适应 ΔK ----
# 高饱和图的诉求是**保彩度**，不是降 TAC，所以 hi LUT 的目标函数与 lo 不同：
#   lo：de 达标 → TAC 最小
#   hi：de 达标 → **回读 C* 最大**（并列取 TAC 最小）
# 且 K 提升量按相对饱和度 r=C*/Cmax 自适应：r 越大（越艳）允许提的 K 越少。
HI_SCAN_STEP = 0.02      # hi 扫描步长（范围窄，扫细一点）
HI_R_LO = 0.5            # r 低于此值：允许满额 K 提升
HI_R_HI = 0.9            # r 高于此值：不许提 K
HI_OOG_HALF = True       # hi 超色域点：K 取 de最小 与 clip 的一半一半，再重解 CMY

# ---- v5.11 hi 中性灰补 K（用 lo LUT 的黑版当骨架）----
# 问题：hi 的目标函数「de 达标 → 回读 C* 最大」对中性色方向错误，灰轴被压成
#       四色灰（L*50 = C61 M52 Y49 K8 / TAC 170%，K 只有 7~8%）。
# 修法：在「低饱和 + 中等亮度」区把 lo LUT 的 K 掺进 hi（只增不减），
#       最灰处掺 NEUTRAL_K_MIX（默认 0.80），剩下 20% 黑量交给 CMY 重解补。
#       之后仍走格点平滑（K 平滑 → 重解 CMY），过渡带被抹开。
# 实测（掺入 80%，L_LO=20）：L*50 = C25 M20 Y20 K55 / TAC 121%，CMY 墨量占比 95%→54%。
NEUTRAL_K_ON = True
NEUTRAL_K_MIX = 0.80        # 最灰处掺入 lo 黑版的比例（0=不掺，1=完全等于 lo）
NEUTRAL_R_FULL = 0.08       # 相对饱和度低于此值：满额掺入
NEUTRAL_R_MAX = 0.22        # 高于此值：不掺
NEUTRAL_L_LO = 20.0         # 亮度下界（更暗不掺，保护暗部层次）
NEUTRAL_L_HI = 70.0         # 亮度上界（更亮不掺，保护浅灰干净）
NEUTRAL_L_FADE = 8.0        # 上下界各自的平滑过渡宽度（L*）

# ---- v5.10 格点平滑（在 LUT 格点上做，不是图像像素！）----
# 两条路径用不同强度：lo 收紧一圈（lo 的 de 更敏感，CMY 平滑伤精度），hi 保持宽核。
#   lo:  K 5³ σ=1.2   CMY 3³ σ=0.7
#   hi:  K 7³ σ=1.8   CMY 5³ σ=1.0
K_SMOOTH_ON = True
CMY_SMOOTH_ON = True
# (radius, sigma) —— radius=1 → 3³, 2 → 5³, 3 → 7³
SMOOTH_LO = dict(K=(2, 1.2), CMY=(1, 0.7))
SMOOTH_HI = dict(K=(3, 1.8), CMY=(2, 1.0))


def cmax_pointcloud(cmyk2lab, n=41, NL=51, NH=60, max_rounds=12):
    """CMYK 立方体表面点云 → 分桶取最大 C* → 邻域填充（B-06：两处拷贝合一）。

    原实现分别内联在 `KBooster._build_cmax_pointcloud`（构建期自动生成 Cmax 表）与
    `build_cmax.py`（独立重建脚本），算法逐行相同。抽成一处后两边共用，避免「改一边
    忘另一边」；返回值也与原实现逐位相同（校验方式：对同一 ICC 比较 cmax npz md5）。

    L 轴 0..100 步 2（NL=51 档）、h 轴 0..354 步 6（NH=60 档），与 `_cmax_at_h` 的
    插值网格一致。返回 (cmax float64 [NL,NH], Lg float64, hg float64)。
    """
    vals = np.linspace(0.0, 1.0, n)
    faces = []
    for ch in range(4):
        for v in (0.0, 1.0):
            axes = [vals, vals, vals, vals]
            axes[ch] = np.array([v])
            C_, M_, Y_, K_ = np.meshgrid(*axes, indexing='ij')
            faces.append(np.stack([C_.ravel(), M_.ravel(), Y_.ravel(), K_.ravel()], 1))
    surf = np.concatenate(faces, 0)
    lab = cmyk2lab(surf)
    L = lab[:, 0]
    C = np.hypot(lab[:, 1], lab[:, 2])
    h = (np.degrees(np.arctan2(lab[:, 2], lab[:, 1])) + 360) % 360
    li = np.clip(np.rint(L / 2.0).astype(int), 0, NL - 1)
    hj = np.clip(np.rint(h / 6.0).astype(int) % NH, 0, NH - 1)
    tab = np.full(NL * NH, -1.0)
    np.maximum.at(tab, li * NH + hj, C)
    tab = tab.reshape(NL, NH)
    filled = tab.copy()
    for _ in range(1, max_rounds):
        src = filled.copy()
        for dL in (-1, 0, 1):
            sl = slice(max(0, dL), NL + min(0, dL))
            tl = slice(max(0, -dL), NL + min(0, -dL))
            for dh in (-1, 0, 1):
                cand = np.roll(src, -dh, axis=1)[sl, :]
                cur = filled[tl, :]
                np.maximum(cur, np.where(cur < 0, cand, -1), out=cur)
        filled = np.where((filled < 0) & (tab >= 0), tab, filled)
        if (filled >= 0).all():
            break
    for i in range(NL):
        if (filled[i] < 0).any():
            nearest = min(range(NL),
                          key=lambda j: abs(j - i) if (filled[j] >= 0).any() else 999)
            filled[i][filled[i] < 0] = filled[nearest][filled[i] < 0]
    cmax = np.where(filled < 0, 0.0, filled)
    return cmax, np.arange(NL, dtype=np.float64) * 2.0, np.arange(NH, dtype=np.float64) * 6.0


def _mk_kern(rad, sig):
    x = np.arange(-rad, rad + 1)
    k = np.exp(-(x ** 2) / (2.0 * sig ** 2))
    return k / k.sum()


def _blur_axis(a, kern, axis):
    """沿单轴做 1D 高斯卷积（边界复制）。a 可以是 3D 或 4D。"""
    r = len(kern) // 2
    pad = [(0, 0)] * a.ndim
    pad[axis] = (r, r)
    ap = np.pad(a, pad, mode='edge')
    out = np.zeros_like(a)
    for i, wi in enumerate(kern):
        sl = [slice(None)] * a.ndim
        sl[axis] = slice(i, i + a.shape[axis])
        out += ap[tuple(sl)] * wi
    return out


def _blur3d(a, kern):
    """3D 高斯（可分离），用于 LUT 的 (L,a,b) 三维格点。"""
    return _blur_axis(_blur_axis(_blur_axis(a, kern, 0), kern, 1), kern, 2)
WOOD_F_CENTERS = ((75.23, 6.95, 24.67),      # 浅木      #D2B48C  sRGB(210,180,140)
                  (62.25, 23.96, 48.40),      # 秘鲁      #CD853F  sRGB(205,133,63)
                  (68.74, 15.455, 36.535),    # 平均驼    #D19D66  sRGB(209,157,102)（前两者 Lab 平均）
                  (42.25, 22.59, 38.97),      # 深棕      #905422  sRGB(144,84,34)
                  (62.31, 5.84, 33.82))       # 浅灰木    #AF925A  sRGB(175,146,90)
WOOD_F_SIG = (18.0, 12.0, 16.0)                                # 高斯宽度 (L, a, b)
WOOD_F_STRENGTH = 0.60                                         # K 最多乘 (1-0.60)=0.40
WOOD_F_MAXDE = 1.0                                             # 逐点回退阈值：de 超标就把强度折半
WOOD_F_BACKOFF_ROUNDS = 4                                      # 最多折半 4 次（0.6→0.3→0.15→0.075）


def _wood_bump(L, a, b):
    """F 方案木色鼓包：1 − Π(1 − exp(−[(ΔL/18)²+(Δa/12)²+(Δb/16)²]))。

    多个鼓包取并集（概率式），处处连续、值域 [0,1]，不会出现 max() 的导数突变。
    """
    L = np.asarray(L, np.float64)
    a = np.asarray(a, np.float64)
    b = np.asarray(b, np.float64)
    prod = np.ones_like(L)
    for (cl, ca, cb) in WOOD_F_CENTERS:
        d2 = (((L - cl) / WOOD_F_SIG[0]) ** 2 +
              ((a - ca) / WOOD_F_SIG[1]) ** 2 +
              ((b - cb) / WOOD_F_SIG[2]) ** 2)
        prod *= (1.0 - np.exp(-d2))
    return 1.0 - prod


def _sample_lut_k(path, lab):
    """从已建好的 LUT 里取 K 通道（三线性插值），用于 hi 掺入 lo 的黑版。

    直接读 npz 的 K 平面，不走 LUTSeparator（那里会还原整条 CMYK，没必要）。
    两条 LUT 网格尺寸可以不同（lo 193³ / hi 128³），所以必须插值而不是直接索引。
    """
    if not os.path.exists(path):
        raise RuntimeError(
            'hi 的中性灰补 K 需要先建好 lo LUT：%s 不存在。\n'
            '请先跑 build_lut(193, smooth=0, k_boost_max=None)，再建 hi。' % path)
    z = np.load(path)
    k = z['lut'][..., 3]
    if k.dtype == np.uint16:
        k = k.astype(np.float32) / 65535.0
    elif k.dtype == np.uint8:
        k = k.astype(np.float32) / 255.0
    else:
        k = k.astype(np.float32, copy=False)
    lab = np.asarray(lab, np.float64)

    def _loc(v, g):
        g = np.asarray(g, np.float64)
        step = (g[-1] - g[0]) / (len(g) - 1)
        x = np.clip((v - g[0]) / step, 0.0, len(g) - 1.0 - 1e-9)
        i0 = np.floor(x).astype(np.int64)
        return i0, (x - i0).astype(np.float32)

    iL, fL = _loc(lab[:, 0], z['Lg'])
    ia, fa = _loc(lab[:, 1], z['ag'])
    ib, fb = _loc(lab[:, 2], z['bg'])
    c000 = k[iL, ia, ib]
    c001 = k[iL, ia, ib + 1]
    c010 = k[iL, ia + 1, ib]
    c011 = k[iL, ia + 1, ib + 1]
    c100 = k[iL + 1, ia, ib]
    c101 = k[iL + 1, ia, ib + 1]
    c110 = k[iL + 1, ia + 1, ib]
    c111 = k[iL + 1, ia + 1, ib + 1]
    ifb = 1.0 - fb
    ifa = 1.0 - fa
    ifl = 1.0 - fL
    c0 = (c000 * ifb + c001 * fb) * ifa + (c010 * ifb + c011 * fb) * fa
    c1 = (c100 * ifb + c101 * fb) * ifa + (c110 * ifb + c111 * fb) * fa
    return c0 * ifl + c1 * fL


def _k_cap(kb, L, enabled=True, strength=None):
    """浅灰区的 K 上限。L*<73 时等于纯K反解（无影响）；73→79 平滑开门；
    峰值在 85 处把 K 上限压到 k_pure×(1−A)，迫使 CMY 补位；两端连续无跳变。

    enabled=False：不压 K（极浅灰保持纯 K，对应 light_gray_guard=False）
    strength：鼓包深度 A；None 用模块常量 K_DIP_A（0.30），对应 light_gray_strength
    """
    if not enabled:
        return np.minimum(kb.k_pure_of_L(L), K_MAX)
    a = K_DIP_A if strength is None else float(strength)
    g = np.clip((L - K_DIP_L0) / K_DIP_GATE, 0.0, 1.0)
    g = g * g * (3.0 - 2.0 * g)
    bump = a * np.exp(-((L - K_DIP_MU) / K_DIP_SIG) ** 2) * g
    return np.minimum(kb.k_pure_of_L(L) * (1.0 - bump), K_MAX)


def build_lut(n=N, smooth=1, k_boost_max=None):
    """构建 LUT（输入=曲线后 Lab，内部不含曲线）。

    v5.8：**不再用 w/k_pure/fade 公式猜 K**，改成对每个点扫描 k_t 取最优：
      1. `de <= DE_TOL` 的解里，选 **TAC 最小**（TAC 相同时 K 更高）
      2. 若一个都不达标（超色域点），退回 **de 最小** 的解（软压缩）
      3. 全程受浅灰 K 上限 `_k_cap` 约束（浅灰掺 CMY）

    k_boost_max=None  → 低饱和路径（强增黑）：k_t 从 0 扫到 K 上限
    k_boost_max=0.10  → 高饱和路径（弱增黑）：k_t 从 c0_K 扫到 min(c0_K+0.10, K上限)
    """
    import time as _t
    lc = LCMS()
    kb = KBooster(lc, SRGB_PATH, JC)
    Lg = np.linspace(0, 100, n)
    ag = np.linspace(-128, 127, n)
    bg = np.linspace(-128, 127, n)
    LL, AA, BB = np.meshgrid(Lg, ag, bg, indexing='ij')
    lab = np.stack([LL.ravel(), AA.ravel(), BB.ravel()], 1)
    Np = len(lab)
    c0 = kb.lab_to_cmyk(lab)
    L = lab[:, 0]
    cap = _k_cap(kb, L)
    Cstar = np.hypot(lab[:, 1], lab[:, 2])
    cmax = kb._cmax_at(lab)
    r_rel = Cstar / np.maximum(cmax, 1e-6)
    _ss = lambda x: np.clip(x, 0.0, 1.0) ** 2 * (3.0 - 2.0 * np.clip(x, 0.0, 1.0))
    if k_boost_max is None:
        # lo：扫描 0 → K上限，目标 TAC 最小
        lo_k = np.zeros(Np, np.float64)
        hi_k = cap
        use_chroma_first = False
    else:
        # hi（v5.10）：K 提升量按 r 自适应；目标改为彩度最大
        # v5.12b（2026-12-03 定）：扫描区间 [0.5·K0, 1.2·K0 + 10pp]，再受 cap 约束。
        #   下限从 K0 降到 0.5K0（允许降 K 提彩度）；上限从 K0+10pp 放宽到 1.2K0+10pp
        #   （暗部/深色点才够得到 ΔE 达标的 K）。区间变宽后单步 K 更大，靠后续
        #   K 格点平滑 7³σ1.8 + CMY 平滑防跳变。
        dK = k_boost_max * (1.0 - _ss((r_rel - HI_R_LO) / (HI_R_HI - HI_R_LO)))
        lo_k = 0.5 * c0[:, 3]
        hi_k = np.minimum(1.2 * c0[:, 3] + np.maximum(dK, 0.0), cap)
        use_chroma_first = True
    hi_k = np.maximum(hi_k, lo_k)          # 保证扫描区间非负

    best_ok_tac = np.full(Np, np.inf)
    best_ok_k = np.zeros(Np)
    best_ok_cmy = np.zeros((Np, 3))
    best_ok_C = np.full(Np, -np.inf)       # hi 路径用：回读彩度
    best_any_de = np.full(Np, np.inf)
    best_any_k = c0[:, 3].copy()
    best_any_cmy = c0[:, :3].copy()

    step = HI_SCAN_STEP if use_chroma_first else SCAN_STEP
    fracs = np.arange(0.0, 1.0001, step)
    t0 = _t.time()
    for i, frac in enumerate(fracs):
        k_t = lo_k + frac * (hi_k - lo_k)
        cmy, de = kb._solve(lab, k_t, c0[:, :3], iters=10)
        tac = cmy.sum(1) + k_t
        # a) 全部候选里 de 最小（软压缩兜底）
        m = de < best_any_de
        if m.any():
            best_any_de[m] = de[m]
            best_any_k[m] = k_t[m]
            best_any_cmy[m] = cmy[m]
        ok = de <= DE_TOL
        if use_chroma_first:
            # 需要回读彩度：A2B 一次
            back = kb._cmyk2lab(np.concatenate([cmy, k_t[:, None]], 1))
            Cb = np.hypot(back[:, 1], back[:, 2])
            better = ok & ((Cb > best_ok_C + 1e-6) |
                           ((np.abs(Cb - best_ok_C) <= 1e-6) & (tac < best_ok_tac)))
        else:
            better = ok & (tac < best_ok_tac)
        if better.any():
            best_ok_tac[better] = tac[better]
            best_ok_k[better] = k_t[better]
            best_ok_cmy[better] = cmy[better]
            if use_chroma_first:
                best_ok_C[better] = Cb[better]
        if (i + 1) % 5 == 0:
            print('    扫描 %d/%d  %.0fs' % (i + 1, len(fracs), _t.time() - t0), flush=True)

    has_ok = np.isfinite(best_ok_tac)
    k_t = np.where(has_ok, best_ok_k, best_any_k)
    cmy = np.where(has_ok[:, None], best_ok_cmy, best_any_cmy)
    print('    达标点 %d (%.1f%%)  超色域走 de 最小 %d (%.1f%%)  用时 %.0fs' % (
        int(has_ok.sum()), 100 * has_ok.mean(),
        int((~has_ok).sum()), 100 * (~has_ok).mean(), _t.time() - t0))

    # ---- 超色域兜底 ----
    bad = ~has_ok
    if bad.any():
        lab_b = lab[bad]
        C_b = np.hypot(lab_b[:, 1], lab_b[:, 2])
        h_b = np.arctan2(lab_b[:, 2], lab_b[:, 1])
        cmax_b = kb._cmax_at(lab_b)
        C_c = np.minimum(C_b, cmax_b)                      # clip 到色域边界，色相不动
        lab_clip = np.stack([lab_b[:, 0], C_c * np.cos(h_b), C_c * np.sin(h_b)], 1)
        v_clip = kb.lab_to_cmyk(lab_clip)                  # B2A 直出，免第二轮扫描
        if use_chroma_first and HI_OOG_HALF:
            # v5.10 hi：只取「一半一半的 K」，CMY 用这个 K 重新解（避免平均污染色相）
            k_new = (k_t[bad] + v_clip[:, 3]) / 2.0
            k_new = np.clip(k_new, lo_k[bad], np.maximum(hi_k[bad], lo_k[bad]))
            cmy_b, de_b = kb._solve(lab_b, k_new, c0[bad, :3], iters=10)
            k_before_mean = float(k_t[bad].mean())
            cmy[bad] = cmy_b
            k_t[bad] = k_new
            print('    超色域 K平均+CMY重解：%d 点  K均 %.1f%%→%.1f%%  de均 %.2f→%.2f' % (
                int(bad.sum()), k_before_mean * 100, float(k_new.mean()) * 100,
                float(best_any_de[bad].mean()), float(de_b.mean())))
        elif OOG_AVG_FALLBACK:
            # lo（及 hi 关闭 HI_OOG_HALF 时）：K 和 CMY 都取平均
            v_de = np.concatenate([cmy[bad], k_t[bad, None]], 1)
            v_avg = (v_de + v_clip) / 2.0
            cmy[bad] = v_avg[:, :3]
            k_t[bad] = v_avg[:, 3]
            print('    超色域平均兜底：%d 点（de最小与clip平均）  clip 平均 C* 变化 %+.1f' % (
                int(bad.sum()), float(np.mean(C_c - C_b))))

    # ---- F 方案：木色保护（K 乘性衰减 → 重解 CMY 让青版回来）----
    if WOOD_F_ENABLE:
        wb = _wood_bump(lab[:, 0], lab[:, 1], lab[:, 2])
        hit = wb > 0.01
        if hit.any():
            k_before = k_t[hit].copy()
            k_t = k_t.copy()
            cmy = cmy.copy()
            lab_h = lab[hit]
            wbh = wb[hit]
            lo_h = lo_k[hit]
            cmy_h = cmy[hit].copy()
            n_h = len(wbh)
            k_final = k_before.copy()          # 默认：不加鼓包（安全回退值）
            cmy_final = cmy_h.copy()
            s = np.full(n_h, WOOD_F_STRENGTH)
            active = wbh > 0.02
            n_backed = 0
            for _r in range(WOOD_F_BACKOFF_ROUNDS):
                if not active.any():
                    break
                idx = np.where(active)[0]
                k_try = np.maximum(k_before[idx] * (1.0 - s[idx] * wbh[idx]), lo_h[idx])
                cmy_try, de_try = kb._solve(lab_h[idx], k_try, cmy_final[idx], iters=10)
                ok = de_try <= WOOD_F_MAXDE
                gi = idx[ok]
                k_final[gi] = k_try[ok]
                cmy_final[gi] = cmy_try[ok]
                active[idx[ok]] = False
                s[idx[~ok]] *= 0.5
                n_backed += int((~ok).sum())
            k_t[hit] = k_final
            cmy[hit] = cmy_final
            # 统计（回读 de）
            de_w = np.linalg.norm(kb._cmyk2lab(np.concatenate([cmy_final, k_final[:, None]], 1)) - lab_h, axis=1)
            print('    F 木色：%d 点 (%.2f%%)  K 平均降 %.1fpp  max de %.2f  '
                  '（强度 %.2f，回退 %d 次，%d 点最终未加）'
                  % (int(hit.sum()), 100 * hit.mean(), 100 * (k_before - k_final).mean(),
                     float(de_w.max()), WOOD_F_STRENGTH, n_backed, int(active.sum())))

    # ---- v5.11 中性灰补 K（只 hi）：掺入 lo LUT 的黑版，救灰轴的四色灰 ----
    # 放在 K 格点平滑**之前**：混合造成的过渡带会被后面的 7³σ1.8 抹开，抗 banding 更好。
    # 代价（已知并接受）：掺入比例会被平滑稀释，实测 80% 只落实到 68%
    # （L*50 的 K 8→48、TAC 170%→145%；若无稀释应为 K55/TAC121%）。
    # 挪到平滑之后能拿回完整 80%，但中性→彩色的 K 过渡变陡、128³ 下灰轴 de 会升到 1.5~2.0，
    # 所以保持现在的位置（2026-12-02 决策，见 SKILL.md v5.11）。
    if k_boost_max is not None and NEUTRAL_K_ON:
        t_n = _t.time()
        k_lo = _sample_lut_k(LUT_PATH, lab)
        w_l = _ss((L - NEUTRAL_L_LO) / NEUTRAL_L_FADE) * (
            1.0 - _ss((L - NEUTRAL_L_HI) / NEUTRAL_L_FADE))
        w_r = 1.0 - _ss((r_rel - NEUTRAL_R_FULL) / (NEUTRAL_R_MAX - NEUTRAL_R_FULL))
        w_n = w_l * w_r
        k_tgt = k_t + NEUTRAL_K_MIX * w_n * (k_lo - k_t)
        k_tgt = np.clip(np.maximum(k_tgt, k_t), 0.0, np.minimum(cap, K_MAX))
        k_prev = k_t.copy()
        cmy = cmy.copy()
        de_n = None
        for _r in range(3):
            cmy_try, de_n = kb._solve(lab, k_tgt, cmy, iters=12)
            ok_n = de_n <= DE_TOL
            cmy = np.where(ok_n[:, None], cmy_try, cmy)
            # 不达标的点把增量折半重试（中性色在色域深处，通常第一轮就全过）
            k_tgt = np.where(ok_n, k_tgt, 0.5 * (k_prev + k_tgt))
            if ok_n.all():
                break
        moved = k_tgt > k_prev + 1e-6
        print('    中性灰补 K：%d 点 (%.1f%%)  K 均 %+.1fpp  掺入 %.0f%%  '
              'max de %.2f  用时 %.0fs' % (
                  int(moved.sum()), 100 * moved.mean(),
                  100 * (k_tgt[moved] - k_prev[moved]).mean() if moved.any() else 0.0,
                  100 * NEUTRAL_K_MIX, float(de_n.max()), _t.time() - t_n))
        k_t = k_tgt

    out = np.concatenate([cmy, k_t[:, None]], 1)
    out = out.reshape(n, n, n, 4)
    for _ in range(smooth):
        out = smooth3d(out)

    # ---- v5.10 格点平滑：先平滑 K → 重解 CMY → 再平滑 CMY ----
    # 注意：平滑对象是 LUT 的 (L,a,b) 三维格点，**不是图像像素**，所以不会让图变糊。
    # lo 用收紧一圈的参数（5³σ1.2 / 3³σ0.7），hi 用宽核（7³σ1.8 / 5³σ1.0）。
    if K_SMOOTH_ON or CMY_SMOOTH_ON:
        t_s = _t.time()
        cfg = SMOOTH_HI if (k_boost_max is not None) else SMOOTH_LO
        k_rad, k_sig = cfg['K']
        c_rad, c_sig = cfg['CMY']
        kk = out[..., 3].copy()
        if K_SMOOTH_ON:
            kk = np.clip(_blur3d(kk, _mk_kern(k_rad, k_sig)), 0.0, K_MAX)
        # 用平滑后的 K 重解 CMY（CMY 始终与 K 自洽，de 不受 K 平滑影响）
        cmy_new, de_new = kb._solve(lab, kk.reshape(-1), out[..., :3].reshape(-1, 3), iters=10)
        cmy_new = cmy_new.reshape(n, n, n, 3)
        if CMY_SMOOTH_ON:
            cmy_new = np.stack([_blur3d(cmy_new[..., i], _mk_kern(c_rad, c_sig))
                                for i in range(3)], axis=3)
        out = np.concatenate([cmy_new, kk[..., None]], axis=3)
        # TAC 压缩
        tac2 = out.sum(3)
        over2 = tac2 > 3.30
        if over2.any():
            k3 = out[..., 3][over2]
            c3 = out[..., :3][over2]
            sc3 = np.clip((3.30 - k3) / np.maximum(c3.sum(1), 1e-9), 0, 1)
            out[..., :3][over2] = c3 * sc3[:, None]
        print('    格点平滑：K %d³ σ=%.1f   CMY %d³ σ=%.1f   重解 %.0fs  de均 %.3f p95 %.3f' % (
            2 * k_rad + 1, k_sig, 2 * c_rad + 1, c_sig,
            _t.time() - t_s, float(de_new.mean()), float(np.percentile(de_new, 95))))

    path = LUT_PATH if k_boost_max is None else LUT_PATH_HI
    if LUT_SAVE_UINT16:
        # uint16 存储：体积减 36%，量化步长 1/65535（额外 ΔE 实测 max +0.0048，可忽略）
        q = np.round(np.clip(out, 0.0, 1.0) * 65535.0).astype(np.uint16)
        np.savez_compressed(path, lut=q,
                            Lg=Lg.astype(np.float32), ag=ag.astype(np.float32),
                            bg=bg.astype(np.float32))
        print('LUT 构建完成: %s  形状 %s  uint16 存储 %.1f MB' % (
            path, out.shape, os.path.getsize(path) / 1024 / 1024))
    else:
        np.savez_compressed(path, lut=out.astype(np.float32),
                            Lg=Lg.astype(np.float32), ag=ag.astype(np.float32),
                            bg=bg.astype(np.float32))
        print('LUT 构建完成: %s  形状 %s' % (path, out.shape))
    return out


class LUTSeparator:
    def __init__(self, path=LUT_PATH):
        z = np.load(path)
        lut = z['lut']
        # 兼容 uint16 / uint8 / float32 三种存储，统一还原成 float32 0~1
        if lut.dtype == np.uint16:
            lut = lut.astype(np.float32) / 65535.0
        elif lut.dtype == np.uint8:
            lut = lut.astype(np.float32) / 255.0
        # 保持 float32（不升 float64）：内存带宽减半，8bit 输出精度足够
        self.lut = lut.astype(np.float32, copy=False)
        self.Lg = z['Lg'].astype(np.float32)
        self.ag = z['ag'].astype(np.float32)
        self.bg = z['bg'].astype(np.float32)
        self._backend = None
        self._bl_lock = threading.Lock()

    @property
    def backend(self):
        """懒建后端：有 GPU 用 torch，否则 numpy（都是同一套三线性插值）。"""
        if self._backend is None:
            with self._bl_lock:
                if self._backend is None:
                    from lut_backend import LutBackend
                    self._backend = LutBackend(self.lut, self.Lg, self.ag, self.bg)
        return self._backend

    def transform(self, lab):
        """Lab (N,3) -> CMYK (N,4)。设备由 lut_backend 自动选择，结果与 numpy 版一致。"""
        return self.backend.transform(lab)


def hybrid_transform(sep, kb, pix8, lab_c, de_thr=5.0, tol=1.5):
    """【已停用 v4.2】LUT + 局部精确修正：ΔE>de_thr 的像素用精确求解。
    主流程不再调用（纯 LUT 精度已足够），保留仅为历史对照。"""
    out = sep.transform(lab_c)
    de = np.linalg.norm(kb._cmyk2lab(out) - lab_c, axis=1)
    bad = de > de_thr
    if bad.any():
        idx = np.flatnonzero(bad)
        out_b, _, _ = kb.process(pix8.reshape(-1, pix8.shape[2])[idx].reshape(1, len(idx), pix8.shape[2]),
                                 lab_src=lab_c[idx], tol=tol)
        out[idx] = out_b
    return out, float(bad.mean())


if __name__ == '__main__':
    # 出厂配置（v5.11）：lo 193³ 先建，hi 128³ 后建（hi 的中性灰补 K 要读 lo 的 K）
    build_lut(193, smooth=1, k_boost_max=None)
    build_lut(128, smooth=1, k_boost_max=0.10)
