# -*- coding: utf-8 -*-
"""柱坐标 Lab→CMYK LUT（v5.13 固化）

网格：L × C_rel × h 三维规则格点
  L     : 均匀 0~100
  C_rel : C*/Cmax(L,h)，0~1.0 用幂刻度（低彩度密），1.0~1.2 超色域兜底带
  h     : 等弧长（按 Cmax 累积弧长等分，宽色相方向档密、窄色相方向档疏）

相对均匀 Lab 立方体的优势：94.5% 格点落在色域内（均匀 128³ 只有 8.1%），
同等格点数下有效分辨率提升约 2.3 倍。

插值：三线性（h 轴周期 wrap）。
性能优化（相比直接实现）：
  · h 轴逆映射表（0.1° 分辨率，1 次 gather 代替 searchsorted）
  · C_rel 幂刻度反解表（1024 项线性插值代替 pow）
  · Cmax 表复用调用方传入的 KBooster

构建：
    python -c "import lut_cyl; lut_cyl.build_cyl('lo')"
    python -c "import lut_cyl; lut_cyl.build_cyl('hi')"   # hi 依赖 lo LUT
"""
import os
import hashlib
import json
import threading
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LUT_CYL_LO = os.path.join(HERE, 'lut_cyl_lo.npz')
LUT_CYL_HI = os.path.join(HERE, 'lut_cyl_hi.npz')

# ---- 出厂网格参数（v1.3.5 B-01：按插值误差 p95 均衡重新分档）----
# 旧网格 120×65×120 = 936,000 点；新 143×32×102 = 466,752 点（-50.1%）。
# 依据：真实图加权三轴剩余 p95 —— L 0.089 / C 0.003 / h 0.021（高饱和），
# 低饱和 L 0.174（L 是唯一短板）。L 143 档把低饱和 L 的 p95 压到 ≈0.12，
# C/h 保持远低于目标；插值误差只占总 ΔE 的 3~10%，继续加密收益极低。
N_L, N_H = 143, 102           # L 轴 / h 轴档数
N_C_IN, N_C_OUT = 27, 5       # C 轴：0~1.0 用 27 档，1.0~1.2 用 5 档
C_Q = 1.3                     # C_rel 幂刻度指数（低彩度区仍密档，不改）
C_MAX_OUT = 1.2               # C_rel 上限（超色域兜底带）

# ---- K 搜索参数（v5.13ac：lo 全扫 94 档 → 粗扫 0.05 + 局部细扫 0.01）----
# 配置扫描（30k 网格点，对旧 94 档全扫）：0.10+±5 → 91.4% 一致率（不过线）；
# 0.05+±5 → 99.99% 一致率、2.26x 提速（选用）；0.10+±10 → 100%、2.13x。
LO_SCAN_COARSE = 0.05         # lo 粗扫步长（占 [0, cap] 的比例，21 档）
LO_SCAN_FINE = 0.01           # lo 细扫步长（与旧全扫同级距，局部窗口内 11 档）
LO_FINE_PER_SIDE = 5          # 细扫窗口 = 粗档中心 ±5 个细档（±0.05）
HI_CLIMB_ITERS = 12           # hi 爬山最大迭代（每迭代 = 一次 _eval）
HI_CLIMB_STEP = 0.010         # hi 爬山初始步长（× K_lo）

# ---- 色域外保护带 / 平滑（构建用）----
# (radius, sigma) 以**基准网格**（L 119 档距 / C 内层 59 档距 / h 120 档距）的节点为
# 单位；构建时由 _mk_kern3 按当前网格档数比换算成三轴各自的核（A-13：不换算会让
# 平滑的物理尺度随网格档数漂移，直接改变 K 选择的平滑度与相邻格跳变）。
SMOOTH_LO = dict(K=(2, 2.4), CMY=(1, 1.0))          # lo: 5³σ2.4 / 3³σ1.0（v5.13ab 加强）
SMOOTH_HI = dict(K1=(6, 3.6), CMY1=(3, 2.2))        # hi 两步（v5.13q 起 K2/CMY2 已不再执行）

# 平滑核换算的基准网格（B-01 改档数前 = 120 / 60 / 120）
_GRID_REF_D = (119.0, 59.0, 120.0)
C_KERN_RMAX = 9      # C 轴核半径上限：新网格 C 轴仅 32 档，核太大会跨过幂律非均匀段

# ---- 求解迭代（B-02）----
# 6k 点单次 solve 上 10→6 残差略降（2.083→2.044），但**整条构建链**不是单次 solve：
# 实测把 lo/hi 降到 6/5 后，143×32×102 网格的节点回读 de 从可达区 0.032 劣化到 0.259
# （8x），可达区占比 78%→66%。原因是 solve 只是链条第一环，后面还有 K 平滑→重解 CMY、
# 中性灰补 K、木色回退、TAC 映射，每环都吃初值质量。故**保持旧值**（10/8），
# 不拿求解精度换速度——构建已经不是瓶颈（新网格整条链 2.3 分钟）。
LO_SOLVE_ITERS = 10           # lo 粗扫/细扫
HI_SOLVE_ITERS = 8            # hi 爬山 _eval

# LUT 插值的进程级并发闸：外层 core.process_files_parallel 已按文件开线程池，
# 内层再按图开 8 线程会超订；把「同时做 numpy 插值的 range 数」限制到 CPU 核数。
_XFORM_SEM = threading.Semaphore(max(2, os.cpu_count() or 8))


def grid_axes(nL=N_L, nH=N_H, kb=None):
    """返回 (Lg, Cg, hg)。hg 依赖 Cmax(h)，需要 kb。"""
    Lg = np.linspace(0, 100, nL)
    Cg = np.concatenate([np.linspace(0, 1, N_C_IN) ** C_Q,
                         np.linspace(0, 1, N_C_OUT + 1)[1:] * (C_MAX_OUT - 1) + 1.0])
    hs_f = np.arange(0, 361, 1.0)
    hh = np.deg2rad(hs_f)
    cm_avg = np.zeros(len(hs_f))
    for Lv in (20, 35, 50, 65, 80):
        cm_avg += kb._cmax_at(np.stack([np.full_like(hh, float(Lv)),
                                        60 * np.cos(hh), 60 * np.sin(hh)], 1))
    cm_avg /= 5.0
    S = np.cumsum(cm_avg * np.deg2rad(1.0))
    S -= S[0]
    S /= S[-1]
    hg = np.interp(np.arange(nH + 1) / nH, S, hs_f)[:-1]
    return Lg, Cg, hg


