# -*- mode: python ; coding: utf-8 -*-
# 开源版 GUI exe（k-boost-cmyk v1.3.2）
# 平台：Windows x64（纯 CPU 版；spec 里 exclude 了 torch）
# 关键：**不打包 ICC、不打包 LUT**（用户自备 ICC，首次运行现场构建 LUT 到 exe 旁的 luts/）
# 唯一随包的数据文件是 lcms2 运行时 DLL（MIT 许可，可自由再分发）。
#
# 用法（在仓库根目录执行）：
#   python -m PyInstaller --noconfirm --clean packaging/pyinstaller.spec
import os
from PyInstaller.utils.hooks import collect_all

# spec 位于 <repo>/packaging/，仓库根是上一层
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(SPEC)))
S = os.path.join(ROOT, 'scripts') + os.sep

datas = []
binaries = [(S + 'liblcms2-2.dll', 'scripts')]
# 个人版 GPU exe：运行时借用本机 torch（不把 4.36 GB 的 torch 打进 exe）。
# PyInstaller 只打包「本程序静态 import 到」的标准库，而外部 torch 的 import 链远不止这些，
# 逐个试会不停报 ModuleNotFoundError（实测：timeit → pickletools → unittest.mock）。
# 所以这里动态收集**平台可用的全部标准库模块**作为 hiddenimports（体积只多几 MB）。
import importlib.util as _ilu
import sys as _sys
from PyInstaller.utils.hooks import collect_all, collect_submodules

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
# hiddenimport 只加「包名」不会带出延迟 import 的子模块（实测缺 unittest.mock），
# 所以对 torch 会用到的标准库包做 collect_submodules，把子模块全部打包。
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
    'core', 'config',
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
