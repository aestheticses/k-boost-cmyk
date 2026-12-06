# -*- coding: utf-8 -*-
"""从**你自己的 ICC** 构建柱坐标 LUT（低饱和 lo + 高饱和 hi）。

本工具不附带任何 ICC：目标印刷条件 profile 由你提供（例如 JapanColor2001Coated.icc
或 USWebCoatedSWOP.icc），LUT 就是「在该印刷条件下的分色结果表」。

用法：
    python build_lut.py --icc "C:\\Profiles\\JapanColor2001Coated.icc" --out luts/japan2001
    python build_lut.py --icc "C:\\Profiles\\USWebCoatedSWOP.icc"      --out luts/swop

产物（输出目录下）：
    cmax.npz          色域边界表 Cmax(L,h)（该 ICC 专属，点云法生成或从出厂表复用）
    lut_cyl_lo.npz    低饱和路径 LUT（强增黑）
    lut_cyl_hi.npz    高饱和路径 LUT（彩度优先）
    meta.json         构建参数与指纹（换 ICC 不会误用旧 LUT）

耗时（CPU，16 线程级机器）：cmax ≈ 3 s、lo ≈ 6~10 分钟、hi ≈ 3~5 分钟。
"""
import os
import sys
import json
import time
import argparse
import hashlib
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))

import numpy as np


def _stage(msg):
    """构建阶段日志 → %TEMP%/kboost_build_stage.log（GUI 构建卡住时用它定位）。

    直接写文件 + fsync，不经过 print/日志框，保证 worker 线程卡在何处在事后可查。
    """
    try:
        p = os.path.join(tempfile.gettempdir(), 'kboost_build_stage.log')
        with open(p, 'a', encoding='utf-8') as fh:
            fh.write('%s pid=%d %s\n' % (time.strftime('%H:%M:%S'), os.getpid(), msg))
            fh.flush()
            os.fsync(fh.fileno())
    except Exception:
        pass


def _md5(path):
    h = hashlib.md5()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _params_snapshot(cfg=None):
    """参与 LUT 内容的关键参数（写进 meta.json，便于复现与比对）。

    v1.3.2：构建期参数已接线。cfg 给出时记录 cfg 里实际生效的值（含 lut_hash），
    不给时记录模块常量（旧行为）。
    """
    import lut_cyl as C
    import lut_cmyk as L
    if cfg is None:
        smooth_lo = {k: list(v) for k, v in C.SMOOTH_LO.items()}
        smooth_hi = {k: list(v) for k, v in C.SMOOTH_HI.items()}
        de_tol = L.DE_TOL
        wood = {'enable': L.WOOD_F_ENABLE, 'strength': L.WOOD_F_STRENGTH}
        light_gray = {'enable': True, 'strength': L.K_DIP_A}
        lut_smooth = True
        lut_hash = None
    else:
        smooth_lo = {'K': list(cfg.smooth_lo_k), 'CMY': list(cfg.smooth_lo_cmy)}
        smooth_hi = {'K1': list(cfg.smooth_hi_k), 'CMY1': list(cfg.smooth_hi_cmy)}
        de_tol = float(cfg.de_tol)
        wood = {'enable': bool(cfg.wood_guard),
                'strength': float(cfg.wood_guard_strength)}
        light_gray = {'enable': bool(cfg.light_gray_guard),
                      'strength': float(cfg.light_gray_strength)}
        lut_smooth = bool(cfg.lut_smooth)
        try:
            lut_hash = cfg.lut_hash()
        except Exception:
            lut_hash = None
    return {
        'grid': {'nL': C.N_L, 'nC_in': C.N_C_IN, 'nC_out': C.N_C_OUT, 'nH': C.N_H,
                 'C_Q': C.C_Q, 'C_MAX_OUT': C.C_MAX_OUT},
        'smooth_lo': smooth_lo,
        'smooth_hi': smooth_hi,
        'lut_smooth': lut_smooth,
        'k_max': L.K_MAX, 'de_tol': de_tol,
        'wood': wood, 'light_gray': light_gray,
        'lo_scan': {'coarse_step': C.LO_SCAN_COARSE, 'fine_step': C.LO_SCAN_FINE,
                    'fine_per_side': C.LO_FINE_PER_SIDE},
        'hi_climb': {'max_iters': C.HI_CLIMB_ITERS, 'init_step': C.HI_CLIMB_STEP,
                     'early_stop': '只冻结被 K 硬界夹住的点（结果与旧 12 轮逐位相同）'},
        'config_lut_hash': lut_hash,
        'tac_map': '平滑后按 P95 把 (tac_base, P95) 线性映射到 (tac_base, tac_top)',
    }