def _grid_lab(Lg, Cg, hg, kb):
    """生成柱坐标网格对应的 Lab 数组 (nL, nC, nH, 3)"""
    nL, nC, nH = len(Lg), len(Cg), len(hg)
    LL, CC, HH_ = np.meshgrid(Lg, Cg, hg, indexing='ij')
    cmax = np.zeros((nL, nC, nH))
    for k in range(nH):
        hh_k = np.deg2rad(hg[k])
        cmax[:, :, k] = kb._cmax_at(np.stack([Lg, np.full(nL, 60 * np.cos(hh_k)),
                                              np.full(nL, 60 * np.sin(hh_k))], 1))[:, None]
    rad = CC * cmax
    lab = np.empty((nL, nC, nH, 3))
    lab[..., 0] = LL
    # v5.13ac：+0.0 把 -0.0 归一成 +0.0。C_rel=0 平面 rad 恒 0，旧实现乘法会产生
    # 带符号零，build_cyl 里 arctan2(-0.0,-0.0) 得 ±180° → 中性轴按色相分出两组不同解。
    lab[..., 1] = rad * np.cos(np.deg2rad(HH_)) + 0.0
    lab[..., 2] = rad * np.sin(np.deg2rad(HH_)) + 0.0
    return lab


def _blur_axis(a, kern, axis, wrap):
    r = len(kern) // 2
    if wrap:
        ap = np.concatenate([a.take(np.arange(a.shape[axis] - r, a.shape[axis]), axis=axis),
                             a, a.take(np.arange(0, r), axis=axis)], axis=axis)
    else:
        pad = [(0, 0)] * a.ndim
        pad[axis] = (r, r)
        ap = np.pad(a, pad, mode='edge')
    out = np.zeros_like(a)
    for i, w in enumerate(kern):
        sl = [slice(None)] * a.ndim
        sl[axis] = slice(i, i + a.shape[axis])
        out += ap[tuple(sl)] * w
    return out


def _kern_scales(nL=N_L, nH=N_H):
    """核半径缩放比 = 基准档距 / 当前档距。

    物理半径 R = r × 档距；要保持 R 不变，r 必须随档距同比例放大：
    r_new = r_old × (d_old / d_new) = r_old × (n_new / n_old)。
    网格变密（档数多）→ 比 >1 → 核加长；变稀（档数少）→ 比 <1 → 核缩短。
    基准：L 119 档距 / C 内层 59 档距 / h 120 档距。
    """
    return (max(nL - 1, 1) / _GRID_REF_D[0],
            max(N_C_IN - 1, 1) / _GRID_REF_D[1],
            float(nH) / _GRID_REF_D[2])


def _mk_kern3(rad, sig):
    """(radius, sigma) 基准网格节点单位 → (kL, kC, kh) 三个一维高斯核。

    L/C/h 三轴档距不同，改档后各轴缩放比也不同；三轴共用一个核会让平滑在 C 轴
    （档距变化最大）上明显变形。返回核长度与轴档数无关（edge/wrap 填充）。
    """
    import lut_cmyk as _L
    rL, rC, rH = _kern_scales()
    out = []
    for r, s_, rmax in ((rad * rL, sig * rL, None),
                        (rad * rC, sig * rC, C_KERN_RMAX),
                        (rad * rH, sig * rH, None)):
        ri = max(1, int(round(r)))
        if rmax is not None:
            ri = min(ri, rmax)
        out.append(_L._mk_kern(ri, max(0.35, float(s_))))
    return tuple(out)


def _blur3d(a, kL, kC, kH):
    """L/C 轴 edge，h 轴周期 wrap（三轴各自核，见 _mk_kern3）。"""
    return _blur_axis(_blur_axis(_blur_axis(a, kL, 0, False), kC, 1, False), kH, 2, True)


def _icc_fp(kb, tac_base, tac_top, k_max):
    """目标指纹：同一份 lo/hi 必须来自同一 ICC/同一油墨上限，供 build_cyl 校验。

    v5.13ac：hi 读 lo 的 K 当骨架，旧实现只查文件存在——换 ICC 后拿错 K 骨架会
    静默产出错误 hi。指纹随 LUT 存进 npz 的 `fp` 键，旧 LUT 没有该键则只告警。
    """
    fp = dict(tac_base=round(float(tac_base), 6), tac_top=round(float(tac_top), 6),
              k_max=round(float(k_max), 6),
              grid=[int(nL_) for nL_ in (N_L, N_C_IN, N_C_OUT, N_H)], c_q=C_Q,
              c_max_out=C_MAX_OUT,
              smooth_lo={k: list(v) for k, v in SMOOTH_LO.items()},
              smooth_hi={k: list(v) for k, v in SMOOTH_HI.items()})
    p = getattr(kb, 'dst_icc', None)
    if p and os.path.isfile(p):
        h = hashlib.md5()
        with open(p, 'rb') as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b''):
                h.update(chunk)
        fp['icc_md5'] = h.hexdigest()
        fp['icc_name'] = os.path.basename(p)
    return fp


def _check_lo_fp(lo, fp_now, verbose):
    """hi 构建前校验 lo LUT 的目标指纹；旧版 LUT（无 fp 键）只告警不阻断。"""
    fp_lo = getattr(lo, 'fingerprint', None)
    if not fp_lo:
        if verbose:
            print('  [警告] lo LUT 无目标指纹（旧版构建），跳过 ICC/TAC 一致性校验', flush=True)
        return
    problems = []
    for key, label in (('icc_md5', '目标 ICC'), ('tac_top', 'TAC 上限'), ('k_max', 'K 上限')):
        a, b = fp_lo.get(key), fp_now.get(key)
        if a is not None and b is not None and a != b:
            problems.append('%s: lo=%r 当前=%r' % (label, a, b))
    if problems:
        raise SystemExit('hi 构建中止：lo LUT 与当前目标不一致，请先用当前目标重建 lo LUT：\n  '
                         + '\n  '.join(problems))
    if verbose:
        print('  lo LUT 指纹校验通过（icc %s…）' % str(fp_lo.get('icc_md5', ''))[:8], flush=True)


