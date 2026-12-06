# -*- coding: utf-8 -*-
"""组装 GitHub 发布包：release/k-boost-cmyk/（源码树）+ release/k-boost-cmyk-v<版本>.exe + zip。

白名单方式：只拷发布需要的文件，内部资料（SKILL.md / REFERENCE / 备份 / 实验 LUT）一律不带。

v1.3 修复2 的改动（C 报告 C03）：
1. **README 以发布树为单一来源**：release/k-boost-cmyk/README.md 已存在时默认**不覆盖**，
   避免把开发目录里的旧 README 冲掉发布版；确需用开发版覆盖时显式传 --update-readme。
2. **zip 排除 .git / __pycache__ / *.pyc 等**：不再把 git 对象打进源码 zip。
3. 组装后**核对多余文件**：列出发布树里本次没拷贝、也不属于发布内容的文件（默认只警告，
   --prune 才删除；.git 永远保留且不参与核对）。
4. 支持 --src / --release-root / --version / --no-exe / --no-zip，便于在临时目录演练。

用法（在仓库根目录执行）：
    python tools/assemble_release.py
    python tools/assemble_release.py --release-root D:/tmp/rel --no-exe    # 演练，不碰正式 release/
"""
import argparse
import json
import os
import shutil
import sys
import zipfile

VERSION = '1.3.6'
TOP_FILES = [
    'README.md', 'LICENSE', 'THIRD-PARTY-NOTICES.md',
    'requirements.txt', 'config.py', 'core.py',
    'install_skill.ps1', # 一键安装到 ~/.dsh/skills/
]
# 发布版 SKILL.md 的单一来源：开发树 SKILL.md 是本机开发版（含本机流程），
# 不能进发布包；发布树根与 dsh-bundle 内的 SKILL.md 一律从这份复制。
SKILL_PUBLISH = 'tools/skill_publish.md'
# 发布树根 package.json：把 dsh-bundle 子目录包装成可安装的 DSH bundle，
# 使 `dsh plugin add <repo>` 指向包根（dsh.so L3「安装规格指向包根」要求）。
PUBLISH_PACKAGE_JSON = {
    'name': 'k-boost-cmyk-skill',
    'version': '0.0.0',   # 主流程写入时用 VERSION 覆盖（与 Release 版本号一致）
    'description': 'DSH skill bundle: 增强黑版 / 提黑保色转 CMYK（GCR，单色黑为主 + 少量 CMY 修正）——RGB/CMYK → Japan Color 2001 Coated 印刷分色',
    'type': 'module',
    'main': './dsh-bundle/index.js',
    'exports': {'.': './dsh-bundle/index.js'},
    'files': ['dsh-bundle'],
    'dsh': {'bundle': {'patch': './dsh-bundle/cordis.patch.yml'}},
    'engines': {'dsh': '>=0.2.0-rc.2'},
    'keywords': ['dsh-skill', 'cmyk', 'rgb-to-cmyk', 'gcr', 'black-plate',
                 'japan-color', 'prepress', 'color-conversion'],
    'license': 'GPL-3.0-or-later',
    'repository': {'type': 'git',
                   'url': 'git+https://github.com/aestheticses/k-boost-cmyk.git'},
}
SCRIPTS = [
    'lcms16.py', 'kboost.py', 'pipeline.py', 'lut_cmyk.py', 'lut_cyl.py',
    'lut_backend.py', 'psdread.py', 'psdwrite.py', 'srgb_lab.py',
    'icc_tools.py', 'build_lut.py', 'selftest.py', 'headless.py',
    'psd_extra_resources.bin', 'pngread16.py', 'sRGB Color Space Profile.icm',
]
# 这些目录整目录拷贝（会自动跳过 __pycache__ / *.pyc）
DIRS = ['cli', 'docs', 'tools', 'packaging', 'gui', 'dsh-bundle', '.github']
SKIP_DIRS = {'.git', '__pycache__', '.pytest_cache', '.idea', '.vscode'}
SKIP_SUFFIX = ('.pyc', '.pyo', '.tmp', '.log')
# BACKLOG.md / HANDOFF.md 是内部备忘录与交接文档，不随发布包分发
SKIP_NAMES = {'Thumbs.db', '.DS_Store', 'BACKLOG.md', 'HANDOFF.md'}


def _skip(name):
    return name in SKIP_NAMES or name.endswith(SKIP_SUFFIX)


def _copy(src, dst):
    os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
    shutil.copy2(src, dst)