def build(icc_path, out_dir, which='both', verbose=True, tac=None, kmax=None, cfg=None,
          progress=None):
    _stage('build start icc=%s out=%s' % (icc_path, out_dir))
    import icc_tools
    ok, msgs = icc_tools.validate(icc_path)
    for m in msgs:
        print(m, flush=True)
    if not ok:
        raise SystemExit('ICC 校验失败')

    _stage('icc validated')
    def _cb(frac, stage):
        if progress is not None:
            try:
                progress(max(0.0, min(1.0, float(frac))), stage)
            except Exception:
                pass
    _cb(0.02, 'ICC 校验')
    info = icc_tools.describe(icc_path)
    out = os.path.abspath(out_dir)
    os.makedirs(out, exist_ok=True)
    _stage('out dir ready: %s' % out)
    cmax_path = os.path.join(out, 'cmax.npz')
    lo_path = os.path.join(out, 'lut_cyl_lo.npz')
    hi_path = os.path.join(out, 'lut_cyl_hi.npz')

    # ---- TAC 上限 / K 上限：按 ICC 推荐，可被 --tac/--kmax 覆盖 ----
    rec_tac, rec_kmax, rec_reason = icc_tools.recommend_ink_limits(info['desc'])
    tac = float(rec_tac if tac is None else tac)
    kmax = float(rec_kmax if kmax is None else kmax)
    tac_base = min(320.0, tac - 10.0)
    manual = []
    if tac is not None and abs(tac - rec_tac) > 1e-6:
        manual.append('TAC')
    if kmax is not None and abs(kmax - rec_kmax) > 1e-6:
        manual.append('K')
    print('=' * 68, flush=True)
    print('目标 ICC : %s' % (info['desc'] or os.path.basename(icc_path)), flush=True)
    print('        md5 %s   %.1f KB' % (info['md5'], info['size'] / 1024.0), flush=True)
    print('输出目录 : %s' % out, flush=True)
    print('TAC/K    : %.0f%% / %.0f%%  （映射 %.0f→%.0f%%）' % (tac, kmax, tac_base, tac), flush=True)
    print('           依据 %s%s' % (rec_reason, ('  [手动覆盖 %s]' % '/'.join(manual)) if manual else ''), flush=True)
    print('=' * 68, flush=True)

    from lcms16 import LCMS
    from kboost import KBooster, SRGB_PATH
    lc = LCMS()
    _stage('lcms ready')

    t_all = time.time()
    t = time.time()
    _stage('KBooster init start')
    kb = KBooster(lc, SRGB_PATH, icc_path, cmax_path=cmax_path)
    _stage('KBooster ready')
    src = kb.cmax_source or '?'
    print('[1/3] Cmax 表: %s   (%.1fs)' % (src, time.time() - t), flush=True)
    _cb(0.05, 'Cmax 表')
    if not os.path.isfile(cmax_path):
        np.savez_compressed(cmax_path,
                            cmax=kb._cmax.astype(np.float32),
                            Lg=kb._cmax_Lg.astype(np.float32),
                            hg=kb._cmax_hg.astype(np.float32))
        print('       已缓存 → %s' % cmax_path, flush=True)

    import lut_cyl
    times = {}
    if which in ('lo', 'both'):
        t = time.time()
        print('[2/3] 构建 lo LUT（强增黑）…', flush=True)
        _stage('lo build start')
        lut_cyl.build_cyl('lo', kb=kb, out_path=lo_path, verbose=verbose,
                          tac_base=tac_base / 100.0, tac_top=tac / 100.0,
                          k_max=kmax / 100.0, cfg=cfg,
                          progress=lambda f, s: _cb(0.05 + 0.55 * f, 'lo LUT · ' + s))
        _stage('lo build done')
        times['lo_s'] = round(time.time() - t, 1)
        print('      完成 %.1f 分钟 → %s' % (times['lo_s'] / 60.0, lo_path), flush=True)
    else:
        if not os.path.isfile(lo_path):
            raise SystemExit('只构建 hi 时，输出目录里必须已有 lut_cyl_lo.npz')

    if which in ('hi', 'both'):
        t = time.time()
        print('[3/3] 构建 hi LUT（彩度优先，读 lo 的 K）…', flush=True)
        _stage('hi build start')
        lut_cyl.build_cyl('hi', kb=kb, out_path=hi_path, lo_path=lo_path, verbose=verbose,
                          tac_base=tac_base / 100.0, tac_top=tac / 100.0,
                          k_max=kmax / 100.0, cfg=cfg,
                          progress=lambda f, s: _cb(0.60 + 0.40 * f, 'hi LUT · ' + s))
        _stage('hi build done')
        times['hi_s'] = round(time.time() - t, 1)
        print('      完成 %.1f 分钟 → %s' % (times['hi_s'] / 60.0, hi_path), flush=True)

    total = round(time.time() - t_all, 1)
    # v1.3.7：ICC / cmax 路径只写**可移植形式**（相对仓库根或仅文件名）。
    #   旧版写绝对路径 → 发布包里带构建机用户名、换机器后 meta 里的路径全失效。
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    meta = {
        'tool': 'k-boost-cmyk build_lut.py',
        'icc': {
            'name': os.path.basename(info['path']),
            'path': icc_tools.portable_path(info['path'], [repo_root, out, os.getcwd()]),
            'desc': info['desc'], 'md5': info['md5'],
            'size': info['size'], 'color_space': info['color_space'],
        },
        'cmax_source': icc_tools.portable_path(src, [repo_root, out]) if src and src != '?' else src,
        'ink_limits': {
            'tac_pct': tac, 'k_max_pct': kmax, 'tac_base_pct': tac_base,
            'recommended': {'tac_pct': rec_tac, 'k_max_pct': rec_kmax, 'reason': rec_reason},
            'manual_override': manual,
        },
        'params': _params_snapshot(cfg),
        'files': {},
        'timing_s': times,
        'total_s': total,
        'built_at': time.strftime('%Y-%m-%d %H:%M:%S'),
    }
    for key, p in (('cmax', cmax_path), ('lo', lo_path), ('hi', hi_path)):
        if os.path.isfile(p):
            meta['files'][key] = {'name': os.path.basename(p),
                                  'size': os.path.getsize(p), 'md5': _md5(p)}
    with open(os.path.join(out, 'meta.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=2)
    print('=' * 68, flush=True)
    print('全部完成，总耗时 %.1f 分钟。meta.json 已写。' % (total / 60.0), flush=True)
    _stage('build all done %.1fs' % total)
    _cb(1.0, '完成')
    return meta


def main():
    ap = argparse.ArgumentParser(
        description='从你自己的 ICC 构建柱坐标 LUT（lo + hi）',
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--icc', required=True, help='目标 CMYK 打印机 profile（.icc / .icm）')
    ap.add_argument('--out', required=True, help='输出目录（不存在会自动创建）')
    ap.add_argument('--which', default='both', choices=['lo', 'hi', 'both'],
                    help='只构建其中一条（默认 both）')
    ap.add_argument('--tac', type=float, default=None,
                    help='TAC 上限（百分数，如 300）。不给则按 ICC 自动推荐')
    ap.add_argument('--kmax', type=float, default=None,
                    help='K 硬上限（百分数，如 90）。不给则按 ICC 自动推荐')
    ap.add_argument('--config', default=None,
                    help='参数 JSON（config.to_dict() 或 run_config.json）：构建期参数从中读取')
    ap.add_argument('--quiet', action='store_true', help='少打印')
    a = ap.parse_args()
    cfg = None
    if a.config:
        import config as _cfgmod
        cfg = _cfgmod.BoostConfig.from_json(a.config)
        print('参数文件：%s（lut_hash %s）' % (a.config, cfg.lut_hash()), flush=True)
    build(a.icc, a.out, a.which, verbose=not a.quiet, tac=a.tac, kmax=a.kmax, cfg=cfg)
    return 0


if __name__ == '__main__':
    sys.exit(main())