def _lo_search(kb, lab, c0, lo_k, hi_k, verbose=False, t0=None, de_tol=None, progress=None):
    """lo 路径 K 搜索（v5.13ac）：粗扫 0.05 + 局部细扫 0.01。

    旧实现对每点按 1%（94 档）全扫 [0, cap]，取「de≤DE_TOL 中 TAC 最小」→ 476 s（旧 936k 网格）。
    实测（30k 网格点）de≤tol 的可行 K 集合 100% 是单区间，但 min-TAC 只有 92.4%
    落在可行上界（7.7% 在更低 K）→ 纯二分一致率 92.4%，达不到 99.5% 目标，
    故采用任务书第二方案：粗扫定位 TAC/de 最低的粗档，再在该档
    ±LO_FINE_PER_SIDE 个旧 1% 细档内细扫；最终选择只用细档（与旧网格同点）。
    一致性实测：30k 点对旧全扫 |ΔK|<0.01 占 99.99%，has_ok 一致 100%。

    返回 (k_t, cmy, has_ok)。
    """
    import time as _t
    import lut_cmyk as L
    de_tol = L.DE_TOL if de_tol is None else float(de_tol)
    Np = len(lab)
    t0 = _t.time() if t0 is None else t0
    w_range = np.maximum(hi_k - lo_k, 1e-9)
    n1 = np.maximum(np.floor(w_range / LO_SCAN_FINE).astype(np.int64), 1)   # 细步数
    n_coarse = int(round(1.0 / LO_SCAN_COARSE)) + 1
    coarse_fracs = np.linspace(0.0, 1.0, n_coarse)
    coarse_center = np.zeros(Np, np.int64)
    coarse_tac = np.full(Np, np.inf)
    coarse_de = np.full(Np, np.inf)
    coarse_has = np.zeros(Np, bool)
    for ci, cf in enumerate(coarse_fracs):
        k_c = lo_k + cf * w_range
        cmy_c, de_c = kb._solve(lab, k_c, c0[:, :3], iters=LO_SOLVE_ITERS,
                                jac_every=2, per_point=True)
        tac_c = cmy_c.sum(1) + k_c
        idx_c = np.round(cf * n1).astype(np.int64)
        ok_c = de_c <= de_tol
        better_ok = ok_c & (tac_c < coarse_tac)
        if better_ok.any():
            coarse_tac[better_ok] = tac_c[better_ok]
            coarse_has[better_ok] = True
            coarse_center[better_ok] = idx_c[better_ok]
        better_de = (~coarse_has) & (de_c < coarse_de)
        if better_de.any():
            coarse_de[better_de] = de_c[better_de]
            coarse_center[better_de] = idx_c[better_de]
        if progress:
            progress('lo_coarse', ci + 1, n_coarse)
        if verbose:
            print('  lo 粗扫 %d/%d  %.0fs' % (ci + 1, n_coarse, _t.time() - t0), flush=True)
    best_ok_tac = np.full(Np, np.inf)
    best_ok_k = np.zeros(Np)
    best_ok_cmy = np.zeros((Np, 3))
    best_any_de = np.full(Np, np.inf)
    best_any_k = np.zeros(Np)
    best_any_cmy = np.zeros((Np, 3))
    n_fine = 2 * LO_FINE_PER_SIDE + 1
    for fi, off in enumerate(range(-LO_FINE_PER_SIDE, LO_FINE_PER_SIDE + 1)):
        j = np.clip(coarse_center + off, 0, n1)
        k_t_i = lo_k + (j / n1) * w_range
        cmy_i, de_i = kb._solve(lab, k_t_i, c0[:, :3], iters=LO_SOLVE_ITERS,
                                jac_every=2, per_point=True)
        tac_i = cmy_i.sum(1) + k_t_i
        m = de_i < best_any_de
        if m.any():
            best_any_de[m] = de_i[m]; best_any_k[m] = k_t_i[m]; best_any_cmy[m] = cmy_i[m]
        ok = de_i <= de_tol
        better = ok & (tac_i < best_ok_tac)
        if better.any():
            best_ok_tac[better] = tac_i[better]; best_ok_k[better] = k_t_i[better]
            best_ok_cmy[better] = cmy_i[better]
        if progress:
            progress('lo_fine', fi + 1, n_fine)
        if verbose:
            print('  lo 细扫 %d/%d  %.0fs' % (fi + 1, n_fine, _t.time() - t0), flush=True)
    has_ok = np.isfinite(best_ok_tac)
    k_t = np.where(has_ok, best_ok_k, best_any_k)
    cmy = np.where(has_ok[:, None], best_ok_cmy, best_any_cmy)
    if verbose:
        print('  lo 求到解 %d (%.1f%%)  %.0fs' % (int(has_ok.sum()), 100 * has_ok.mean(),
                                            _t.time() - t0), flush=True)
    return k_t, cmy, has_ok


