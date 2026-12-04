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
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
LUT_CYL_LO = os.path.join(HERE, 'lut_cyl_lo.npz')
LUT_CYL_HI = os.path.join(HERE, 'lut_cyl_hi.npz')

# ---- 出厂网格参数（v5.13 实测最优）----
N_L, N_H = 120, 120           # L 轴 / h 轴档数
N_C_IN, N_C_OUT = 60, 5       # C 轴：0~1.0 用 60 档，1.0~1.2 用 5 档
C_Q = 1.3                     # C_rel 幂刻度指数
C_MAX_OUT = 1.2               # C_rel 上限（超色域兜底带）

# ---- 色域外保护带 / 平滑（构建用）----
SMOOTH_LO = dict(K=(2, 2.4), CMY=(1, 1.0))          # lo: 5³σ2.4 / 3³σ1.0（v5.13ab 加强）
SMOOTH_HI = dict(K1=(6, 3.6), CMY1=(3, 2.2),        # hi 四步（v5.13e：全部大幅加强，含 CMY极轻微）
                 K2=(6, 3.6), CMY2=(2, 0.8))        # K超强 → CMY中等 → K轻微 → CMY极轻微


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
    lab[..., 1] = rad * np.cos(np.deg2rad(HH_))
    lab[..., 2] = rad * np.sin(np.deg2rad(HH_))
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


def _blur3d(a, kern):
    """L/C 轴 edge，h 轴周期 wrap"""
    return _blur_axis(_blur_axis(_blur_axis(a, kern, 0, False), kern, 1, False), kern, 2, True)


def _solve_k_for_cmy(kb, lab, cmy, k_lo, k_hi, iters=8):
    """固定 CMY，黄金分割求 ΔE 最小的 K（hi 四步平滑的第 ④ 步）"""
    import lut_cmyk as L
    a = np.clip(k_lo, 0.0, L.K_MAX).copy()
    b = np.clip(k_hi, 0.0, L.K_MAX).copy()
    phi = 0.6180339887
    for _ in range(iters):
        m1 = b - phi * (b - a)
        m2 = a + phi * (b - a)
        d1 = np.linalg.norm(kb._cmyk2lab(np.concatenate([cmy, m1[:, None]], 1)) - lab, axis=1)
        d2 = np.linalg.norm(kb._cmyk2lab(np.concatenate([cmy, m2[:, None]], 1)) - lab, axis=1)
        left = d1 < d2
        b = np.where(left, m2, b)
        a = np.where(left, a, m1)
    return 0.5 * (a + b)


