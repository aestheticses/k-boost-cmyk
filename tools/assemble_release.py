# -*- coding: utf-8 -*-
"""组装 GitHub 发布包：release/k-boost-cmyk/（源码树）+ release/k-boost-cmyk-v1.3.0.exe + zip。

白名单方式：只拷发布需要的文件，内部资料（SKILL.md / REFERENCE / 备份 / 实验 LUT）一律不带。
"""
import os
import shutil
import zipfile

SRC = r'C:\Users\Mirax\.dsh\skills\k-boost-cmyk'
REL_ROOT = r'C:\Users\Mirax\.dsh\skills\k-boost-cmyk\release'
PKG = os.path.join(REL_ROOT, 'k-boost-cmyk')
VERSION = '1.3.0'

TOP_FILES = [
    'README.md', 'LICENSE', 'THIRD-PARTY-NOTICES.md',
    '.gitignore', 'requirements.txt', 'config.py', 'core.py',
]
SCRIPTS = [
    'lcms16.py', 'kboost.py', 'pipeline.py', 'lut_cmyk.py', 'lut_cyl.py',
    'lut_backend.py', 'psdread.py', 'psdwrite.py', 'srgb_lab.py',
    'icc_tools.py', 'build_lut.py',
]
DIRS = ['cli', 'docs', 'tools', 'packaging', 'gui']

# ⚠️ release/k-boost-cmyk 同时也是 git 仓库（已推 GitHub）：有 .git 时**不能清空**，
# 只按白名单覆盖文件，否则会把 .git 和提交历史一起删掉。
KEEP_GIT = os.path.isdir(os.path.join(PKG, '.git'))
if os.path.isdir(PKG) and not KEEP_GIT:
    shutil.rmtree(PKG)
os.makedirs(PKG, exist_ok=True)
os.makedirs(os.path.join(PKG, 'scripts'), exist_ok=True)
if KEEP_GIT:
    print('检测到 .git：保留仓库，按白名单覆盖文件（不清理多余文件）')


def copy(src, dst):
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)


n = 0
for f in TOP_FILES:
    p = os.path.join(SRC, f)
    if os.path.isfile(p):
        copy(p, os.path.join(PKG, f))
        n += 1
    else:
        print('MISSING top file:', f)

for f in SCRIPTS:
    p = os.path.join(SRC, 'scripts', f)
    if os.path.isfile(p):
        copy(p, os.path.join(PKG, 'scripts', f))
        n += 1
    else:
        print('MISSING script:', f)

# lcms2 DLL 随包（MIT）
dll = os.path.join(SRC, 'scripts', 'liblcms2-2.dll')
if os.path.isfile(dll):
    copy(dll, os.path.join(PKG, 'scripts', 'liblcms2-2.dll'))
    n += 1

for d in DIRS:
    sp = os.path.join(SRC, d)
    dp = os.path.join(PKG, d)
    if not os.path.isdir(sp):
        print('MISSING dir:', d)
        continue
    for root, dirs, files in os.walk(sp):
        dirs[:] = [x for x in dirs if x != '__pycache__']
        for f in files:
            if f.endswith(('.pyc', '.pyo')):
                continue
            rel = os.path.relpath(os.path.join(root, f), sp)
            copy(os.path.join(root, f), os.path.join(dp, rel))
            n += 1

# exe（Release 附件，放在 release/ 根，不进源码树）
exe_src = os.path.join(SRC, 'dist_oss', 'k-boost-cmyk.exe')
if os.path.isfile(exe_src):
    copy(exe_src, os.path.join(REL_ROOT, 'k-boost-cmyk-v%s.exe' % VERSION))
    n += 1
else:
    print('MISSING exe:', exe_src)

# 源码树 zip
zip_path = os.path.join(REL_ROOT, 'k-boost-cmyk-src-v%s.zip' % VERSION)
if os.path.isfile(zip_path):
    os.remove(zip_path)
with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
    for root, dirs, files in os.walk(PKG):
        for f in files:
            full = os.path.join(root, f)
            rel = os.path.relpath(full, REL_ROOT)
            zf.write(full, rel)

# 统计
total = sum(os.path.getsize(os.path.join(r, f))
            for r, _, fs in os.walk(PKG) for f in fs)
print('源码树文件数 %d，合计 %.2f MB' % (n, total / 1e6))
print('源码树：', PKG)
print('zip  ：', zip_path, '%.2f MB' % (os.path.getsize(zip_path) / 1e6))
exe_out = os.path.join(REL_ROOT, 'k-boost-cmyk-v%s.exe' % VERSION)
if os.path.isfile(exe_out):
    print('exe  ：', exe_out, '%.2f MB' % (os.path.getsize(exe_out) / 1e6))