def _expected_rel_paths(src):
    """本次白名单应产出的文件相对路径集合（相对包目录）。"""
    exp = set()
    for f in TOP_FILES:
        if os.path.isfile(os.path.join(src, f)):
            exp.add(f)
    exp.add('SKILL.md')            # 由 tools/skill_publish.md 生成
    exp.add('package.json')        # 由 PUBLISH_PACKAGE_JSON 生成
    for f in SCRIPTS:
        if os.path.isfile(os.path.join(src, 'scripts', f)):
            exp.add(os.path.join('scripts', f))
    if os.path.isfile(os.path.join(src, 'scripts', 'liblcms2-2.dll')):
        exp.add(os.path.join('scripts', 'liblcms2-2.dll'))
    for d in DIRS:
        sp = os.path.join(src, d)
        if not os.path.isdir(sp):
            continue
        for root, dirs, files in os.walk(sp):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in files:
                if _skip(f):
                    continue
                rel = os.path.relpath(os.path.join(root, f), src)
                exp.add(rel)
    return exp


def _walk_pkg(pkg):
    """遍历包目录，跳过 .git / __pycache__ 等；返回相对路径列表。"""
    out = []
    for root, dirs, files in os.walk(pkg):
        dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
        for f in files:
            if _skip(f):
                continue
            out.append(os.path.relpath(os.path.join(root, f), pkg))
    return out