def build_cyl(which='lo', nL=N_L, nH=N_H, kb=None, out_path=None, verbose=True, lo_path=None,
              tac_base=3.20, tac_top=3.30, k_max=None):
    """构建柱坐标 LUT。which: 'lo' / 'hi'。

    kb      : 已构造的 KBooster（目标 ICC 由它决定）；None 时用 core 的默认目标（Japan）。
    out_path: 输出 npz 路径；None 时写 scripts/lut_cyl_{lo,hi}.npz。
    lo_path : 构建 hi 时读取的 lo LUT 路径（hi 依赖 lo 的 K）；None 时用 scripts/lut_cyl_lo.npz。
    tac_base: TAC 映射的下端（默认 320%，此值以下不动）。
    tac_top : **TAC 上限**（默认 330%，Japan 2001 Coated 规格）。
              不同印刷条件不同：US Web Coated SWOP ≈ 300%，非涂布纸更低。
    k_max   : **K 硬上限**（默认 0.93）。非涂布纸建议压到 0.85~0.88，否则暗部糊死。
    """
    import lut_cmyk as L
    import core
    kmax = L.K_MAX if k_max is None else float(k_max)
    if kb is None:
        core._init_bf()
        kb = core._get_kb(None)
    Lg, Cg, hg = grid_axes(nL, nH, kb)
    lab3 = _grid_lab(Lg, Cg, hg, kb)
    nL2, nC, nH2 = lab3.shape[:3]
    lab = lab3.reshape(-1, 3)
    Np = len(lab)
    if verbose:
        print('柱坐标网格 %d × %d × %d = %d 点 (h 间隔 %.2f°~%.2f°)' % (
            nL2, nC, nH2, Np, np.diff(hg).min(), np.diff(hg).max()), flush=True)

    c0 = kb.lab_to_cmyk(lab)
    Lf = lab[:, 0]
    cap = np.minimum(L._k_cap(kb, Lf), kmax)
    Cstar = np.hypot(lab[:, 1], lab[:, 2])
    cmax_all = kb._cmax_at(lab)
    r_rel = Cstar / np.maximum(cmax_all, 1e-6)
    k0 = c0[:, 3]

    # （v5.13h：求解目标回到原 Lab；超色域改由「第⑤步的 Δh 约束 + 第⑥步兜底」处理）
    h_all = np.arctan2(lab[:, 2], lab[:, 1])

    t0 = __import__('time').time()
    is_hi = (which == 'hi')
    k_lo_lut = None
    if is_hi:
        lo = CylLut(lo_path or LUT_CYL_LO, kb)
        k_lo_lut = lo.transform(lab)[:, 3]
        # 用户定的 K 扫描范围：(min(1.1·K0+10pp, 0.8·K_lo), 1.1·K_lo)
        lo_b = np.minimum(1.1 * k0 + 0.10, 0.8 * k_lo_lut)
        hi_b = 1.1 * k_lo_lut
        lo_k = np.clip(np.minimum(lo_b, hi_b), 0.0, kmax)
        hi_k = np.clip(np.maximum(lo_b, hi_b), 0.0, kmax)
        step = L.HI_SCAN_STEP
    else:
        lo_k = np.zeros(Np)
        hi_k = cap
        step = L.SCAN_STEP

    # ---- 选择（v5.13k）：统一评分，四项乘积最小 ----
    #   S = (Δh_n + ε) × (ΔC_n + ε) × (1 − K + ε) × (ΔL_n + ε)
    #   四项归一化到 0~1（同权重）：
    #     Δh_n = min(Δh / 10°, 1)     色相差
    #     ΔC_n = min(|C*_回读 − C*_源| / 30, 1)   彩度差
    #     1−K  = 1 − K（天然 0~1，K 越大该项越小 → 奖励高 K）
    #     ΔL_n = min(|L*_回读 − L*_源| / 20, 1)   亮度差
    #   ε = 0.03：防止某项为 0 时乘积退化为 0（例如 Δh=0 就无视其他三项）
    #   lo 仍用原规则（de≤1 中 TAC 最小）
    EPS = 0.03
    H_REF, C_REF, L_REF = 10.0, 30.0, 20.0
    # ---- K 搜索（v5.13o）----
    #   hi：起点 0.95/1.05·K_lo 判方向 → 爬山逼近 → 硬界 [0.9·K_lo, 1.1·K_lo]
    #   lo：原扫描（[0, cap]，1% 自适应档数，TAC 最小）
    #   评分 S = (Δh/10)² + 0.4×(ΔC/30)² + (1−K)² + (ΔL/20)²（最小者胜）
    H_REF, C_REF, L_REF = 10.0, 30.0, 20.0
    best_ok_tac = np.full(Np, np.inf)
    best_ok_k = np.zeros(Np)
    best_ok_cmy = np.zeros((Np, 3))
    best_any_de = np.full(Np, np.inf)
    best_any_k = k0.copy()
    best_any_cmy = c0[:, :3].copy()
    best_S = np.full(Np, np.inf)
    best_S_k = np.zeros(Np)
    best_S_cmy = np.zeros((Np, 3))

    def _score(back, k_t):
        h_back = np.arctan2(back[:, 2], back[:, 1])
        dh = np.abs((np.degrees(h_back - h_all) + 180.0) % 360.0 - 180.0)
        dC = np.abs(np.hypot(back[:, 1], back[:, 2]) - Cstar)
        dL = np.abs(back[:, 0] - Lf)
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

        def _mk_k(k_raw):
            return np.clip(k_raw * (1.0 - _wL) + k0 * _wL, 0.0, kmax)

        def _eval(k_arr, cmy0):
            ke = _mk_k(k_arr)
            cmy, de = kb._solve(lab, ke, cmy0, iters=8)
            back = kb._cmyk2lab(np.concatenate([cmy, ke[:, None]], 1))
            return _score(back, ke), cmy, de, ke

        SA, cmyA, deA, keA = _eval(kA, c0[:, :3])
        SB, cmyB, deB, keB = _eval(kB, c0[:, :3])
        up = SB < SA                                    # True → K 增大方向

        def _climb(start_K, start_S, start_cmy, start_de, start_ke, direction, iters=12):
            K_cur = start_K.copy(); S_cur = start_S.copy()
            cmy_cur = start_cmy.copy(); de_cur = start_de.copy()
            ke_cur = start_ke.copy()
            step = np.maximum(0.010 * KL, 0.002)
            for _it in range(iters):
                K_nxt = np.clip(K_cur + direction * step, K_LO_LIM, K_HI_LIM)
                S_nxt, cmy_nxt, de_nxt, ke_nxt = _eval(K_nxt, cmy_cur)
                improved = (S_nxt < S_cur) & (np.abs(K_nxt - K_cur) > 1e-9)
                K_cur = np.where(improved, K_nxt, K_cur)
                S_cur = np.where(improved, S_nxt, S_cur)
                cmy_cur = np.where(improved[:, None], cmy_nxt, cmy_cur)
                de_cur = np.where(improved, de_nxt, de_cur)
                ke_cur = np.where(improved, ke_nxt, ke_cur)
                step = np.where(improved, step, step * 0.5)
            return K_cur, S_cur, cmy_cur, de_cur, ke_cur, step

        # v5.13p 双向验证：主方向 + 反方向各爬一次，取 S 更小者
        dirn = np.where(up, 1.0, -1.0)
        K1, S1, cmy1, de1, ke1, _ = _climb(
            np.where(up, kB, kA), np.where(up, SB, SA),
            np.where(up[:, None], cmyB, cmyA), np.where(up, deB, deA),
            np.where(up, keB, keA), dirn)
        K2, S2, cmy2, de2, ke2, _ = _climb(
            np.where(up, kA, kB), np.where(up, SA, SB),
            np.where(up[:, None], cmyA, cmyB), np.where(up, deA, deB),
            np.where(up, keA, keB), -dirn)
        use1 = S1 <= S2
        K_cur = np.where(use1, K1, K2)
        S_cur = np.where(use1, S1, S2)
        cmy_cur = np.where(use1[:, None], cmy1, cmy2)
        de_cur = np.where(use1, de1, de2)
        ke_cur = np.where(use1, ke1, ke2)
        best_S = S_cur
        best_S_k = ke_cur          # v5.13r：存掺入 K0 之后的 K
        best_S_cmy = cmy_cur
        # best_any（de 最小）用爬山过程的记录（近似：取当前解）
        best_any_k = ke_cur.copy()
        best_any_cmy = cmy_cur.copy()
        best_any_de = de_cur.copy()
        has_ok = np.isfinite(best_S)
        k_t = best_S_k
        cmy = best_S_cmy
        if verbose:
            print('  爬山完成 %d 点  %.0fs' % (
                Np, __import__('time').time() - t0), flush=True)
    else:
        # ---- lo：原扫描（[0, cap]，1% 自适应档数，TAC 最小）----
        w_range = np.maximum(hi_k - lo_k, 1e-9)
        n_coarse = np.maximum(np.floor(w_range / 0.01).astype(int) + 1, 2)
        n_max1 = int(n_coarse.max())
        for i in range(n_max1):
            act = n_coarse > i
            if not act.any():
                break
            idx = np.flatnonzero(act)
            frac = i / np.maximum(n_coarse[idx] - 1, 1)
            k_t_i = lo_k[idx] + frac * w_range[idx]
            cmy_i, de_i = kb._solve(lab[idx], k_t_i, c0[idx, :3], iters=10)
            tac_i = cmy_i.sum(1) + k_t_i
            m = de_i < best_any_de[idx]
            if m.any():
                gi = idx[m]
                best_any_de[gi] = de_i[m]; best_any_k[gi] = k_t_i[m]; best_any_cmy[gi] = cmy_i[m]
            ok = de_i <= L.DE_TOL
            better = ok & (tac_i < best_ok_tac[idx])
            if better.any():
                sel = idx[better]
                best_ok_tac[sel] = tac_i[better]; best_ok_k[sel] = k_t_i[better]
                best_ok_cmy[sel] = cmy_i[better]
            if verbose and (i + 1) % 5 == 0:
                print('  lo 扫描 %d/%d  %.0fs' % (i + 1, n_max1, __import__('time').time() - t0), flush=True)
        has_ok = np.isfinite(best_ok_tac)
        k_t = np.where(has_ok, best_ok_k, best_any_k)
        cmy = np.where(has_ok[:, None], best_ok_cmy, best_any_cmy)
        if verbose:
            print('  lo 求到解 %d (%.1f%%)  %.0fs' % (int(has_ok.sum()), 100 * has_ok.mean(),
                                                __import__('time').time() - t0), flush=True)

    # ---- 顺序（v5.13s）：中性灰补 K 在前，木色保护在后 ----
    #   （木色保护会把 K 降下来，必须放在中性灰补 K 之后，否则被补 K 覆盖）
    # hi 中性灰补 K（掺入 lo 的 K）
    if is_hi:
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
            for _r in range(3):
                cmy_try, de_n = kb._solve(lab, k_tgt, cmy, iters=12)
                ok_n = de_n <= L.DE_TOL
                cmy = np.where(ok_n[:, None], cmy_try, cmy)
                k_tgt = np.where(ok_n, k_tgt, 0.5 * (k_prev + k_tgt))
                if ok_n.all():
                    break
            k_t = k_tgt
            if verbose:
                print('  中性灰补 K %d 点 K 均 %+.1fpp' % (
                    int(moved.sum()), (k_t[moved] - k_prev[moved]).mean() * 100), flush=True)

    # 木色保护
    if L.WOOD_F_ENABLE:
        wb = L._wood_bump(lab[:, 0], lab[:, 1], lab[:, 2])
        hit = wb > 0.01
        if hit.any():
            k_before = k_t[hit].copy(); cmy_h = cmy[hit].copy()
            lab_h = lab[hit]; wbh = wb[hit]
            k_final = k_before.copy(); cmy_final = cmy_h.copy()
            s = np.full(len(wbh), L.WOOD_F_STRENGTH)
            active = wbh > 0.02
            for _r in range(L.WOOD_F_BACKOFF_ROUNDS):
                if not active.any():
                    break
                idx = np.where(active)[0]
                k_try = np.maximum(k_before[idx] * (1.0 - s[idx] * wbh[idx]), lo_k[hit][idx])
                cmy_try, de_try = kb._solve(lab_h[idx], k_try, cmy_final[idx], iters=10)
                ok = de_try <= L.WOOD_F_MAXDE
                gi = idx[ok]
                k_final[gi] = k_try[ok]; cmy_final[gi] = cmy_try[ok]
                active[idx[ok]] = False
                s[idx[~ok]] *= 0.5
            k_t[hit] = k_final; cmy[hit] = cmy_final
            if verbose:
                print('  木色保护 %d 点' % int(hit.sum()), flush=True)

    # ---- 平滑 ----
    out = np.concatenate([cmy, k_t[:, None]], 1).reshape(nL2, nC, nH2, 4)

    t_s = __import__('time').time()
    if is_hi:
        c1 = SMOOTH_HI
        kk = np.clip(_blur3d(out[..., 3].copy(), L._mk_kern(*c1['K1'])), 0.0, kmax)
        cmy_new, _ = kb._solve(lab, kk.reshape(-1), out[..., :3].reshape(-1, 3), iters=10)
        cmy_new = cmy_new.reshape(nL2, nC, nH2, 3)
        cmy_new = np.stack([_blur3d(cmy_new[..., i], L._mk_kern(*c1['CMY1'])) for i in range(3)], axis=3)
        # v5.13aa：跳过「解 K」（黄金分割反解在相邻格点不稳定，实测 K 锯齿 4~26 级）
        #   直接用 K 超强平滑后的 kk，再用它重解 CMY 恢复配套
        kk2 = kk.copy()
        # v5.13q：去掉后两次平滑（K2 / CMY2），只保留前两次（K1 / CMY1）
        # v5.13r：解 CMY 前把 K 与 K0 掺入（高亮 100% → L*<=20 0%）
        _wL2 = np.clip((Lf - 20.0) / 80.0, 0.0, 1.0)
        _wL2 = (_wL2 * _wL2 * (3.0 - 2.0 * _wL2)).reshape(nL2, nC, nH2)
        kk2 = np.clip(kk2 * (1.0 - _wL2) + k0.reshape(nL2, nC, nH2) * _wL2, 0.0, kmax)
        cmy_new2, de_f = kb._solve(lab, kk2.reshape(-1), cmy_new.reshape(-1, 3), iters=10)
        cmy_new2 = cmy_new2.reshape(nL2, nC, nH2, 3)
        out = np.concatenate([cmy_new2, kk2[..., None]], axis=3)
    else:
        c2 = SMOOTH_LO
        kk = np.clip(_blur3d(out[..., 3].copy(), L._mk_kern(*c2['K'])), 0.0, kmax)
        cmy_new, de_f = kb._solve(lab, kk.reshape(-1), out[..., :3].reshape(-1, 3), iters=10)
        cmy_new = cmy_new.reshape(nL2, nC, nH2, 3)
        cmy_new = np.stack([_blur3d(cmy_new[..., i], L._mk_kern(*c2['CMY'])) for i in range(3)], axis=3)
        out = np.concatenate([cmy_new, kk[..., None]], axis=3)
    # TAC 压缩（v5.13t）：只压「最高的 5%」，压到 330%
    #   阈值 = TAC 的 P95（离散采样估计，避免 93 万点全排序）
    #   —— 不用全图最大 TAC 当阈值（那样一两个极端点会把整片区域拖进压缩）
    # v5.13v：TAC 映射（不是减法）
    #   把 (320%, P95) 线性映射到 (320%, 330%)；超出 P95 的部分按同斜率继续
    #   例：P95=340 时 (320,340)->(320,330)，380 映射到 320+(380-320)*10/20 = 350
    # v5.13x：平滑后重新计算 TAC（原代码的 tac2 是平滑前的，映射会作用在错的值上）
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

    if verbose:
        print('  平滑 %.0fs de均 %.3f p95 %.3f' % (
            __import__('time').time() - t_s, float(de_f.mean()),
            float(np.percentile(de_f, 95))), flush=True)

    p = out_path or (LUT_CYL_HI if is_hi else LUT_CYL_LO)
    q = np.round(np.clip(out, 0.0, 1.0) * 65535.0).astype(np.uint16)
    np.savez_compressed(p, lut=q, Lg=Lg.astype(np.float32), Cg=Cg.astype(np.float32),
                        hg=hg.astype(np.float32), nL=np.int32(nL2), nC=np.int32(nC),
                        nH=np.int32(nH2))
    if verbose:
        print('存盘 %s  %.1f MB  总用时 %.0fs' % (
            p, os.path.getsize(p) / 1048576, __import__('time').time() - t0), flush=True)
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

    # ---------- 插值（v5.14：GPU 优先，numpy 回退）----------
    GPU_MIN_PIXELS = 4_000_000      # 小于 4MP 走 numpy（GPU 启动开销不划算）
    GPU_MAX_CHUNK = 4_000_000       # 单块上限，控制显存峰值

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
            self._gpu = dict(
                torch=torch, dev=dev,
                lut=torch.from_numpy(self.flat).to(dev),
                c_tab0=torch.from_numpy(self._c_tab0.astype(np.int64)).to(dev),
                c_tabf=torch.from_numpy(self._c_tabf).to(dev),
                h_i0=torch.from_numpy(self._h_i0.astype(np.int64)).to(dev),
                h_i1=torch.from_numpy(self._h_i1.astype(np.int64)).to(dev),
                h_fr=torch.from_numpy(self._h_fr).to(dev),
                cmax=torch.from_numpy(np.ascontiguousarray(kb._cmax)).to(dev),
                cmax_Lg0=float(kb._cmax_Lg[0]), cmax_nL=int(len(kb._cmax_Lg)),
                cmax_hg0=float(kb._cmax_hg[0]), cmax_nH=int(len(kb._cmax_hg)),
            )
            return self._gpu
        except Exception:
            self._gpu = False
            return None

    def _cmax_gpu(self, lab, g):
        """Cmax(L,h) 的双线性插值（GPU 版，与 KBooster._cmax_at 数值一致）。"""
        torch = g['torch']
        L, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
        h = torch.remainder(torch.rad2deg(torch.atan2(b, a)) + 360.0, 360.0)
        li = torch.clamp((L - g['cmax_Lg0']) / 2.0, 0.0, g['cmax_nL'] - 1.001)
        hj = torch.clamp((h - g['cmax_hg0']) / 6.0, 0.0, g['cmax_nH'] - 1.001)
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
        torch = g['torch']
        L, a, b = lab[:, 0], lab[:, 1], lab[:, 2]
        C = torch.sqrt(a * a + b * b)
        h = torch.remainder(torch.rad2deg(torch.atan2(b, a)) + 360.0, 360.0)
        crel = torch.clamp(C / torch.clamp(self._cmax_gpu(lab, g), min=1e-6),
                           0.0, self._c_max)
        # L 索引
        li = torch.clamp((L - self.Lg[0]) / (self.Lg[-1] - self.Lg[0]) * (self.nL - 1),
                         0.0, self.nL - 1.001)
        l0 = torch.floor(li).long()
        l1 = torch.clamp(l0 + 1, max=self.nL - 1)
        fl = li - l0.to(li.dtype)
        # C 索引（查反解表）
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
        # 8 点三线性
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
            g = self._gpu_ready()
            if g is not None:
                out = np.empty((len(lab), 4), np.float32)
                for s in range(0, len(lab), self.GPU_MAX_CHUNK):
                    chunk = np.ascontiguousarray(lab[s:s + self.GPU_MAX_CHUNK], np.float64)
                    t = g['torch'].from_numpy(chunk).to(g['dev'])
                    out[s:s + len(chunk)] = self._transform_gpu_chunk(t, g)
                return out
        return self._transform_numpy(lab)

    def _transform_numpy(self, lab):
        lab = np.asarray(lab, np.float64)
        kb = self.kb
        C = np.hypot(lab[:, 1], lab[:, 2])
        h = (np.degrees(np.arctan2(lab[:, 2], lab[:, 1])) + 360.0) % 360.0
        crel = np.clip(C / np.maximum(kb._cmax_at(lab), 1e-6), 0.0, self._c_max)
        # L 索引（线性）
        li = np.clip((lab[:, 0] - self.Lg[0]) / (self.Lg[-1] - self.Lg[0]) * (self.nL - 1),
                     0, self.nL - 1.001)
        l0 = np.floor(li).astype(np.int64)
        l1 = np.minimum(l0 + 1, self.nL - 1)
        fl = (li - l0).astype(np.float32)
        # C 索引（查反解表）
        ci = (crel / self._c_max * (len(self._c_tab0) - 1)).astype(np.int64)
        ci = np.clip(ci, 0, len(self._c_tab0) - 1)
        c0 = self._c_tab0[ci].astype(np.int64)
        c1 = np.minimum(c0 + 1, self.nC - 1)
        fc = self._c_tabf[ci]
        # h 索引（查逆映射表）
        hi_ = np.clip((h * 10.0).astype(np.int64), 0, len(self._h_i0) - 1)
        i0 = self._h_i0[hi_].astype(np.int64)
        i1 = self._h_i1[hi_].astype(np.int64)
        fh = self._h_fr[hi_]
        # 8 点三线性
        nH, nC = self.nH, self.nC
        f = self.flat
        b00 = (l0 * nC + c0) * nH
        b01 = (l0 * nC + c1) * nH
        b10 = (l1 * nC + c0) * nH
        b11 = (l1 * nC + c1) * nH
        one_fh = 1.0 - fh
        one_fc = 1.0 - fc
        one_fl = 1.0 - fl
        c00 = f[b00 + i0] * one_fh[:, None] + f[b00 + i1] * fh[:, None]
        c01 = f[b01 + i0] * one_fh[:, None] + f[b01 + i1] * fh[:, None]
        c10 = f[b10 + i0] * one_fh[:, None] + f[b10 + i1] * fh[:, None]
        c11 = f[b11 + i0] * one_fh[:, None] + f[b11 + i1] * fh[:, None]
        r0 = c00 * one_fc[:, None] + c01 * fc[:, None]
        r1 = c10 * one_fc[:, None] + c11 * fc[:, None]
        return r0 * one_fl[:, None] + r1 * fl[:, None]


if __name__ == '__main__':
    import sys
    which = sys.argv[1] if len(sys.argv) > 1 else 'lo'
    build_cyl(which)

