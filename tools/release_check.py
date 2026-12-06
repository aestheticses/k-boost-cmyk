# -*- coding: utf-8 -*-
"""发布前检查（release gate）：一个脚本跑完所有"发布物验证"。

用法（在仓库根执行）：
    python tools/release_check.py                 # 全量（结构 + 入口冒烟 + selftest + exe + 装包）
    python tools/release_check.py --quick         # 只做结构核对 + 入口冒烟（pre-push / CI 用，快）
    python tools/release_check.py --icc PATH      # selftest 用指定 ICC
    python tools/release_check.py --exe PATH      # 额外做 exe 冒烟（selftest + 转换 + 输出结构）
    python tools/release_check.py --skip-install  # 跳过 DSH 装包测试
    python tools/release_check.py --dsh-cli PATH  # 指定 dsh CLI 路径（默认自动探测）

发布树识别：
  - 开发树布局：<root>/release/k-boost-cmyk 存在 → 检查它
  - 发布树布局：脚本所在仓库根即发布树（含 package.json 与 dsh-bundle/）→ 检查根本身（CI 用）

检查项：
  1. structure  根 package.json / dsh-bundle 四件套 / patch 包名一致 / SKILL.md 副本一致 /
                发布版 SKILL.md 与 tools/skill_publish.md 一致（dev 模式）/ 无本机敏感路径
  2. entry      公开入口冒烟：cli/run.py --help、cli/build_lut.py --help、scripts/selftest.py --help、
                headless 导入、gui.app 导入
  3. selftest   完整自检（无 ICC 时 LUT 相关项 SKIP → 记为 WARN）
  4. exe        exe --selftest（读 %TEMP% 报告）+ 透明 PNG 转换 + 输出 PSD 结构核对
  5. install    临时 DSH profile 里 link: 安装发布树，确认被识别为 bundle（不污染日常 profile）
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sys

# 中文 Windows 控制台是 GBK：某些 stderr/stdout 片段（UTF-8 残片）会让 print 抛
# UnicodeEncodeError，把真正的 FAIL 原因盖掉。改为不可编码字符替换，不让门禁自己崩。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors='replace')
    except Exception:
        pass
import struct
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# 本机敏感路径（发布包里绝不允许出现）；全部拼接，源码文本里不出现完整串（防自匹配）
SENSITIVE = ('C:' + '\\Users\\' + 'Mir' + 'ax', 'D:' + '\\K-BOOST', 'Mir' + 'ax')
TEXT_EXT = ('.md', '.txt', '.json', '.yml', '.yaml', '.js', '.py', '.ps1')
SKIP_DIRS = {'.git', '__pycache__', 'build', 'build_gpu', 'dist', 'dist_gpu', '.pytest_cache'}

results = []  # (level, name, detail)  level: PASS / WARN / FAIL


def add(level, name, detail):
    results.append((level, name, detail))
    print('[%s] %-12s %s' % (level, name, detail), flush=True)


def find_released_root():
    cand = os.path.join(ROOT, 'release', 'k-boost-cmyk')
    if os.path.isdir(cand):
        return cand, True            # dev 模式
    if (os.path.isfile(os.path.join(ROOT, 'package.json'))
            and os.path.isdir(os.path.join(ROOT, 'dsh-bundle'))):
        return ROOT, False           # 发布树 / CI 模式
    return None, None


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def text_sha256(path):
    """内容哈希，忽略 CRLF/LF 差异（发布树经 git checkout 可能是 CRLF）。"""
    data = open(path, 'rb').read().replace(b'\r\n', b'\n')
    return hashlib.sha256(data).hexdigest()


def walk_text_files(base):
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith(TEXT_EXT):
                yield os.path.join(root, f)


def run(cmd, cwd=None, timeout=180):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          timeout=timeout, encoding='utf-8', errors='replace')


# ---------------- 1. 结构 ----------------
def check_structure(rel, is_dev):
    fails = []
    # 根 package.json
    pkg_path = os.path.join(rel, 'package.json')
    if not os.path.isfile(pkg_path):
        fails.append('缺少根 package.json')
    else:
        try:
            pkg = json.load(open(pkg_path, encoding='utf-8'))
            name = pkg.get('name', '')
            if not name:
                fails.append('package.json 缺 name')
            if not pkg.get('main'):
                fails.append('package.json 缺 main')
            patch = (pkg.get('dsh') or {}).get('bundle', {}).get('patch')
            if not patch:
                fails.append('package.json 缺 dsh.bundle.patch')
            elif not os.path.isfile(os.path.join(rel, patch.lstrip('./'))):
                fails.append('dsh.bundle.patch 指向的文件不存在：%s' % patch)
            main = pkg.get('main', '').lstrip('./')
            if main and not os.path.isfile(os.path.join(rel, main)):
                fails.append('main 指向的文件不存在：%s' % main)
            if not (pkg.get('engines') or {}).get('dsh'):
                fails.append('package.json 缺 engines.dsh')
        except Exception as e:
            fails.append('package.json 解析失败：%s' % e)

    # dsh-bundle 四件套
    b = os.path.join(rel, 'dsh-bundle')
    for f in ('package.json', 'cordis.patch.yml', 'index.js',
              os.path.join('skills', 'k-boost-cmyk', 'SKILL.md')):
        if not os.path.isfile(os.path.join(b, f)):
            fails.append('dsh-bundle 缺少 %s' % f)
    if not fails:
        bpkg = json.load(open(os.path.join(b, 'package.json'), encoding='utf-8'))
        bname = bpkg.get('name', '')
        root_name = json.load(open(pkg_path, encoding='utf-8')).get('name', '')
        if bname != root_name:
            fails.append('bundle 包名 %r != 根包名 %r（cordis 解析会失败）' % (bname, root_name))
        patch_txt = open(os.path.join(b, 'cordis.patch.yml'), encoding='utf-8').read()
        m = re.search(r'name:\s*[\'"]?([A-Za-z0-9@/._-]+)', patch_txt)
        if not m:
            fails.append('cordis.patch.yml 里找不到 name:')
        elif m.group(1) != root_name:
            fails.append('cordis.patch.yml name=%r != 包名 %r' % (m.group(1), root_name))

    # SKILL.md：根与 bundle 一致；dev 模式还要与发布源 tools/skill_publish.md 一致
    root_skill = os.path.join(rel, 'SKILL.md')
    bundle_skill = os.path.join(b, 'skills', 'k-boost-cmyk', 'SKILL.md')
    if os.path.isfile(root_skill) and os.path.isfile(bundle_skill):
        if text_sha256(root_skill) != text_sha256(bundle_skill):
            fails.append('根 SKILL.md 与 dsh-bundle 副本不一致')
    if is_dev:
        pub = os.path.join(ROOT, 'tools', 'skill_publish.md')
        if os.path.isfile(pub) and os.path.isfile(root_skill):
            if text_sha256(pub) != text_sha256(root_skill):
                fails.append('发布树 SKILL.md 与 tools/skill_publish.md 不一致（发布版被覆盖？）')
        else:
            fails.append('缺少发布源 tools/skill_publish.md 或发布树 SKILL.md')

    # 本机敏感路径（跳过本脚本的发布树副本：其 SENSITIVE 模式由拼接组成，不会自匹配）
    hits = []
    for p in walk_text_files(rel):
        if os.path.basename(p) == 'release_check.py':
            continue
        try:
            txt = open(p, encoding='utf-8', errors='ignore').read()
        except Exception:
            continue
        for s in SENSITIVE:
            if s in txt:
                hits.append('%s ← %s' % (os.path.relpath(p, rel), s))
                break
    if hits:
        fails.append('发布包含本机敏感路径：' + '；'.join(hits[:5]))

    if fails:
        add('FAIL', 'structure', '；'.join(fails))
        return False
    add('PASS', 'structure', 'package.json / dsh-bundle / patch 名 / SKILL.md / 无敏感路径 全部通过')
    return True


# ---------------- 2. 入口冒烟 ----------------
def check_entry(rel):
    py = sys.executable
    cases = [
        ('cli/run.py --help', [py, 'cli/run.py', '--help']),
        ('cli/build_lut.py --help', [py, 'cli/build_lut.py', '--help']),
        ('scripts/selftest.py --help', [py, 'scripts/selftest.py', '--help']),
        ('headless import', [py, '-c', 'import sys; sys.path.insert(0, "scripts"); import headless']),
        ('gui.app import', [py, '-c', 'import sys; sys.path[:0] = [".", "gui"]; import app']),
    ]
    bad = []
    for name, cmd in cases:
        try:
            r = run(cmd, cwd=rel, timeout=60)
            if r.returncode != 0:
                bad.append('%s（exit %d）%s' % (name, r.returncode,
                                               (r.stderr or '').strip().splitlines()[-1:] or ''))
        except Exception as e:
            bad.append('%s（%s）' % (name, e))
    if bad:
        add('FAIL', 'entry', '；'.join(bad))
        return False
    add('PASS', 'entry', '5 个公开入口冒烟全部通过')
    return True


# ---------------- 3. selftest ----------------
def check_selftest(rel, icc):
    py = sys.executable
    cmd = [py, 'scripts/selftest.py']
    if icc:
        cmd += ['--icc', icc]
    try:
        r = run(cmd, cwd=rel, timeout=900)
    except Exception as e:
        add('FAIL', 'selftest', '运行失败：%s' % e)
        return False
    if r.returncode != 0:
        tail = ' | '.join([ln for ln in (r.stdout or '').splitlines() if 'FAIL' in ln][:3])
        add('FAIL', 'selftest', '有失败项：%s' % (tail or (r.stdout or '')[-300:]))
        return False
    skip = (r.stdout or '').count('[SKIP]')
    if skip and not icc:
        add('WARN', 'selftest', '通过，但 %d 项 SKIP（未提供 ICC；发布前应带 --icc 复跑）' % skip)
    else:
        add('PASS', 'selftest', '全部通过（%d 项 SKIP）' % skip)
    return True


# ---------------- 4. exe 冒烟 ----------------
def _psd_structure(path):
    data = open(path, 'rb').read()
    ch, H, W, depth, mode = struct.unpack('>HIIHH', data[12:26])
    pos = 26
    pos += 4 + struct.unpack('>I', data[pos:pos + 4])[0]
    pos += 4 + struct.unpack('>I', data[pos:pos + 4])[0]
    pos += 4 + 4
    lc = struct.unpack('>h', data[pos:pos + 2])[0]; pos += 2
    pos += 16
    nch = struct.unpack('>H', data[pos:pos + 2])[0]; pos += 2
    ids = [struct.unpack('>h', data[pos + 6 * i:pos + 6 * i + 2])[0] for i in range(nch)]
    return ch, mode, lc, ids


def check_exe(exe_path, icc, lut):
    if not os.path.isfile(exe_path):
        add('WARN', 'exe', '未找到 exe：%s（跳过）' % exe_path)
        return True
    exe_dir = os.path.dirname(exe_path)
    report = os.path.join(tempfile.gettempdir(), 'kboost_selftest_report.txt')
    try:
        os.remove(report)
    except OSError:
        pass
    cmd = [exe_path, '--selftest']
    if icc:
        cmd += ['--icc', icc]
    try:
        r = run(cmd, cwd=exe_dir, timeout=600)
    except Exception as e:
        add('FAIL', 'exe', 'selftest 启动失败：%s' % e)
        return False
    if not os.path.isfile(report):
        add('FAIL', 'exe', '未生成 selftest 报告（%s）' % report)
        return False
    txt = open(report, encoding='utf-8', errors='replace').read()
    m = re.search(r'PASS\s+(\d+)\s*/\s*FAIL\s+(\d+)\s*/\s*SKIP\s+(\d+)', txt)
    if not m:
        add('FAIL', 'exe', 'selftest 报告格式异常')
        return False
    npass, nfail, nskip = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if nfail > 0:
        add('FAIL', 'exe', 'selftest FAIL %d 项' % nfail)
        return False

    # 转换 + 输出结构核对（需要 LUT 与一张透明样例图）
    conv_ok = True
    conv_note = ''
    if lut and os.path.isdir(lut):
        tmp = tempfile.mkdtemp(prefix='relcheck_')
        try:
            # 构造 64x64 透明 PNG（只需 Pillow）
            from PIL import Image
            import numpy as np
            png = os.path.join(tmp, 'alpha.png')
            arr = np.zeros((64, 64, 4), np.uint8)
            arr[..., 0] = 180; arr[..., 1] = 90; arr[..., 2] = 40; arr[..., 3] = 255
            arr[0, 0, 3] = 0
            Image.fromarray(arr, 'RGBA').save(png)
            out = os.path.join(tmp, 'out')
            r2 = run([exe_path, '--convert', png, '--out', out, '--lut', lut], cwd=exe_dir, timeout=300)
            psds = [f for f in os.listdir(out)] if os.path.isdir(out) else []
            psd_list = [f for f in psds if f.lower().endswith('.psd')]
            if not psd_list:
                conv_ok = False
                conv_note = '转换未产出 PSD（透明输入应输出 PSD）'
            else:
                ch, mode, lc, ids = _psd_structure(os.path.join(out, psd_list[0]))
                if not (ch == 5 and mode == 4 and lc == -1 and ids == [-1, 0, 1, 2, 3]):
                    conv_ok = False
                    conv_note = 'PSD 结构异常：ch=%d mode=%d layer_count=%d ids=%s' % (ch, mode, lc, ids)
        except Exception as e:
            conv_ok = False
            conv_note = '转换验证异常：%s' % e
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        conv_note = '未提供 --lut，跳过转换验证'

    if not conv_ok:
        add('FAIL', 'exe', conv_note)
        return False
    add('PASS', 'exe', 'selftest %d/%d 通过；转换输出 PSD 结构正确%s' % (
        npass, npass + nfail, ('；' + conv_note) if conv_note else ''))
    return True


# ---------------- 5. 装包测试 ----------------
def find_dsh_cli(explicit=None):
    if explicit and os.path.isfile(explicit):
        return explicit
    p = shutil.which('dsh')
    if p:
        return p
    cand = r'D:\DeepSeek\resources\runtime\cli\bin\dsh.cmd'
    if os.path.isfile(cand):
        return cand
    return None


def check_install(rel, dsh_cli):
    if not dsh_cli:
        add('WARN', 'install', '未找到 dsh CLI，跳过装包测试')
        return True
    name = json.load(open(os.path.join(rel, 'package.json'), encoding='utf-8')).get('name', '')
    dsh_home = os.environ.get('DSH_HOME') or os.path.join(os.path.expanduser('~'), '.dsh')
    prof = '_relcheck_%d' % int(time.time())
    link_src = 'link:' + os.path.abspath(rel).replace('\\', '/')
    try:
        r = run([dsh_cli, 'plugin', '--profile', prof, 'add', link_src], timeout=300)
        pp = os.path.join(dsh_home, 'profiles', prof, 'package.json')
        ok = False
        detail = ''
        if os.path.isfile(pp):
            prof_pkg = json.load(open(pp, encoding='utf-8'))
            deps = prof_pkg.get('dependencies', {})
            bundles = (prof_pkg.get('dsh') or {}).get('profile', {}).get('bundles', [])
            if name in deps and name in bundles:
                ok = True
                detail = '已识别为 profile bundle（%s）' % name
            else:
                detail = '依赖=%s bundles=%s' % (name in deps, name in bundles)
        else:
            detail = '安装后未生成 profile package.json（退出码 %d）' % r.returncode
        return ok, detail
    except Exception as e:
        return False, '装包测试异常：%s' % e
    finally:
        shutil.rmtree(os.path.join(dsh_home, 'profiles', prof), ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description='发布前检查（结构 + 入口 + selftest + exe + 装包）')
    ap.add_argument('--quick', action='store_true', help='只做结构核对 + 入口冒烟（快）')
    ap.add_argument('--icc', default=os.environ.get('KBOOST_ICC'),
                    help='selftest 用的 ICC（默认取环境变量 KBOOST_ICC；未提供则 LUT 相关项 SKIP）')
    ap.add_argument('--lut', default=os.environ.get('KBOOST_LUT'),
                    help='exe 转换验证用的 LUT 目录（默认取环境变量 KBOOST_LUT）')
    ap.add_argument('--exe', default=None, help='exe 路径（--quick 之外的 exe 冒烟）')
    ap.add_argument('--skip-exe', action='store_true', help='跳过 exe 冒烟')
    ap.add_argument('--skip-install', action='store_true', help='跳过装包测试')
    ap.add_argument('--dsh-cli', default=None, help='dsh CLI 路径（默认自动探测）')
    args = ap.parse_args(argv)

    print('k-boost-cmyk 发布检查  %s' % time.strftime('%Y-%m-%d %H:%M:%S'))
    rel, is_dev = find_released_root()
    if not rel:
        print('无法定位发布树（既没有 release/k-boost-cmyk，也不是发布树根）')
        return 2
    print('发布树：%s（%s）' % (rel, 'dev 模式' if is_dev else '发布树模式'))
    icc = args.icc if (args.icc and os.path.isfile(args.icc)) else None
    if args.icc and not icc:
        print('提示：ICC 不存在（%s），selftest 的 LUT 相关项会 SKIP' % args.icc)
    elif not args.icc:
        print('提示：未提供 --icc / KBOOST_ICC，selftest 的 LUT 相关项会 SKIP')
    lut = args.lut if (args.lut and os.path.isdir(args.lut)) else None

    ok_structure = check_structure(rel, is_dev)
    ok_entry = check_entry(rel)
    ok_selftest = True
    ok_exe = True
    ok_install = True
    if not args.quick:
        ok_selftest = check_selftest(rel, icc)
        if not args.skip_exe:
            exe = args.exe
            if exe is None:
                cands = [os.path.join(ROOT, 'dist', 'k-boost-cmyk.exe'),
                         os.path.join(ROOT, 'release', 'k-boost-cmyk.exe')]
                for c in cands:
                    if os.path.isfile(c):
                        exe = c
                        break
            ok_exe = check_exe(exe or '', icc, lut)
        if not args.skip_install:
            ok_install, detail = check_install(rel, find_dsh_cli(args.dsh_cli))
            add('PASS' if ok_install else 'FAIL', 'install', detail)

    npass = sum(1 for r in results if r[0] == 'PASS')
    nwarn = sum(1 for r in results if r[0] == 'WARN')
    nfail = sum(1 for r in results if r[0] == 'FAIL')
    print('\n结果：%d PASS / %d WARN / %d FAIL' % (npass, nwarn, nfail))
    if nfail:
        print('发布检查未通过 —— 不要发布/推送。')
        return 1
    print('发布检查通过%s' % ('（含 WARN，请人工确认）' if nwarn else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
