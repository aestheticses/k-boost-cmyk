# -*- mode: python ; coding: utf-8 -*-
# 开源版 GUI exe（k-boost-cmyk v1.3.3）—— **发布版：严格纯 CPU**
# 平台：Windows x64
# 关键：**不打包 ICC、不打包 LUT**（用户自备 ICC，首次运行现场构建 LUT 到 exe 旁的 luts/）
# 唯一随包的数据文件是 lcms2 运行时 DLL（MIT 许可，可自由再分发）。
#
# 严格纯 CPU 的实现：datas 里塞入 packaging/no_gpu_probe.txt 标记文件；
# core._inject_external_torch() 见到它就直接返回 None —— 即使本机装了匹配版本的 torch
# 也不会加载。自用 GPU 版用 packaging/pyinstaller_gpu.spec（不带该标记）构建。
#
# 用法（在仓库根目录执行）：
#   python -m PyInstaller --noconfirm --clean packaging/pyinstaller.spec
import os
from PyInstaller.utils.hooks import collect_all

# spec 位于 <repo>/packaging/，仓库根是上一层
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))
S = os.path.join(ROOT, 'scripts') + os.sep

datas = [
    (os.path.join(ROOT, 'packaging', 'no_gpu_probe.txt'), '.'),
    (S + 'psd_extra_resources.bin', 'scripts'),
    (S + 'sRGB Color Space Profile.icm', 'scripts'),
]
binaries = [(S + 'liblcms2-2.dll', 'scripts')]
hiddenimports = [
    'lcms16', 'kboost', 'pipeline', 'lut_cmyk', 'lut_cyl', 'lut_backend',
    'psdread', 'psdwrite', 'srgb_lab', 'icc_tools', 'build_lut',
    'core', 'config', 'selftest', 'headless', 'pyspng', 'pngread16',
]
tmp_ret = collect_all('tkinterdnd2')
datas += tmp_ret[0]
binaries += tmp_ret[1]
hiddenimports += tmp_ret[2]


a = Analysis(
    [ROOT + '/gui/app.py'],
    pathex=[ROOT, S],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['torch', 'cupy', 'cv2', 'scipy', 'matplotlib', 'pandas',
              'PyQt5', 'PySide2', 'PySide6', 'IPython', 'jupyter', 'pytest',
              'sympy', 'networkx', 'numba', 'imagecodecs'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='k-boost-cmyk',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