def build_cyl(which='lo', nL=N_L, nH=N_H, kb=None, out_path=None, verbose=True, lo_path=None,
              tac_base=3.20, tac_top=3.30, k_max=None, cfg=None, progress=None):
    """构建柱坐标 LUT。which: 'lo' / 'hi'。

    kb      : 已构造的 KBooster（目标 ICC 由它决定）；None 时用 core 的默认目标（Japan）。
    out_path: 输出 npz 路径；None 时写 scripts/lut_cyl_{lo,hi}.npz。
    lo_path : 构建 hi 时读取的 lo LUT 路径（hi 依赖 lo 的 K）；None 时用 scripts/lut_cyl_lo.npz。
    tac_base: TAC 映射的下端（默认 320%，此值以下不动）。
    tac_top : **TAC 上限**（默认 330%，Japan 2001 Coated 规格）。
              不同印刷条件不同：US Web Coated SWOP ≈ 300%，非涂布纸更低。
    k_max   : **K 硬上限**（默认 0.93）。非涂布纸建议压到 0.85~0.88，否则暗部糊死。
    cfg     : config.BoostConfig。给出时用其中的构建期参数（de_tol / wood_guard* /
              light_gray_guard* / lut_smooth / smooth_lo_* / smooth_hi_*）；
              不给时用 lut_cmyk / 本模块的常量（旧行为，结果逐位不变）。
    """
    import lut_cmyk as L
    import core
    kmax = L.K_MAX if k_max is None else float(k_max)

    def _rep(frac, stage):
        """进度上报（0~1）。progress=None 时完全无副作用。"""
        if progress is not None:
            try:
                progress(max(0.0, min(1.0, float(frac))), stage)
            except Exception:
                pass
    # 构建期参数（v1.3.2 接线）：cfg=None 时全部回退模块常量，构建结果与旧版逐位相同
    de_tol = L.DE_TOL if cfg is None else float(cfg.de_tol)
    wood_on = L.WOOD_F_ENABLE if cfg is None else bool(cfg.wood_guard)
    wood_str = L.WOOD_F_STRENGTH if cfg is None else float(cfg.wood_guard_strength)
    lg_on = True if cfg is None else bool(cfg.light_gray_guard)
    lg_str = None if cfg is None else float(cfg.light_gray_strength)
    smooth_on = True if cfg is None else bool(cfg.lut_smooth)
    sm_lo = SMOOTH_LO if cfg is None else {
        'K': tuple(float(x) for x in cfg.smooth_lo_k),
        'CMY': tuple(float(x) for x in cfg.smooth_lo_cmy)}
    sm_hi = SMOOTH_HI if cfg is None else {
        'K1': tuple(float(x) for x in cfg.smooth_hi_k),
        'CMY1': tuple(float(x) for x in cfg.smooth_hi_cmy)}
    if kb is None:
        core._init_bf()
        kb = core._get_kb(None)
    Lg, Cg, hg = grid_axes(nL, nH, kb)
    lab3 = _grid_lab(Lg, Cg, hg, kb)
    nL2, nC, nH2 = lab3.shape[:3]
    lab = lab3.reshape(-1, 3)
    Np = len(lab)
    _rep(0.03, '网格')
    if verbose:
        print('柱坐标网格 %d × %d × %d = %d 点 (h 间隔 %.2f°~%.2f°)' % (
            nL2, nC, nH2, Np, np.diff(hg).min(), np.diff(hg).max()), flush=True)

    c0 = kb.lab_to_cmyk(lab)
    Lf = lab[:, 0]
    cap = np.minimum(L._k_cap(kb, Lf, lg_on, lg_str), kmax)
    Cstar = np.hypot(lab[:, 1], lab[:, 2])
    cmax_all = kb._cmax_at(lab)
    r_rel = Cstar / np.maximum(cmax_all, 1e-6)
    k0 = c0[:, 3]

    # （v5.13h：求解目标回到原 Lab；超色域改由「第⑤步的 Δh 约束 + 第⑥步兜底」处理）
    # v5.13ac：h 直接用网格值 hg[k]，不再从 (a,b) 反算 arctan2——
    #   C_rel=0 平面 a=b=0 时 arctan2(0,0) 的色相无定义（旧实现靠 ±0.0 分出 0/±180
    #   两组），14400 个本应相同的节点会存成 120 组解。这里 C*=0 统一取 h=0，
    #   C*>0 取网格 hg[k]（顺便去掉一次 atan2 的舍入误差）。
    _h_grid = np.tile(np.deg2rad(hg), nL2 * nC)
    h_all = np.where(Cstar > 0, _h_grid, 0.0)

    t0 = __import__('time').time()
    is_hi = (which == 'hi')
    k_lo_lut = None
    if is_hi:
        fp_now = _icc_fp(kb, tac_base, tac_top, kmax)
        lo = CylLut(lo_path or LUT_CYL_LO, kb)
        _check_lo_fp(lo, fp_now, verbose)
        k_lo_lut = lo.transform(lab)[:, 3]
        # 用户定的 K 扫描范围：(min(1.1·K0+10pp, 0.8·K_lo), 1.1·K_lo)
        lo_b = np.minimum(1.1 * k0 + 0.10, 0.8 * k_lo_lut)
        hi_b = 1.1 * k_lo_lut
        lo_k = np.clip(np.minimum(lo_b, hi_b), 0.0, kmax)
        hi_k = np.clip(np.maximum(lo_b, hi_b), 0.0, kmax)
    else:
        fp_now = _icc_fp(kb, tac_base, tac_top, kmax)
        lo_k = np.zeros(Np)
        hi_k = cap

    # ---- 选择（v5.13o）----
    #   hi：起点 0.95/1.05·K_lo 判方向 → 双向爬山（可早停）→ 硬界 [0.9·K_lo, 1.1·K_lo]
    #   lo：粗扫 0.1 + 局部细扫 0.01，de≤DE_TOL 里 TAC 最小
    #   评分 S = 5(Δh/10)² + 0.4(ΔC/30)² + 0.5(1−K)² + (ΔL/20)²（最小者胜）
    H_REF, C_REF, L_REF = 10.0, 30.0, 20.0
    best_S = np.full(Np, np.inf)
    best_S_k = np.zeros(Np)
    best_S_cmy = np.zeros((Np, 3))

    def _score(back, k_t, idx):
        h_back = np.arctan2(back[:, 2], back[:, 1])
        dh = np.abs((np.degrees(h_back - h_all[idx]) + 180.0) % 360.0 - 180.0)
        dC = np.abs(np.hypot(back[:, 1], back[:, 2]) - Cstar[idx])
        dL = np.abs(back[:, 0] - Lf[idx])
        return (5.0 * np.minimum(dh / H_REF, 1.0) ** 2 +
                0.4 * np.minimum(dC / C_REF, 1.0) ** 2 +
                0.5 * np.clip(1.0 - k_t, 0.0, 1.0) ** 2 +
                np.minimum(dL / L_REF, 1.0) ** 2)

    if is_hi:
        KL = np.clip(k_lo_lut, 1e-3, kmax)
        K_LO_LIM = np.clip(0.90 * KL, 0.0, kmax)
        K_HI_LIM = np.clip(1.10 * KL, 0.0, kmax)
        kA = np.clip(0.95 * KL, K_LO_LIM, K_HI_LIM)
        kB = np.clip(1.05 * KL, K_LO_LIM, K_HI_LIM)

        # v5.13r：K 中掺入 A2B 的 K0 —— 高亮掺入 100%，L*≤20 不掺，中间 smoothstep
        _wL = np.clip((Lf - 20.0) / 80.0, 0.0, 1.0)
        _wL = _wL * _wL * (3.0 - 2.0 * _wL)

        def _mk_k(k_raw, idx):
            wl = _wL[idx]
            return np.clip(k_raw * (1.0 - wl) + k0[idx] * wl, 0.0, kmax)

        def _eval(k_arr, cmy0, idx):
            """对一个点集求 (S, cmy, de, ke)。v5.13ac：_solve 用 per_point + jac 2。"""
            ke = _mk_k(k_arr, idx)
            cmy, de = kb._solve(lab[idx], ke, cmy0, iters=HI_SOLVE_ITERS, jac_every=2,
                                per_point=True)
            back = kb._cmyk2lab(np.concatenate([cmy, ke[:, None]], 1))
            return _score(back, ke, idx), cmy, de, ke

        _rep(0.66, 'hi 爬山')
        _all = np.arange(Np)
        SA, cmyA, deA, keA = _eval(kA, c0[:, :3], _all)
        SB, cmyB, deB, keB = _eval(kB, c0[:, :3], _all)
        up = SB < SA                                    # True → K 增大方向

        def _climb(start_K, start_S, start_cmy, start_de, start_ke, direction, iters=None):
            """单向爬山（v5.13ac：逐点早停，结果与旧 12 轮**逐位相同**）。

            只冻结「后续迭代不可能再移动」的点：步进方向被硬界 [0.90, 1.10]·K_lo
            夹住（K_nxt == K_cur）、或已经停在边界上。旧实现对这些点继续跑满 12 轮，
            每轮重算 _eval（S 不变、K 不变），纯浪费；冻结后 K/S 与旧实现完全一致。
            实测（20k 点）：K 100.00% 相同、max|ΔK|=0，爬山耗时 1.37x 提速。
            （也曾按「步长 <1e-4」冻结，能到 1.77x，但 5.6% 点 K 差到 0.104，
             超出「不改变默认分色结果」，故不用。）
            """
            iters = HI_CLIMB_ITERS if iters is None else iters
            K_cur = start_K.copy(); S_cur = start_S.copy()
            cmy_cur = start_cmy.copy(); de_cur = start_de.copy()
            ke_cur = start_ke.copy()
            step = np.maximum(HI_CLIMB_STEP * KL, 0.002)
            act = np.ones(len(K_cur), bool)
            for _it in range(iters):
                idx = np.flatnonzero(act)
                if len(idx) == 0:
                    break
                K_nxt = np.clip(K_cur[idx] + direction[idx] * step[idx],
                                K_LO_LIM[idx], K_HI_LIM[idx])
                S_nxt, cmy_nxt, de_nxt, ke_nxt = _eval(K_nxt, cmy_cur[idx], idx)
                improved = (S_nxt < S_cur[idx]) & (np.abs(K_nxt - K_cur[idx]) > 1e-9)
                at_bound = np.abs(K_nxt - K_cur[idx]) < 1e-9
                gi = idx[improved]
                K_cur[gi] = K_nxt[improved]; S_cur[gi] = S_nxt[improved]
                cmy_cur[gi] = cmy_nxt[improved]; de_cur[gi] = de_nxt[improved]
                ke_cur[gi] = ke_nxt[improved]
                not_imp = ~improved
                step[idx[not_imp]] *= 0.5
                act[idx[not_imp & at_bound]] = False
            return K_cur, S_cur, cmy_cur, de_cur, ke_cur

        # v5.13p 双向验证：主方向 + 反方向各爬一次，取 S 更小者
        dirn = np.where(up, 1.0, -1.0)
        K1, S1, cmy1, de1, ke1 = _climb(
            np.where(up, kB, kA), np.where(up, SB, SA),
            np.where(up[:, None], cmyB, cmyA), np.where(up, deB, deA),
            np.where(up, keB, keA), dirn)
        K2, S2, cmy2, de2, ke2 = _climb(
            np.where(up, kA, kB), np.where(up, SA, SB),
            np.where(up[:, None], cmyA, cmyB), np.where(up, deA, deB),
            np.where(up, keA, keB), -dirn)
        use1 = S1 <= S2
        K_cur = np.where(use1, K1, K2)
        S_cur = np.where(use1, S1, S2)
        cmy_cur = np.where(use1[:, None], cmy1, cmy2)
        de_cur = np.where(use1, de1, de2)
        ke_cur = np.where(use1, ke1, ke2)
        _rep(0.78, 'hi 爬山')
        best_S = S_cur
        best_S_k = ke_cur          # v5.13r：存掺入 K0 之后的 K
        best_S_cmy = cmy_cur
        k_t = best_S_k
        cmy = best_S_cmy
        if verbose:
            print('  爬山完成 %d 点  %.0fs' % (
                Np, __import__('time').time() - t0), flush=True)
    else:
        # ---- lo：粗扫 0.05 + 局部细扫 0.01（实现见模块级 _lo_search）----
        def _lo_prog(stage, d, t):
            f = float(d) / max(float(t), 1.0)
            frac = 0.03 + 0.60 * ((0.7 * f) if stage == 'lo_coarse' else (0.7 + 0.3 * f))
            _rep(frac, 'lo 搜索')
        k_t, cmy, _has_ok = _lo_search(kb, lab, c0, lo_k, hi_k, verbose=verbose, t0=t0,
                                      de_tol=de_tol, progress=_lo_prog)

    # ---- 顺序（v5.13s）：中性灰补 K 在前，木色保护在后 ----
    #   （木色保护会把 K 降下来，必须放在中性灰补 K 之后，否则被补 K 覆盖）
    # hi 中性灰补 K（掺入 lo 的 K）
    if is_hi:
        _rep(0.80, 'hi 中性灰补 K')
        NEU_MIX, R_FULL, R_MAX = 1.00, 0.08, 0.22   # v5.13d：最大掺入 100%（原 80%）
        L_LO, L_HI, L_FADE = 20.0, 70.0, 8.0
        ss = lambda x: np.clip(x, 0, 1) ** 2 * (3 - 2 * np.clip(x, 0, 1))
        wl = ss((Lf - L_LO) / L_FADE) * (1 - ss((Lf - L_HI) / L_FADE))
        wr = 1 - ss((r_rel - R_FULL) / (R_MAX - R_FULL))
        k_tgt = np.clip(np.maximum(k_t + NEU_MIX * (wl * wr) * (k_lo_lut - k_t), k_t),
                        0.0, kmax)
        moved = k_tgt > k_t + 1e-6
        if moved.any():
            k_prev = k_t.copy()
            cmy = cmy.copy()
            # v5.13ac：只对发生 K 变化的点（实测 145k/936k）做重解；旧实现每轮都在
            # 全 936k 点上重解，未动的点在做恒等迭代。未变点保留 climb/前序结果。
            sub = np.flatnonzero(moved)
            cmy_s = cmy[sub].copy()
            k_s = k_tgt[sub].copy()
            k_ref = k_prev[sub]
            for _r in range(3):
                cmy_try, de_n = kb._solve(lab[sub], k_s, cmy_s, iters=12,
                                          jac_every=2, per_point=True)
                ok_n = de_n <= de_tol
                cmy_s[ok_n] = cmy_try[ok_n]
                k_s[~ok_n] = 0.5 * (k_ref[~ok_n] + k_s[~ok_n])
                if ok_n.all():
                    break
            cmy[sub] = cmy_s
            k_tgt[sub] = k_s
            k_t = k_tgt
            if verbose:
                print('  中性灰补 K %d 点 K 均 %+.1fpp' % (
                    int(moved.sum()), (k_t[moved] - k_prev[moved]).mean() * 100), flush=True)

    _rep(0.84, '木色保护')
    # 木色保护
    if wood_on:
        wb = L._wood_bump(lab[:, 0], lab[:, 1], lab[:, 2])
        hit = wb > 0.01
        if hit.any():
            k_before = k_t[hit].copy(); cmy_h = cmy[hit].copy()
            lab_h = lab[hit]; wbh = wb[hit]
            k_final = k_before.copy(); cmy_final = cmy_h.copy()
            s = np.full(len(wbh), wood_str)
            active = wbh > 0.02
            for _r in range(L.WOOD_F_BACKOFF_ROUNDS):
                if not active.any():
                    break
                idx = np.where(active)[0]
                k_try = np.maximum(k_before[idx] * (1.0 - s[idx] * wbh[idx]), lo_k[hit][idx])
                cmy_try, de_try = kb._solve(lab_h[idx], k_try, cmy_final[idx], iters=10,
                                            jac_every=2, per_point=True)
                ok = de_try <= L.WOOD_F_MAXDE
                gi = idx[ok]
                k_final[gi] = k_try[ok]; cmy_final[gi] = cmy_try[ok]
                active[idx[ok]] = False
                s[idx[~ok]] *= 0.5
            k_t[hit] = k_final; cmy[hit] = cmy_final
            if verbose:
                print('  木色保护 %d 点' % int(hit.sum()), flush=True)

    _rep(0.88, '平滑')
    # ---- 平滑 ----
    out = np.concatenate([cmy, k_t[:, None]], 1).reshape(nL2, nC, nH2, 4)

    t_s = __import__('time').time()
    de_f = None
    if not smooth_on:
        if verbose:
            print('  平滑已关闭（lut_smooth=False）', flush=True)
    elif is_hi:
        c1 = sm_hi
        _kK = _mk_kern3(*c1['K1'])
        _kC = _mk_kern3(*c1['CMY1'])
        # v5.13aa：不解 K（黄金分割反解在相邻格点不稳定，实测 K 锯齿 4~26 级），
        #   直接用超强平滑后的 K，再用它重解 CMY 恢复配套。
        kk = np.clip(_blur3d(out[..., 3].copy(), *_kK), 0.0, kmax)
        cmy_new, _ = kb._solve(lab, kk.reshape(-1), out[..., :3].reshape(-1, 3), iters=10,
                               jac_every=2, per_point=True)
        cmy_new = cmy_new.reshape(nL2, nC, nH2, 3)
        cmy_new = np.stack([_blur3d(cmy_new[..., i], *_kC) for i in range(3)], axis=3)
        # v5.13aa：不解 K（黄金分割反解在相邻格点不稳定，实测 K 锯齿 4~26 级）
        # v5.13q：去掉后两次平滑（K2 / CMY2），只保留前两次（K1 / CMY1）
        # v5.13r：解 CMY 前把 K 与 K0 掺入（高亮 100% → L*<=20 0%）
        _wL2 = np.clip((Lf - 20.0) / 80.0, 0.0, 1.0)
        _wL2 = (_wL2 * _wL2 * (3.0 - 2.0 * _wL2)).reshape(nL2, nC, nH2)
        kk2 = np.clip(kk * (1.0 - _wL2) + k0.reshape(nL2, nC, nH2) * _wL2, 0.0, kmax)
        # B-07（v1.3.5）**实测否决，保持原流程**：上面那次 CMY 平滑会被第二次 _solve
        #   抵消（solve 的输出是 (lab,K) 的确定函数）。但要「修」它只有两条路，实测都不划算：
        #   ① BACKLOG 原方案（先掺 K0 再平滑、取消第二次 solve）：K 占比 24.5%→28.1%、
        #      C=0 列 K 0.466→0.565、可达区 de 0.032→0.264（8x）——K 分布被破坏；
        #   ② 把 CMY 平滑挪到最后：K 分布恢复，但可达区 de 仍 0.032→0.238（7.5x），
        #      而 8-bit 邻格差（CMY h p95 7→9）与真实图 ΔE（mean 0.11，插值差 0.0035）
        #      都没有可测量的改善 → 收益不抵代价。
        #   结论：CMY 平滑被抵消是**刻意的取舍**（拿一点格点噪声换 7.5x 的节点精度），
        #   不是 bug；保留原流程，BACKLOG B-07 记为「已评估否决」。
        cmy_new2, de_f = kb._solve(lab, kk2.reshape(-1), cmy_new.reshape(-1, 3), iters=10,
                                   jac_every=2, per_point=True)
        cmy_new2 = cmy_new2.reshape(nL2, nC, nH2, 3)
        out = np.concatenate([cmy_new2, kk2[..., None]], axis=3)
    else:
        c2 = sm_lo
        _kK = _mk_kern3(*c2['K'])
        _kC = _mk_kern3(*c2['CMY'])
        kk = np.clip(_blur3d(out[..., 3].copy(), *_kK), 0.0, kmax)
        cmy_new, de_f = kb._solve(lab, kk.reshape(-1), out[..., :3].reshape(-1, 3), iters=10,
                                  jac_every=2, per_point=True)
        cmy_new = cmy_new.reshape(nL2, nC, nH2, 3)
        cmy_new = np.stack([_blur3d(cmy_new[..., i], *_kC) for i in range(3)], axis=3)
        out = np.concatenate([cmy_new, kk[..., None]], axis=3)
    # TAC 压缩（v5.13t）：只压「最高的 5%」，压到 330%
    #   阈值 = TAC 的 P95（离散采样估计，避免全网格排序；当前网格 466752 点）
    #   —— 不用全图最大 TAC 当阈值（那样一两个极端点会把整片区域拖进压缩）
    # v5.13v：TAC 映射（不是减法）
    #   把 (320%, P95) 线性映射到 (320%, 330%)；超出 P95 的部分按同斜率继续
    #   例：P95=340 时 (320,340)->(320,330)，380 映射到 320+(380-320)*10/20 = 350
    # v5.13x：平滑后重新计算 TAC（原代码的 tac2 是平滑前的，映射会作用在错的值上）
    _rep(0.94, 'TAC 映射')
    tac2 = out.sum(3)
    _flat = tac2.ravel()
    _step = max(1, len(_flat) // 200000)
    _p95 = float(np.percentile(_flat[::_step], 95.0))
    TAC_BASE, TAC_TOP = float(tac_base), float(tac_top)
    # 注意：所有 TAC>320 的点都参与映射（322 也会被压到 321，当 scale=0.5 时）
    # 只有 P95>330 才需要压；P95<=330 时 TAC 已合格，不映射（避免 scale>1 放大）
    over = tac2 > TAC_BASE
    if over.any() and _p95 > TAC_TOP:
        _scale = (TAC_TOP - TAC_BASE) / (_p95 - TAC_BASE)
        target_tac = TAC_BASE + (tac2[over] - TAC_BASE) * _scale
        k3 = out[..., 3][over]; c3 = out[..., :3][over]
        csum = c3.sum(1)
        target_csum = np.maximum(target_tac - k3, 0.0)
        sc = np.clip(target_csum / np.maximum(csum, 1e-9), 0, 1)
        out[..., :3][over] = c3 * sc[:, None]
    if verbose:
        print('  TAC map: P95=%.0f%%  scale=%.3f  over320 %d (%.1f%%)' % (
            _p95 * 100, (TAC_TOP - TAC_BASE) / max(_p95 - TAC_BASE, 1e-6),
            int(over.sum()), 100 * over.mean()), flush=True)

    # v5.13ac：TAC 映射会改约 12% 格点的 CMY，之前打印的 de_f 是映射前的，不能当
    # 验收值。这里对**映射后的最终 out** 重算一次 de，作为构建质量指标。
    t_tac = __import__('time').time()
    de_fin = np.linalg.norm(kb._cmyk2lab(np.ascontiguousarray(out.reshape(-1, 4))) - lab, axis=1)
    if verbose and smooth_on:
        print('  平滑 %.0fs de均 %.3f p95 %.3f（映射前）' % (
            __import__('time').time() - t_s, float(de_f.mean()),
            float(np.percentile(de_f, 95))), flush=True)
        print('  TAC 后 de均 %.3f p95 %.3f max %.3f（重算 %.0fs）' % (
            float(de_fin.mean()), float(np.percentile(de_fin, 95)), float(de_fin.max()),
            __import__('time').time() - t_tac), flush=True)

    _rep(0.98, '存盘')
    p = out_path or (LUT_CYL_HI if is_hi else LUT_CYL_LO)
    q = np.round(np.clip(out, 0.0, 1.0) * 65535.0).astype(np.uint16)
    np.savez_compressed(p, lut=q, Lg=Lg.astype(np.float32), Cg=Cg.astype(np.float32),
                        hg=hg.astype(np.float32), nL=np.int32(nL2), nC=np.int32(nC),
                        nH=np.int32(nH2), fp=np.array(json.dumps(fp_now)))
    if verbose:
        print('存盘 %s  %.1f MB  总用时 %.0fs' % (
            p, os.path.getsize(p) / 1048576, __import__('time').time() - t0), flush=True)
    _rep(1.0, '完成')
    return out


class CylLut:
    """柱坐标 LUT：Lab → CMYK，三线性插值（h 周期）。接口同 LUTSeparator.transform。"""

    def __init__(self, path, kb=None):
        z = np.load(path)
        lut = z['lut']
        if lut.dtype == np.uint16:
            lut = lut.astype(np.float32) / 65535.0
        elif lut.dtype == np.uint8:
            lut = lut.astype(np.float32) / 255.0
        self.lut = lut.astype(np.float32, copy=False)
        self.Lg = z['Lg'].astype(np.float32)
        self.Cg = z['Cg'].astype(np.float32)
        self.hg = z['hg'].astype(np.float32)
        # v5.13ac：目标指纹（旧 LUT 无此键 → None，只告警）
        self.fingerprint = None
        if 'fp' in z.files:
            try:
                self.fingerprint = json.loads(str(z['fp'].item()))
            except Exception:
                self.fingerprint = None
        z.close()
        self.nL, self.nC, self.nH = len(self.Lg), len(self.Cg), len(self.hg)
        self.flat = np.ascontiguousarray(self.lut.reshape(-1, 4))
        self._kb = kb
        self._gpu = None            # None=未探测；False=不可用；dict=GPU 资源
        self._build_tables()

    def _build_tables(self):
        # h 逆映射表：0.1° 分辨率 → (i0, i1, frac)
        NH_T = 3600
        hs = np.arange(NH_T) * (360.0 / NH_T)
        hg = self.hg.astype(np.float64)
        nH = self.nH
        ih = np.searchsorted(hg, hs) - 1
        wrap = ih >= nH - 1
        low = ih < 0
        i0 = np.clip(ih, 0, nH - 1)
        i1 = np.minimum(i0 + 1, nH - 1)
        fr = np.where(ih >= 0, (hs - hg[i0]) / np.maximum(hg[i1] - hg[i0], 1e-6), 0.0)
        fr = np.where(wrap, (hs - hg[nH - 1]) / max(360.0 - hg[nH - 1], 1e-6), fr)
        i0 = np.where(low, 0, i0)
        i1 = np.where(wrap, 0, i1)
        fr = np.clip(np.where(low, 0.0, fr), 0, 1)
        self._h_i0 = i0.astype(np.int32)
        self._h_i1 = i1.astype(np.int32)
        self._h_fr = fr.astype(np.float32)
        # C_rel 反解表：Cg 单调递增 → 1024 项线性插值
        NC_T = 1024
        cs = np.linspace(self.Cg[0], self.Cg[-1], NC_T)
        idx = np.interp(cs, self.Cg, np.arange(self.nC))
        c0 = np.floor(idx).astype(np.int32)
        c0 = np.minimum(c0, self.nC - 2)
        self._c_tab0 = c0
        self._c_tabf = (idx - c0).astype(np.float32)
        self._c_max = float(self.Cg[-1])

    @property
    def kb(self):
        if self._kb is None:
            import core
            core._init_bf()
            self._kb = core._get_kb(None)
        return self._kb

    # ---------- 插值（v5.15：GPU 优先，numpy 回退）----------
    GPU_MIN_PIXELS = 4_000_000      # 小于 4MP 走 numpy（GPU 启动开销不划算）
    GPU_MAX_CHUNK = 1_000_000       # 单块上限（v5.13ac：4M→1M，显存峰值可控）
    NUMPY_CHUNK = 131_072           # numpy 单块像素数（保证 8 个 gather 缓冲留在缓存）
    NUMPY_THREADS = int(os.environ.get('KBOOST_LUT_THREADS', '8') or 8)
    NUMPY_THREAD_MIN = 1_000_000    # 小于 1MP 单线程（线程启动开销不划算）

    def _gpu_ready(self):
        """懒加载 GPU 资源；不可用返回 None（并缓存 False 不再重试）。"""
        if self._gpu is not None:
            return self._gpu or None
        self._gpu = False
        try:
            import lut_backend
            if lut_backend.FORCE_CPU:
                return None
            torch, dev = lut_backend.pick_device()
            if torch is None or dev is None:
                return None
            kb = self.kb
            # 索引计算保持 float64（与 numpy 路径位一致）；LUT 与权重走 float32（gather 快）
            cmax_Lg = torch.from_numpy(np.ascontiguousarray(kb._cmax_Lg, np.float64)).to(dev)
            cmax_hg = torch.from_numpy(np.ascontiguousarray(kb._cmax_hg, np.float64)).to(dev)
            dL = float(kb._cmax_Lg[1] - kb._cmax_Lg[0]) if len(kb._cmax_Lg) > 1 else 2.0
            dh = float(kb._cmax_hg[1] - kb._cmax_hg[0]) if len(kb._cmax_hg) > 1 else 6.0
            self._gpu = dict(
                torch=torch, dev=dev,
                lut=torch.from_numpy(self.flat).to(dev),                 # float32
                c_tab0=torch.from_numpy(self._c_tab0.astype(np.int64)).to(dev),
                c_tabf=torch.from_numpy(self._c_tabf.astype(np.float32)).to(dev),
                h_i0=torch.from_numpy(self._h_i0.astype(np.int64)).to(dev),
                h_i1=torch.from_numpy(self._h_i1.astype(np.int64)).to(dev),
                h_fr=torch.from_numpy(self._h_fr.astype(np.float32)).to(dev),
                cmax=torch.from_numpy(np.ascontiguousarray(kb._cmax, np.float64)).to(dev),
                cmax_Lg=cmax_Lg, cmax_hg=cmax_hg,
                cmax_dL=dL, cmax_dh=dh,
                cmax_nL=int(len(kb._cmax_Lg)), cmax_nH=int(len(kb._cmax_hg)),
            )
            return self._gpu
        except Exception:
            self._gpu = False
            return None

    def _cmax_gpu(self, L, h, g):
        """Cmax(L,h) 双线性（GPU 版，float64 计算，与 KBooster._cmax_at_h 位一致）。"""
        torch = g['torch']
        li = torch.clamp((L - g['cmax_Lg'][0]) / g['cmax_dL'], 0.0, g['cmax_nL'] - 1.001)
        hj = torch.clamp((h - g['cmax_hg'][0]) / g['cmax_dh'], 0.0, g['cmax_nH'] - 1.001)
        l0 = torch.floor(li).long()
        l1 = torch.clamp(l0 + 1, max=g['cmax_nL'] - 1)
        h0 = torch.floor(hj).long()
        h1 = torch.clamp(h0 + 1, max=g['cmax_nH'] - 1)
        fl = li - l0.to(li.dtype)
        fh = hj - h0.to(hj.dtype)
        tab = g['cmax']
        return (tab[l0, h0] * (1 - fl) * (1 - fh) + tab[l1, h0] * fl * (1 - fh) +
                tab[l0, h1] * (1 - fl) * fh + tab[l1, h1] * fl * fh)

    def _transform_gpu_chunk(self, lab, g):
        """float64 索引 + float32 gather（v5.13ac：旧版整条链路 float64，fp64 慢 32~64x）。"""
        torch = g['torch']
        L, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
        C = torch.sqrt(a * a + b * b)
        h = torch.remainder(torch.rad2deg(torch.atan2(b, a)) + 360.0, 360.0)
        crel = torch.clamp(C / torch.clamp(self._cmax_gpu(L, h, g), min=1e-6),
                           0.0, self._c_max)
        # L 索引（float64 → int64）
        li = torch.clamp((L - self.Lg[0]) / (self.Lg[-1] - self.Lg[0]) * (self.nL - 1),
                         0.0, self.nL - 1.001)
        l0 = torch.floor(li).long()
        l1 = torch.clamp(l0 + 1, max=self.nL - 1)
        fl = (li - l0.to(li.dtype)).to(torch.float32)
        # C 索引（查反解表；表里已是 float32 权重）
        nct = len(self._c_tab0)
        ci = torch.clamp(crel / self._c_max * (nct - 1), 0.0, float(nct - 1)).long()
        c0 = g['c_tab0'][ci]
        c1 = torch.clamp(c0 + 1, max=self.nC - 1)
        fc = g['c_tabf'][ci]
        # h 索引（查逆映射表）
        nhi = len(self._h_i0)
        hi_ = torch.clamp((h * 10.0).long(), 0, nhi - 1)
        i0 = g['h_i0'][hi_]
        i1 = g['h_i1'][hi_]
        fh = g['h_fr'][hi_]
        # 8 点三线性（float32）
        nH, nC = self.nH, self.nC
        f = g['lut']
        b00 = (l0 * nC + c0) * nH
        b01 = (l0 * nC + c1) * nH
        b10 = (l1 * nC + c0) * nH
        b11 = (l1 * nC + c1) * nH
        one_fh = (1.0 - fh)[:, None]
        fh_ = fh[:, None]
        one_fc = (1.0 - fc)[:, None]
        fc_ = fc[:, None]
        one_fl = (1.0 - fl)[:, None]
        fl_ = fl[:, None]
        c00 = f[b00 + i0] * one_fh + f[b00 + i1] * fh_
        c01 = f[b01 + i0] * one_fh + f[b01 + i1] * fh_
        c10 = f[b10 + i0] * one_fh + f[b10 + i1] * fh_
        c11 = f[b11 + i0] * one_fh + f[b11 + i1] * fh_
        r0 = c00 * one_fc + c01 * fc_
        r1 = c10 * one_fc + c11 * fc_
        return (r0 * one_fl + r1 * fl_).cpu().numpy()

    def transform(self, lab):
        lab = np.asarray(lab)
        if len(lab) >= self.GPU_MIN_PIXELS:
            try:
                g = self._gpu_ready()
                if g is not None:
                    out = np.empty((len(lab), 4), np.float32)
                    for s in range(0, len(lab), self.GPU_MAX_CHUNK):
                        chunk = np.ascontiguousarray(lab[s:s + self.GPU_MAX_CHUNK], np.float64)
                        t = g['torch'].from_numpy(chunk).to(g['dev'])
                        out[s:s + len(chunk)] = self._transform_gpu_chunk(t, g)
                    return out
            except Exception:
                # GPU 异常（OOM/驱动/显存不足）→ 关掉 GPU，回退 numpy，不崩给用户
                self._gpu = False
        return self._transform_numpy(lab)

    # ---------- numpy（v5.13ac：分块 + np.take(out=) + 线程）----------
    def _transform_numpy_range(self, lab, s, e, kb, out):
        """处理 [s,e) 区间；分块用预分配的 np.take(out=) 缓冲，数值与旧实现逐位一致。

        例：17.7 MP 实测 单线程 14.7 s → 8 线程 4.6 s；8 线程与单线程输出逐位相同。
        """
        with _XFORM_SEM:
            CH = self.NUMPY_CHUNK
            m = min(CH, e - s)
            bufs = [np.empty((m, 4), np.float32) for _ in range(8)]
            nH, nC = self.nH, self.nC
            f = self.flat
            nct = len(self._c_tab0)
            nhi = len(self._h_i0)
            Lg0 = self.Lg[0]; Lg_span = self.Lg[-1] - self.Lg[0]
            for cs in range(s, e, CH):
                ce = min(cs + CH, e)
                mm = ce - cs
                labc = lab[cs:ce]
                L = labc[:, 0]; a = labc[:, 1]; b = labc[:, 2]
                C = np.hypot(a, b)
                h = (np.degrees(np.arctan2(b, a)) + 360.0) % 360.0
                crel = np.clip(C / np.maximum(kb._cmax_at_h(L, h), 1e-6), 0.0, self._c_max)
                li = np.clip((L - Lg0) / Lg_span * (self.nL - 1), 0, self.nL - 1.001)
                l0 = np.floor(li).astype(np.int64)
                l1 = np.minimum(l0 + 1, self.nL - 1)
                fl = (li - l0).astype(np.float32)
                ci = (crel / self._c_max * (nct - 1)).astype(np.int64)
                ci = np.clip(ci, 0, nct - 1)
                c0 = self._c_tab0[ci].astype(np.int64)
                c1 = np.minimum(c0 + 1, self.nC - 1)
                fc = self._c_tabf[ci]
                hi_ = np.clip((h * 10.0).astype(np.int64), 0, nhi - 1)
                i0 = self._h_i0[hi_].astype(np.int64)
                i1 = self._h_i1[hi_].astype(np.int64)
                fh = self._h_fr[hi_]
                b00 = (l0 * nC + c0) * nH
                b01 = (l0 * nC + c1) * nH
                b10 = (l1 * nC + c0) * nH
                b11 = (l1 * nC + c1) * nH
                idx8 = (b00 + i0, b00 + i1, b01 + i0, b01 + i1,
                        b10 + i0, b10 + i1, b11 + i0, b11 + i1)
                for k in range(8):
                    np.take(f, idx8[k], axis=0, out=bufs[k][:mm])
                v = bufs
                one_fh = 1.0 - fh
                one_fc = 1.0 - fc
                one_fl = 1.0 - fl
                c00 = v[0][:mm] * one_fh[:, None] + v[1][:mm] * fh[:, None]
                c01 = v[2][:mm] * one_fh[:, None] + v[3][:mm] * fh[:, None]
                c10 = v[4][:mm] * one_fh[:, None] + v[5][:mm] * fh[:, None]
                c11 = v[6][:mm] * one_fh[:, None] + v[7][:mm] * fh[:, None]
                r0 = c00 * one_fc[:, None] + c01 * fc[:, None]
                r1 = c10 * one_fc[:, None] + c11 * fc[:, None]
                out[cs:ce] = r0 * one_fl[:, None] + r1 * fl[:, None]

    def _transform_numpy(self, lab):
        lab = np.asarray(lab, np.float64)
        n = len(lab)
        kb = self.kb
        out = np.empty((n, 4), np.float32)
        nw = 1
        if n >= self.NUMPY_THREAD_MIN:
            nw = max(1, min(self.NUMPY_THREADS, n // self.NUMPY_CHUNK))
        if nw <= 1:
            self._transform_numpy_range(lab, 0, n, kb, out)
            return out
        from concurrent.futures import ThreadPoolExecutor
        bounds = [int(round(i * n / nw)) for i in range(nw + 1)]
        with ThreadPoolExecutor(max_workers=nw) as ex:
            futs = [ex.submit(self._transform_numpy_range, lab, bounds[i], bounds[i + 1], kb, out)
                    for i in range(nw)]
            for fu in futs:
                fu.result()
        return out


if __name__ == '__main__':
    import sys
    which = sys.argv[1] if len(sys.argv) > 1 else 'lo'
    build_cyl(which)

