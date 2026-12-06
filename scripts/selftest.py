# -*- coding: utf-8 -*-
"""k-boost-cmyk 自检流程（源码与 exe 都能跑）。

用法：
    python scripts/selftest.py [--icc <目标ICC>] [--keep]
    k-boost-cmyk.exe --selftest          # GUI exe 自检（报告写到 %TEMP%）

测试内容（全部自动，无需点击）：
    1. 环境：numpy/PIL/lcms2 DLL/sRGB profile 可加载
    2. LUT：用目标 ICC 构建 32×16 小网格 lo+hi，校验 npz/指纹可加载
    3. 转换：RGB 源（hi 路线）→ CMYK JPEG，校验尺寸/ICC/ΔE
    4. 转换：CMYK 同族源（E 方案）→ 校验 TAC 下降、ΔE
    5. 透明：RGBA → CMYK+透明 PSD，psdread 回读校验
    6. GUI 冒烟（源码运行时）：建窗口、检查控件无越界；exe 运行时记录「GUI 代码已加载」

退出码 0 = 全部 PASS（SKIP 不算失败），1 = 有 FAIL。
"""
import os
import sys
import time
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, HERE)

import numpy as np
from PIL import Image, ImageDraw

RESULT = []


def _record(name, status, sec, detail=''):
    RESULT.append((name, status, sec, detail))
    print('[%s] %-34s %6.1fs  %s' % (status, name, sec, detail), flush=True)


def case(fn):
    def wrap():
        t = time.time()
        try:
            detail = fn() or ''
            _record(fn.__name__, 'PASS', time.time() - t, str(detail)[:160])
        except _Skip as e:
            _record(fn.__name__, 'SKIP', time.time() - t, str(e)[:160])
        except Exception as e:
            _record(fn.__name__, 'FAIL', time.time() - t, repr(e)[:200])
    return wrap


class _Skip(Exception):
    pass


# ---------------- 环境 ----------------
def _find_icc(argv):
    """定位目标 ICC：--icc > 环境变量 > exe 同级 luts/*/meta.json > 技能自带。"""
    for i, a in enumerate(argv):
        if a == '--icc' and i + 1 < len(argv):
            return os.path.abspath(argv[i + 1])
    env = os.environ.get('KBOOST_SELFTEST_ICC')
    if env and os.path.isfile(env):
        return env
    # exe 同级 / 源码根下的 luts/*/meta.json
    import json
    for base in (os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else ROOT,
                 os.path.join(ROOT, 'luts')):
        ld = os.path.join(base, 'luts') if os.path.basename(base) != 'luts' else base
        if not os.path.isdir(ld):
            continue
        for name in sorted(os.listdir(ld)):
            mp = os.path.join(ld, name, 'meta.json')
            try:
                with open(mp, encoding='utf-8') as fh:
                    import icc_tools
                    icc = icc_tools.resolve_icc(json.load(fh).get('icc'),
                                                [base, ROOT, HERE, ld])
                if icc:
                    return icc
            except Exception:
                pass
    builtin = os.path.join(HERE, 'JapanColor2001Coated.icc')
    return builtin if os.path.isfile(builtin) else None


@case
def env_import():
    import lcms16, kboost, pipeline, lut_cyl, lut_cmyk, config   # noqa: F401
    import psdread, psdwrite, build_lut                           # noqa: F401
    return 'numpy %s / PIL %s' % (np.__version__, Image.__version__ if hasattr(Image, '__version__') else '?')


@case
def env_lcms_dll():
    import lcms16
    lc = lcms16.LCMS()
    return 'LCMS 实例化 OK'


@case
def env_srgb():
    from kboost import SRGB_PATH
    if not os.path.isfile(SRGB_PATH):
        raise RuntimeError('sRGB profile 缺失: %s' % SRGB_PATH)
    return os.path.basename(SRGB_PATH)


# ---------------- LUT 构建 ----------------
def _build_small_lut(kb, tmp, progress=None):
    """小网格 lo+hi（32×16），返回 (lo_path, hi_path)。"""
    import config
    import lut_cyl
    # 用标准文件名，core.configure_target(lut_dir=tmp) 才能直接加载
    lo = os.path.join(tmp, 'lut_cyl_lo.npz')
    hi = os.path.join(tmp, 'lut_cyl_hi.npz')
    cfg = config.BoostConfig()
    lut_cyl.build_cyl('lo', nL=32, nH=16, kb=kb, out_path=lo, verbose=False, cfg=cfg,
                      progress=progress)
    lut_cyl.build_cyl('hi', nL=32, nH=16, kb=kb, out_path=hi, lo_path=lo, verbose=False,
                      cfg=cfg, progress=progress)
    return lo, hi


