# -*- mode: python ; coding: utf-8 -*-
# 自用 GPU 版 GUI exe（k-boost-cmyk v1.3.3）—— **不发布**
# 与发布版（packaging/pyinstaller.spec）的唯一差别：
#   1. 不写 no_gpu_probe.txt 标记 → 允许运行时从本机 site-packages 借用 torch
#   2. hiddenimports 额外打包「外部 torch import 链会用到的全部标准库」
#      （否则会报 ModuleNotFoundError：timeit → pickletools → unittest.mock）
# 平台：Windows x64；不内置 torch（4.36 GB 太大）。
#
# 用法（在仓库根目录执行）：
#   python -m PyInstaller --noconfirm --clean --distpath dist_gpu --workpath build_gpu packaging/pyinstaller_gpu.spec
import os
import importlib.util as _ilu
import sys as _sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))
S = os.path.join(ROOT, 'scripts') + os.sep

datas = [(S + 'psd_extra_resources.bin', 'scripts'),
    (S + 'sRGB Color Space Profile.icm', 'scripts')]
binaries = [(S + 'liblcms2-2.dll', 'scripts')]

_SKIP_STD = {'antigravity', 'this', 'turtle', 'turtledemo', 'idlelib', 'test',
             'pydoc_data', 'venv', 'ensurepip', 'lib2to3'}
_TORCH_STDLIB = []
for _m in sorted(_sys.stdlib_module_names):
    if _m.startswith('_') or _m in _SKIP_STD:
        continue
    try:
        if _ilu.find_spec(_m) is None:
            continue
    except Exception:
        continue
    _TORCH_STDLIB.append(_m)
_TORCH_SUBMOD_PKGS = ['unittest', 'email', 'http', 'urllib', 'xml', 'asyncio', 'concurrent',
                      'multiprocessing', 'importlib', 'logging', 'json', 'pkgutil',
                      'pdb', 'pickle', 'html', 'encodings', 'socketserver', 'wsgiref']
for _p in _TORCH_SUBMOD_PKGS:
    try:
        _TORCH_STDLIB += collect_submodules(_p)
    except Exception:
        pass

hiddenimports = [
    'lcms16', 'kboost', 'pipeline', 'lut_cmyk', 'lut_cyl', 'lut_backend',
    'psdread', 'psdwrite', 'srgb_lab', 'icc_tools', 'build_lut',
    'core', 'config', 'selftest', 'headless', 'pyspng', 'pngread16',
    'filelock', 'fsspec', 'jinja2',
] + _TORCH_STDLIB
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
    name='k-boost-cmyk-gpu',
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