def assemble(src, rel_root, version=VERSION, copy_exe=True, make_zip=True,
             update_readme=False, prune=False):
    src = os.path.abspath(src)
    rel_root = os.path.abspath(rel_root)
    pkg = os.path.join(rel_root, 'k-boost-cmyk')
    print('源码 :', src)
    print('发布 :', pkg)
    print('版本 :', version)

    if not os.path.isdir(src):
        raise SystemExit('源码目录不存在：%s' % src)

    # release/k-boost-cmyk 同时也是 git 仓库（已推 GitHub）：有 .git 时不能清空，
    # 只按白名单覆盖文件，否则会把 .git 和提交历史一起删掉。
    keep_git = os.path.isdir(os.path.join(pkg, '.git'))
    if os.path.isdir(pkg) and not keep_git:
        shutil.rmtree(pkg)
    os.makedirs(pkg, exist_ok=True)
    os.makedirs(os.path.join(pkg, 'scripts'), exist_ok=True)
    if keep_git:
        print('检测到 .git：保留仓库，按白名单覆盖文件（不清目录）')

    expected = _expected_rel_paths(src)
    n = 0
    print('\n[1/4] 顶层文件')
    for f in TOP_FILES:
        p = os.path.join(src, f)
        if not os.path.isfile(p):
            print('  MISSING top file:', f)
            continue
        if f == 'README.md' and os.path.isfile(os.path.join(pkg, 'README.md')) and not update_readme:
            print('  README.md：保留发布树版本（单一来源；需要覆盖请传 --update-readme）')
            continue
        _copy(p, os.path.join(pkg, f))
        n += 1
        print('  +', f)

    # 发布版 SKILL.md（单一来源 tools/skill_publish.md）+ 根 package.json
    skill_src = os.path.join(src, SKILL_PUBLISH)
    if os.path.isfile(skill_src):
        _copy(skill_src, os.path.join(pkg, 'SKILL.md'))
        n += 1
        print('  + SKILL.md（发布版，来源 %s）' % SKILL_PUBLISH)
        # DSH 插件市场 bundle 内的技能副本，保持与根 SKILL.md 一致
        bundle_skill = os.path.join(pkg, 'dsh-bundle', 'skills', 'k-boost-cmyk', 'SKILL.md')
        if os.path.isdir(os.path.dirname(bundle_skill)):
            _copy(skill_src, bundle_skill)
            print('  + dsh-bundle/skills/k-boost-cmyk/SKILL.md（副本同步）')
    else:
        print('  MISSING 发布版 SKILL.md：%s' % SKILL_PUBLISH)
    pkg_json = dict(PUBLISH_PACKAGE_JSON)
    pkg_json['version'] = version
    with open(os.path.join(pkg, 'package.json'), 'w', encoding='utf-8', newline='\n') as fh:
        json.dump(pkg_json, fh, ensure_ascii=False, indent=2)
        fh.write('\n')
    n += 1
    print('  + package.json（bundle 转发清单）')

    print('\n[2/4] scripts/')
    script_n = 0
    for f in SCRIPTS:
        p = os.path.join(src, 'scripts', f)
        if not os.path.isfile(p):
            print('  MISSING script:', f)
            continue
        _copy(p, os.path.join(pkg, 'scripts', f))
        n += 1
        script_n += 1
    dll = os.path.join(src, 'scripts', 'liblcms2-2.dll')
    if os.path.isfile(dll):
        _copy(dll, os.path.join(pkg, 'scripts', 'liblcms2-2.dll'))
        n += 1
        script_n += 1
    print('  拷入 %d 个脚本文件（含 DLL）' % script_n)

    print('\n[3/4] 目录：%s' % ', '.join(DIRS))
    dircount = 0
    for d in DIRS:
        sp = os.path.join(src, d)
        dp = os.path.join(pkg, d)
        if not os.path.isdir(sp):
            print('  MISSING dir:', d)
            continue
        for root, dirs, files in os.walk(sp):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in files:
                if _skip(f):
                    continue
                rel = os.path.relpath(os.path.join(root, f), sp)
                _copy(os.path.join(root, f), os.path.join(dp, rel))
                n += 1
                dircount += 1
    print('  拷贝 %d 个文件' % dircount)

    # 目录拷贝（dsh-bundle 等）会把 [1/4] 已同步好的 bundle SKILL.md 覆盖成开发树旧副本，
    # 这里再按单一来源 tools/skill_publish.md 覆盖一次，保证根 SKILL.md 与 bundle 副本逐字节一致。
    if os.path.isfile(skill_src):
        bundle_skill = os.path.join(pkg, 'dsh-bundle', 'skills', 'k-boost-cmyk', 'SKILL.md')
        if os.path.isdir(os.path.dirname(bundle_skill)):
            _copy(skill_src, bundle_skill)
            print('  + dsh-bundle/skills/k-boost-cmyk/SKILL.md（目录拷贝后再次同步）')

    # ---- 多余文件核对（.git 不算；默认只警告，--prune 删除）----
    extra = [p for p in _walk_pkg(pkg) if p not in expected]
    if extra:
        print('\n[!] 发布树里有 %d 个本次白名单之外的文件：' % len(extra))
        for p in sorted(extra)[:20]:
            print('    ?', p)
        if len(extra) > 20:
            print('    ... 其余 %d 个' % (len(extra) - 20))
        if prune:
            for p in extra:
                os.remove(os.path.join(pkg, p))
            print('    --prune：已删除这些文件')
        else:
            print('    （保留；确认无用可传 --prune 删除）')
    else:
        print('\n[OK] 发布树没有多余文件')

    exe_out = None
    if copy_exe:
        print('\n[4/4] exe')
        exe_src = os.path.join(src, 'dist_oss', 'k-boost-cmyk.exe')
        if os.path.isfile(exe_src):
            exe_out = os.path.join(rel_root, 'k-boost-cmyk-v%s.exe' % version)
            _copy(exe_src, exe_out)
            print('  +', exe_out)
        else:
            print('  MISSING exe:', exe_src)

    zip_path = None
    if make_zip:
        zip_path = os.path.join(rel_root, 'k-boost-cmyk-src-v%s.zip' % version)
        if os.path.isfile(zip_path):
            os.remove(zip_path)
        entries = _walk_pkg(pkg)
        with zipfile.ZipFile(zip_path, 'w', zipfile.ZIP_DEFLATED) as zf:
            for rel in entries:
                full = os.path.join(pkg, rel)
                zf.write(full, 'k-boost-cmyk/' + rel.replace(os.sep, '/'))
        print('\nzip：%s（%d 个文件，%.2f MB）'
              % (zip_path, len(entries), os.path.getsize(zip_path) / 1e6))

    # ---- 统计 ----
    total_files = sum(len(fs) for _, _, fs in os.walk(pkg))
    total = sum(os.path.getsize(os.path.join(r, f))
                for r, _, fs in os.walk(pkg) for f in fs)
    print('\n源码树：%d 个文件，%.2f MB' % (total_files, total / 1e6))
    print('源码树路径：', pkg)
    if exe_out:
        print('exe：', exe_out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description='组装 k-boost-cmyk 发布包')
    # 默认源码根 = 本脚本所在目录的上一级（即仓库根），不写死本机路径
    default_src = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument('--src', default=default_src, help='开发版仓库根目录')
    ap.add_argument('--release-root', default=None,
                    help='release 输出根目录（默认 <src>/release；调试请指向临时目录）')
    ap.add_argument('--version', default=VERSION, help='版本号（默认 %s）' % VERSION)
    ap.add_argument('--no-exe', action='store_true', help='不拷 exe')
    ap.add_argument('--no-zip', action='store_true', help='不生成源码 zip')
    ap.add_argument('--update-readme', action='store_true',
                    help='用开发版 README 覆盖发布树 README（默认保留发布版）')
    ap.add_argument('--prune', action='store_true',
                    help='删除发布树里本次白名单之外的文件（.git 不动）')
    args = ap.parse_args(argv)
    rel_root = args.release_root or os.path.join(os.path.abspath(args.src), 'release')
    return assemble(args.src, rel_root, version=args.version,
                    copy_exe=not args.no_exe, make_zip=not args.no_zip,
                    update_readme=args.update_readme, prune=args.prune)


if __name__ == '__main__':
    sys.exit(main())