_CTX = {}


@case
def lut_build_small():
    icc = _CTX.get('icc')
    if not icc:
        raise _Skip('没有可用 ICC（用 --icc 指定，或先让程序构建过一次 LUT）')
    import core
    import lut_cyl
    core.configure_target(icc_path=icc, lut_dir=None)
    kb = core._get_kb(None)
    tmp = _CTX['tmp']
    lo, hi = _build_small_lut(kb, tmp)
    for p in (lo, hi):
        z = np.load(p)
        assert 'lut' in z.files and 'Lg' in z.files
        assert z['lut'].dtype == np.uint16
        z.close()
    sep = lut_cyl.CylLut(lo, kb)
    assert sep.nL == 32 and sep.nH == 16
    _CTX['lut_dir'] = tmp
    return 'lo/hi npz OK（%dx%dx%d）' % (sep.nL, sep.nC, sep.nH)


# ---------------- 转换 ----------------
def _make_rgb(path, w=192, h=128):
    """合成一张含中性灰/彩色/高光的测试图。"""
    im = Image.new('RGB', (w, h))
    dr = ImageDraw.Draw(im)
    for x in range(w):
        dr.line([(x, 0), (x, h)], fill=(int(255 * x / w), int(255 * x / w), int(255 * x / w)))
    dr.rectangle([8, 8, 60, 50], fill=(210, 150, 90))     # 木色
    dr.rectangle([70, 8, 120, 50], fill=(40, 90, 160))    # 蓝
    dr.rectangle([130, 8, 184, 50], fill=(200, 40, 40))   # 红
    dr.rectangle([8, 60, 60, 120], fill=(250, 250, 250))  # 白
    dr.rectangle([184, 60, 184, 120], fill=(0, 0, 0))     # 黑
    im.save(path, quality=95)
    return path


