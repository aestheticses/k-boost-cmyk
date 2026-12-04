# -*- coding: utf-8 -*-
"""保色增黑处理器：源图 -> JapanColor2001Coated CMYK。
低饱和区以 K 为主（少量 CMY 修正），暗部 K 提升（上限 93%），TAC<=330%，
16 位运算，8 位 Bayer 抖动输出。"""
import os
import sys
import numpy as np
from lcms16 import (LCMS, TYPE_RGB16, TYPE_LAB16, TYPE_CMYK16, lab16_to_float,
                    float_to_lab16, cmyk16_to_float, float_to_cmyk16)

BAYER8 = np.array([
    [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]], np.float64)

def _find_data(name):
    """定位随程序分发的数据文件（开发环境 / PyInstaller 打包后都能找到）。

    v5.13ab 打包踩坑：PyInstaller onefile 下本模块的 __file__ 是
    `_MEIPASS/kboost.pyc`，dirname 只到 _MEIPASS，而 datas 落在
    `_MEIPASS/scripts/` → 找不到 cmax 表，静默回退旧二分法（色域边界端点
    失真 267 倍），分色结果 ΔE 从 3.7 劣化到 8.1。必须按候选目录逐个找。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    mp = getattr(sys, '_MEIPASS', '')
    bases = [here, os.path.join(here, 'scripts')]
    if mp:
        bases += [mp, os.path.join(mp, 'scripts')]
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        bases += [exe_dir, os.path.join(exe_dir, 'scripts')]
    for d in bases:
        if not d:
            continue
        p = os.path.join(d, name)
        if os.path.isfile(p):
            return p
    return None


# 源侧 sRGB 工作空间 profile：优先用随程序打包的副本（scripts/sRGB Color Space Profile.icm），
# 找不到才回退 Windows 色彩目录。这样 exe 不依赖装机环境。
SRGB_PATH = (_find_data('sRGB Color Space Profile.icm')
             or _find_data('sRGB.icm')
             or r'C:\Windows\System32\spool\drivers\color\sRGB Color Space Profile.icm')


def smoothstep(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)


class KBooster:
    def __init__(self, lcms, src_icc, dst_icc, cmax_path=None):
        self.lc = lcms
        self.h_src = lcms.open(src_icc)
        self.h_dst = lcms.open(dst_icc)
        self.src_cs = lcms.color_space(self.h_src)          # 'RGB' or 'CMYK'
        self.src_fmt = TYPE_RGB16 if self.src_cs == 'RGB' else TYPE_CMYK16
        self.t_src2lab = lcms.xform(self.h_src, self.src_fmt, lcms.h_lab, TYPE_LAB16)
        self.t_lab2dst = lcms.xform(lcms.h_lab, TYPE_LAB16, self.h_dst, TYPE_CMYK16)
        self.t_dst2lab = lcms.xform(self.h_dst, TYPE_CMYK16, lcms.h_lab, TYPE_LAB16)
        self.h_srgb = lcms.open(SRGB_PATH)
        self.t_dst2srgb = lcms.xform(self.h_dst, TYPE_CMYK16, self.h_srgb, TYPE_RGB16)
        kk = np.linspace(0.0, 1.0, 1025)
        lab_k = self._cmyk2lab(np.stack([np.zeros_like(kk), np.zeros_like(kk),
                                         np.zeros_like(kk), kk], 1))
        self.k_grid = kk
        self.L_K = lab_k[:, 0]
        self.a_K = lab_k[:, 1]
        self.b_K = lab_k[:, 2]
        order = np.argsort(self.L_K)                        # L 升序
        self._L_asc = self.L_K[order]
        self._k_of_L = self.k_grid[order]
        self._cmax_path = cmax_path
        self.cmax_source = None
        self._build_cmax_table()

    # ---------- 色域边界表（相对饱和度判据用）----------
    def _build_cmax_table(self):
        """色域边界表 Cmax(L,h)。查找顺序：

        1. 显式传入的 `cmax_path`（build_lut.py 为**自定义目标 ICC** 生成的那份）
        2. `scripts/cmax_japan_51x60.npz`（Japan Color 2001 Coated 出厂表）
        3. **点云法现场生成**（任意 ICC 都正确：551k 个 CMYK 立方体表面点分桶取最大 C*）

        旧二分法（往返 ΔE<1.2）已废弃：亮暗两端失真（L*=10 给 0.049 而真实 13.06，
        267 倍；L*=100 给 2.84 而真实 12.85），Cmax→0 使 r=C*/Cmax 虚高，白色噪点被
        算成「高饱和」。换成点云法后端点与真实色域一致。
        """
        cands = []
        if self._cmax_path:
            # 显式给了路径 → **只认它**（不存在就点云重算）。绝不回退到 Japan 专用表，
            # 否则用美国/欧洲 ICC 构建时会拿 Japan 的色域边界，r 判据整体错位。
            cands.append(self._cmax_path)
        else:
            p = _find_data('cmax_japan_51x60.npz')
            if p:
                cands.append(p)
        for cp in cands:
            if not cp or not os.path.isfile(cp):
                continue
            try:
                z = np.load(cp)
                self._cmax = z['cmax'].astype(np.float64)
                self._cmax_Lg = z['Lg'].astype(np.float64)
                self._cmax_hg = z['hg'].astype(np.float64)
                z.close()
                self.cmax_source = cp
                return
            except Exception:
                pass
        self._build_cmax_pointcloud()

    def _build_cmax_pointcloud(self, n=41):
        """任意目标 ICC 的 Cmax 表：CMYK 立方体表面点云 → 分桶取最大 C* → 邻域填充。

        L 轴 0..100 步 2（51 档）、h 轴 0..354 步 6（60 档），与 `_cmax_at` 的插值网格一致。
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
        lab = self._cmyk2lab(surf)
        L = lab[:, 0]
        C = np.hypot(lab[:, 1], lab[:, 2])
        h = (np.degrees(np.arctan2(lab[:, 2], lab[:, 1])) + 360) % 360
        NL, NH = 51, 60
        li = np.clip(np.rint(L / 2.0).astype(int), 0, NL - 1)
        hj = np.clip(np.rint(h / 6.0).astype(int) % NH, 0, NH - 1)
        tab = np.full(NL * NH, -1.0)
        np.maximum.at(tab, li * NH + hj, C)
        tab = tab.reshape(NL, NH)
        filled = tab.copy()
        for _ in range(1, 12):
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
        self._cmax = np.where(filled < 0, 0.0, filled)
        self._cmax_Lg = np.arange(NL, dtype=np.float64) * 2.0
        self._cmax_hg = np.arange(NH, dtype=np.float64) * 6.0
        self.cmax_source = 'pointcloud(%.0fs)' % 0.0

    def _cmax_at(self, lab):
        L = lab[:, 0]
        a = lab[:, 1]
        b = lab[:, 2]
        h = (np.degrees(np.arctan2(b, a)) + 360) % 360
        li = np.clip((L - self._cmax_Lg[0]) / 2.0, 0, len(self._cmax_Lg) - 1.001)
        hj = np.clip((h - self._cmax_hg[0]) / 6.0, 0, len(self._cmax_hg) - 1.001)
        l0 = np.floor(li).astype(int); l1 = np.minimum(l0 + 1, len(self._cmax_Lg) - 1)
        h0 = np.floor(hj).astype(int); h1 = np.minimum(h0 + 1, len(self._cmax_hg) - 1)
        fl = li - l0; fh = hj - h0
        tab = self._cmax
        return (tab[l0, h0] * (1 - fl) * (1 - fh) + tab[l1, h0] * fl * (1 - fh) +
                tab[l0, h1] * (1 - fl) * fh + tab[l1, h1] * fl * fh)

    # ---------- 基础变换 ----------
    def _cmyk2lab(self, c):
        return lab16_to_float(self.lc.apply(self.t_dst2lab, float_to_cmyk16(c), 3))

    def cmyk2lab(self, c):
        return self._cmyk2lab(c)

    def cmyk2rgb(self, c):
        r = self.lc.apply(self.t_dst2srgb, float_to_cmyk16(c), 3)
        return (r.astype(np.float64) / 65535.0 * 255).round().astype(np.uint8)

    def rgb8_to_lab(self, rgb8, noise=0.0, seed=0):
        # v4.7: float32（0..65535 的整数在 float32 里是精确的，24 位尾数）
        f = rgb8.reshape(-1, 3).astype(np.float32) * 257.0
        if noise > 0:
            rng = np.random.default_rng(seed)
            f = f + rng.uniform(-noise, noise, f.shape) * 65535.0
            f = np.clip(f, 0.0, 65535.0)
        f16 = f.round().astype(np.uint16)
        return lab16_to_float(self.lc.apply(self.t_src2lab, f16, 3))

    def lab_to_cmyk(self, lab):
        return cmyk16_to_float(self.lc.apply(self.t_lab2dst, float_to_lab16(lab), 4))

    def k_pure_of_L(self, L):
        return np.interp(L, self._L_asc, self._k_of_L)

    # ---------- 求解：固定 K，反推 CMY ----------
    def _solve(self, lab_t, k_t, cmy0, iters=10, jac_every=1):
        N = len(lab_t)
        cmy = cmy0.astype(np.float64).copy()
        h = 0.02
        lam = 1e-3
        J = None
        for it in range(iters):
            cmyk = np.concatenate([cmy, k_t[:, None]], 1)
            cur = self._cmyk2lab(cmyk)
            f = cur - lab_t
            if np.max(np.abs(f)) < 0.05:
                break
            if J is None or (it % jac_every == 0):
                J = np.empty((N, 3, 3), np.float64)
                for j in range(3):
                    cp = cmy.copy()
                    step = np.where(cp[:, j] + h <= 1.0, h, -h)
                    cp[:, j] += step
                    J[:, :, j] = (self._cmyk2lab(np.concatenate([cp, k_t[:, None]], 1)) - cur) / step[:, None]
            Jt = J.transpose(0, 2, 1)
            A = Jt @ J + lam * np.eye(3)[None]
            b = -np.einsum('nij,nj->ni', Jt, f)
            try:
                dp = np.linalg.solve(A, b[:, :, None])[:, :, 0]
            except np.linalg.LinAlgError:
                break
            dn = np.linalg.norm(dp, axis=1, keepdims=True)
            dp *= np.minimum(1.0, 0.10 / np.maximum(dn, 1e-9))
            cmy = np.clip(cmy + dp, 0, 1)
        cmyk = np.concatenate([cmy, k_t[:, None]], 1)
        lab_fin = self._cmyk2lab(cmyk)
        de = np.linalg.norm(lab_fin - lab_t, axis=1)
        return cmy, de

    @staticmethod
    def _blur2d(a, H, W, sigma=1.2):
        r = max(1, int(3 * sigma))
        x = np.arange(-r, r + 1)
        g = np.exp(-x * x / (2 * sigma * sigma))
        g /= g.sum()
        img = a.reshape(H, W)
        pad = np.pad(img, ((0, 0), (r, r)), mode='edge')
        out = np.zeros_like(img)
        for i in range(len(g)):
            out += g[i] * pad[:, i:i + W]
        pad = np.pad(out, ((r, r), (0, 0)), mode='edge')
        res = np.zeros_like(img)
        for i in range(len(g)):
            res += g[i] * pad[i:i + H, :]
        return res.reshape(-1)

    # ---------- 主流程 ----------
    def process(self, pix8, tol=1.5, c_low=6.0, c_high=26.0, tac_max=3.30, k_ceiling=0.93,
                deep_L=23.0, margin=0.02, chunk=250000, c_blur=1.2,
                input_noise=0.003, seed=0, lab_src=None, dark_protect_L=0.0,
                solve_iters=8, jac_every=2,
                r_low=0.25, r_high=0.60, light_start=85.0, light_end=90.0):
        H, W, CH = pix8.shape
        if lab_src is not None:
            lab_src = np.asarray(lab_src, np.float64)
        else:
            flat = pix8.reshape(-1, CH).astype(np.float64) * 257.0
            if input_noise > 0:
                rng = np.random.default_rng(seed)
                flat += rng.uniform(-input_noise, input_noise, flat.shape) * 65535.0
                flat = np.clip(flat, 0.0, 65535.0)
            u16 = flat.round().astype(np.uint16)
            lab_src = lab16_to_float(self.lc.apply(self.t_src2lab, u16, 3))
        if lab_src is not None:
            # 外部已给 Lab（经过曲线/色域压缩）：统一重新分色，保证 lab_ref 与 c0 自洽
            c0_all = self.lab_to_cmyk(lab_src)
            lab_ref = self._cmyk2lab(c0_all)
        elif self.src_cs == 'CMYK':
            u16 = pix8.reshape(-1, CH).astype(np.float64) * 257.0
            c0_all = np.clip(u16, 0, 65535).astype(np.uint16).astype(np.float64) / 65535.0
            lab_ref = lab_src
        else:
            c0_all = self.lab_to_cmyk(lab_src)
            lab_ref = self._cmyk2lab(c0_all)
        L_all = lab_ref[:, 0]
        a_all, b_all = lab_ref[:, 1], lab_ref[:, 2]
        C_all = np.sqrt(a_all * a_all + b_all * b_all)
        C_sm = self._blur2d(C_all, H, W, c_blur) if c_blur and c_blur > 0 else C_all
        out_all = np.empty_like(c0_all)
        de_all = np.empty(len(lab_ref))
        info = dict(k_orig=c0_all[:, 3].copy(), k_pure=np.empty(len(lab_ref)),
                    k_t=np.empty(len(lab_ref)), C=C_all, C_sm=C_sm,
                    L=L_all, over=np.zeros(len(lab_ref), bool),
                    pure=np.zeros(len(lab_ref), bool), fallback=np.zeros(len(lab_ref), bool))
        for s in range(0, len(lab_ref), chunk):
            e = min(s + chunk, len(lab_ref))
            lab = lab_ref[s:e]
            c0 = c0_all[s:e]
            L = L_all[s:e]
            C = C_sm[s:e]
            k_orig = c0[:, 3]
            k_pure_raw = self.k_pure_of_L(L)
            k_pure = np.clip(k_pure_raw, 0, k_ceiling)
            k_hi = np.minimum(k_pure_raw * (1.0 - margin), k_ceiling)   # 暗部 K 提升，上限 93%
            # 相对色域饱和度判据：r = C* / Cmax(L,h)
            cmax = self._cmax_at(lab)
            r = C / np.maximum(cmax, 1e-3)
            w = smoothstep((r - r_low) / (r_high - r_low))
            if dark_protect_L > 0:
                w[L < dark_protect_L] = 1.0
            k_lift = k_hi * (1 - w) + k_orig * w
            # 亮部 K 提升衰减：L<=light_start 正常，L>=light_end 完全不提升
            fade = smoothstep((light_end - L) / max(light_end - light_start, 1e-6))
            k_t = k_orig + (k_lift - k_orig) * fade
            cmy0 = c0[:, :3] * w[:, None]
            # 高饱和/深色区 K 目标≈原 K 的像素直接沿用原分色，跳过求解
            skip = (w > 0.99) & (np.abs(k_t - k_orig) < 0.01)
            cmy = np.zeros((len(lab), 3))
            de = np.zeros(len(lab))
            idx = np.where(~skip)[0]
            if len(idx):
                cmy[idx], de[idx] = self._solve(lab[idx], k_t[idx], cmy0[idx], solve_iters, jac_every)
            if skip.any():
                cmy[skip] = c0[skip, :3]
                k_t[skip] = k_orig[skip]      # 保持原分色，de=0 才准确

            for _ in range(3):
                bad = de > tol
                if not bad.any():
                    break
                k_t[bad] = np.maximum(k_t[bad] - 0.03, k_orig[bad])
                cmy[bad], de[bad] = self._solve(lab[bad], k_t[bad], cmy[bad], solve_iters, jac_every)

            bad = de > tol
            if bad.any():
                cmy[bad], k_t[bad] = c0[bad, :3], c0[bad, 3]
                lab_fin = self._cmyk2lab(np.concatenate([cmy[bad], k_t[bad, None]], 1))
                de[bad] = np.linalg.norm(lab_fin - lab[bad], axis=1)
                info['fallback'][s:e] |= bad

            out = np.concatenate([cmy, k_t[:, None]], 1)
            tac = out.sum(1)
            over = tac > tac_max
            if over.any():
                kk = out[over, 3]
                cm = out[over, :3]
                scale = np.clip((tac_max - kk) / np.maximum(cm.sum(1), 1e-9), 0, 1)
                out[over, :3] = cm * scale[:, None]
                lab_fin = self._cmyk2lab(out[over])
                de[over] = np.linalg.norm(lab_fin - lab[over], axis=1)
                info['over'][s:e] |= over
            out_all[s:e] = out
            de_all[s:e] = de
            info['k_pure'][s:e] = k_pure
            info['k_t'][s:e] = k_t
        info.update(H=H, W=W, c0=c0_all, lab_ref=lab_ref)
        return out_all, de_all, info

    @staticmethod
    def quantize_dither(cmyk01, H, W):
        """先加 Bayer 抖动（16 位域，±0.5 个 8bit 码值），再降采样到 8 位。"""
        tile = np.tile(BAYER8, (H // 8 + 1, W // 8 + 1))[:H, :W]
        frac = (tile + 0.5) / 64.0
        v16 = np.clip(cmyk01, 0.0, 1.0) * 65535.0
        out = np.empty((H, W, 4), np.uint8)
        for ch in range(4):
            d16 = v16[:, ch].reshape(H, W) + frac * 257.0
            out[..., ch] = np.clip(np.floor(d16 / 257.0), 0, 255).astype(np.uint8)
        return out