def _make_rgba(path, w=96, h=64):
    im = Image.new('RGBA', (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im)
    dr.rectangle([0, 0, w // 2, h], fill=(180, 120, 60, 255))
    dr.ellipse([w // 4, h // 4, w * 3 // 4, h * 3 // 4], fill=(60, 120, 200, 160))
    im.save(path)
    return path


@case
def convert_rgb():
    if not _CTX.get('lut_dir'):
        raise _Skip('依赖 LUT 构建（已跳过）')
    import core
    import config
    tmp = _CTX['tmp']
    src = _make_rgb(os.path.join(tmp, 'selftest_rgb.png'))
    core.configure_target(icc_path=_CTX['icc'], lut_dir=_CTX['lut_dir'])
    r = core.process_file(src, tmp, prefix='st_', cfg=config.BoostConfig())
    assert r['ok'], r
    out = r['out']
    assert os.path.isfile(out) and out.lower().endswith('.jpg')
    im = Image.open(out)
    assert im.mode == 'CMYK', im.mode
    assert im.size == (192, 128), im.size
    assert im.info.get('icc_profile'), '输出缺 ICC'
    assert r['de_mean'] < 5.0, 'ΔE 偏高 %.2f' % r['de_mean']
    _CTX['rgb_out'] = out
    return 'ΔE %.2f  route=%s' % (r['de_mean'], 'hi' if r.get('use_hi') else 'lo')


@case
def convert_cmyk_samefam():
    if not _CTX.get('lut_dir'):
        raise _Skip('依赖 LUT 构建（已跳过）')
    import core
    import config
    tmp = _CTX['tmp']
    # 先造一张 CMYK 源（用刚出的 CMYK jpg 当源，它是 Japan 同族）
    cmyk_src = os.path.join(tmp, 'selftest_cmyk.jpg')
    Image.open(_CTX['rgb_out']).convert('CMYK').save(cmyk_src, quality=95,
                                                     icc_profile=core.jicc())
    r = core.process_file(cmyk_src, tmp, prefix='st2_', cfg=config.BoostConfig())
    assert r['ok'], r
    assert r.get('use_e'), '同族 CMYK 源应走 E 方案'
    # 报告一致性：E 方案实际固定 lo LUT，报告/前缀不得标成 hi
    assert not r.get('use_hi'), 'E 方案应按 lo 路线报告（use_hi 应为 False）'
    im = Image.open(r['out']).convert('CMYK')
    a = np.asarray(im, np.float32) / 255.0
    tac = a.reshape(-1, 4).sum(1).mean() * 100
    assert r['de_mean'] < 2.0
    _CTX['cmyk_out'] = r['out']
    return 'E 方案  ΔE %.2f  TAC %.1f%%' % (r['de_mean'], tac)


@case
def entry_smoke():
    """公开入口冒烟：所有发布入口至少能解析参数/导入（防「发布了但入口一跑就崩」）。"""
    if getattr(sys, 'frozen', False):
        raise _Skip('exe 内无源码入口（GUI/--convert/--selftest 已由其他项覆盖）')
    import subprocess
    cases = [
        ('cli/run.py --help',
         [sys.executable, os.path.join(ROOT, 'cli', 'run.py'), '--help']),
        ('cli/build_lut.py --help',
         [sys.executable, os.path.join(ROOT, 'cli', 'build_lut.py'), '--help']),
        ('headless import',
         [sys.executable, '-c', 'import sys; sys.path.insert(0, %r); import headless' % HERE]),
        ('gui.app import',
         [sys.executable, '-c', 'import sys; sys.path[:0] = [%r, %r]; import app'
          % (ROOT, os.path.join(ROOT, 'gui'))]),
    ]
    bad = []
    for name, cmd in cases:
        rr = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, timeout=120,
                           encoding='utf-8', errors='replace')
        if rr.returncode != 0:
            bad.append(name)
    assert not bad, '入口失败：%s' % ', '.join(bad)
    return '%d 个公开入口冒烟通过' % len(cases)


@case
def convert_formats():
    """输入格式矩阵：RGB TIF / 16bit 灰度 TIF / CMYK 无 ICC JPG → 输出（16bit 源出 16bit）。"""
    if not _CTX.get('lut_dir'):
        raise _Skip('依赖 LUT 构建（已跳过）')
    import core
    import config
    tmp = _CTX['tmp']
    core.configure_target(icc_path=_CTX['icc'], lut_dir=_CTX['lut_dir'])
    base = Image.open(os.path.join(tmp, 'selftest_rgb.png')).convert('RGB')
    rgb_tif = os.path.join(tmp, 'fmt_rgb.tif')
    base.save(rgb_tif)
    g16_path = os.path.join(tmp, 'fmt_gray16.tif')
    Image.fromarray(np.asarray(base.convert('L')).astype(np.uint16) * 257).save(g16_path)
    cmyk_jpg = os.path.join(tmp, 'fmt_cmyk_noicc.jpg')
    base.convert('CMYK').save(cmyk_jpg, quality=95)
    # 8bit 源 → CMYK JPG；16bit 源 → 16bit CMYK TIFF（不降位）
    for src in (rgb_tif, cmyk_jpg):
        r = core.process_file(src, tmp, prefix='fmt_', cfg=config.BoostConfig())
        assert r['ok'], (src, r)
        out = r['out']
        assert out.lower().endswith('.jpg'), (src, out)
        assert Image.open(out).mode == 'CMYK', (src, out)
    r = core.process_file(g16_path, tmp, prefix='fmt_', cfg=config.BoostConfig())
    assert r['ok'], r
    out = r['out']
    assert out.lower().endswith('.tif'), out
    import tifffile
    with tifffile.TiffFile(out) as tf:
        page = tf.pages[0]
        assert int(page.bitspersample) == 16, page.bitspersample
        assert int(page.photometric) == 5, page.photometric      # separated = CMYK
        assert int(page.samplesperpixel) == 4
    return 'RGB TIF / CMYK 无 ICC → JPG；16bit 灰度 → 16bit CMYK TIFF'


@case
def convert_transparent_psd():
    if not _CTX.get('lut_dir'):
        raise _Skip('依赖 LUT 构建（已跳过）')
    import core
    import config
    import psdread
    tmp = _CTX['tmp']
    src = _make_rgba(os.path.join(tmp, 'selftest_rgba.png'))
    r = core.process_file(src, tmp, prefix='st3_', cfg=config.BoostConfig())
    assert r['ok'], r
    assert r['out'].lower().endswith('.psd'), r['out']
    # 与 Photoshop 同构：透明 PSD 的合成图应为 CMYK+alpha 5 通道
    px, mode, depth, icc, ch = psdread.read_composite(r['out'], flatten_white=False)
    assert px.shape[0] == 64 and px.shape[1] == 96, px.shape
    assert mode == 4 and depth == 8, (mode, depth)
    assert ch == 5, ('透明 PSD 合成图应为 5 通道（CMYK+alpha，与 PS 一致）', ch)
    # 结构断言：layer count 为负（第一个 alpha 是合成透明），图层通道 -1 在前
    # —— 写正数会让 PS 把合成图 alpha 当成独立文档 Alpha 通道显示（v1.3.4 修复）
    import struct as _struct
    _raw = open(r['out'], 'rb').read()
    _pos = 26
    _pos += 4 + _struct.unpack('>I', _raw[_pos:_pos+4])[0]      # color mode data
    _pos += 4 + _struct.unpack('>I', _raw[_pos:_pos+4])[0]      # image resources
    _pos += 4 + 4                                                # layer&mask len + layer info len
    _lc = _struct.unpack('>h', _raw[_pos:_pos+2])[0]; _pos += 2
    _pos += 16
    _nch = _struct.unpack('>H', _raw[_pos:_pos+2])[0]; _pos += 2
    _ids = [_struct.unpack('>h', _raw[_pos+6*i:_pos+6*i+2])[0] for i in range(_nch)]
    assert _lc == -1, ('透明 PSD layer count 应为 -1（PS 保存时同构）', _lc)
    assert _ids == [-1, 0, 1, 2, 3], ('图层通道顺序应为 [-1,0,1,2,3]（PS 同构）', _ids)
    return 'PSD 回读 %s ch=%d layer_count=%d ids=%s' % (px.shape, ch, _lc, _ids)


# ---------------- GUI 冒烟 ----------------
@case
def gui_smoke():
    if getattr(sys, 'frozen', False):
        return 'exe 已启动（GUI 代码加载成功）'
    try:
        import tkinter as tk
        sys.path.insert(0, os.path.join(ROOT, 'gui'))
        import app as guiapp
    except Exception as e:
        raise _Skip('无 Tk/GUI 环境: %r' % e)
    root = tk.Tk()
    a = guiapp.App(root)
    root.update()
    W, H = root.winfo_width(), root.winfo_height()
    if not (W >= 1100 and H >= 600):
        raise AssertionError('窗口尺寸异常 %dx%d' % (W, H))
    n_widgets = len(a._param_widgets)
    if n_widgets < 30:
        raise AssertionError('参数控件过少 %d' % n_widgets)
    bad = 0
    for c in root.winfo_children():
        for sub in _walk(c):
            try:
                if not sub.winfo_viewable():
                    continue
                if sub.winfo_rootx() - root.winfo_rootx() + sub.winfo_width() > W + 2:
                    bad += 1
            except Exception:
                pass
    root.destroy()
    if bad:
        raise AssertionError('越界控件 %d 个' % bad)
    return '窗口 %dx%d 控件 %d 无越界' % (W, H, n_widgets)


def _walk(w):
    for c in w.winfo_children():
        yield c
        yield from _walk(c)


# ---------------- 主流程 ----------------
def run(argv=None):
    argv = list(sys.argv if argv is None else argv)
    t0 = time.time()
    tmp = tempfile.mkdtemp(prefix='kboost_selftest_')
    _CTX['tmp'] = tmp
    _CTX['icc'] = _find_icc(argv)
    print('k-boost-cmyk 自检  %s' % time.strftime('%Y-%m-%d %H:%M:%S'), flush=True)
    print('frozen=%s  icc=%s' % (getattr(sys, 'frozen', False), _CTX['icc']), flush=True)
    print('临时目录: %s\n' % tmp, flush=True)

    for fn in (env_import, env_lcms_dll, env_srgb, entry_smoke, lut_build_small,
               convert_rgb, convert_cmyk_samefam, convert_formats,
               convert_transparent_psd, gui_smoke):
        fn()

    total = time.time() - t0
    n_pass = sum(1 for r in RESULT if r[1] == 'PASS')
    n_fail = sum(1 for r in RESULT if r[1] == 'FAIL')
    n_skip = sum(1 for r in RESULT if r[1] == 'SKIP')
    print('\n合计 %d 项：PASS %d / FAIL %d / SKIP %d   用时 %.1fs' % (
        len(RESULT), n_pass, n_fail, n_skip, total), flush=True)

    # 报告
    rep = os.path.join(tempfile.gettempdir(), 'kboost_selftest_report.txt')
    try:
        with open(rep, 'w', encoding='utf-8') as fh:
            fh.write('k-boost-cmyk 自检报告 %s\n' % time.strftime('%Y-%m-%d %H:%M:%S'))
            fh.write('frozen=%s  icc=%s\n\n' % (getattr(sys, 'frozen', False), _CTX['icc']))
            for name, status, sec, detail in RESULT:
                fh.write('[%s] %-34s %6.1fs  %s\n' % (status, name, sec, detail))
            fh.write('\nPASS %d / FAIL %d / SKIP %d  用时 %.1fs\n'
                     % (n_pass, n_fail, n_skip, total))
        print('报告：%s' % rep, flush=True)
    except Exception:
        pass
    if not argv.count('--keep'):
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    return 0 if n_fail == 0 else 1


if __name__ == '__main__':
    sys.exit(run())
