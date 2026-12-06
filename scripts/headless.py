# -*- coding: utf-8 -*-
"""无 GUI 批量转换入口（给 exe 用：k-boost-cmyk.exe --convert ...）。

设计目标：**一条命令完成转换，不加载技能文档、不做 ΔE 检查、不弹窗**。
结果只写报告文件，调用方（人或 agent）看一行摘要即可。

用法（exe 同级 luts/ 里有已构建 LUT 时最省事）：
    k-boost-cmyk.exe --convert <文件或目录> [更多路径...] \
        [--out 输出目录] [--icc ICC路径] [--lut LUT目录] [--prefix HI_]

默认：
    · ICC / LUT：自动用 exe 同级 luts/*/meta.json 里记录的那套（取第一个）
    · 输出目录：<输入所在目录>\\K-BOOST输出
    · 高层前缀：自动（低饱和 CMYK_ / 高饱和 HI_，与 GUI 一致）
报告：<输出目录>\\convert_report.txt（每文件一行：ok / 耗时 / 输出名，无 ΔE）
退出码：0 = 全部成功，1 = 有失败，2 = 参数/环境错误
"""
import json
import os
import sys
import time


def _parse(argv):
    args = {'paths': [], 'out': None, 'icc': None, 'lut': None, 'prefix': None}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == '--convert':
            i += 1
            while i < len(argv) and not argv[i].startswith('--'):
                args['paths'].append(argv[i])
                i += 1
            continue
        if a in ('--out', '--icc', '--lut', '--prefix') and i + 1 < len(argv):
            args[a[2:]] = argv[i + 1]
            i += 2
            continue
        i += 1
    return args


def _find_target(args):
    """返回 (icc_path, lut_dir)。优先命令行，其次 exe/仓库同级 luts/*/meta.json。"""
    roots = []
    if getattr(sys, 'frozen', False):
        roots.append(os.path.dirname(sys.executable))
    else:
        roots.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    lut_dir = args.get('lut')
    icc = args.get('icc')
    if not lut_dir:
        for root in roots:
            ld = os.path.join(root, 'luts')
            if not os.path.isdir(ld):
                continue
            for name in sorted(os.listdir(ld)):
                mp = os.path.join(ld, name, 'meta.json')
                if not os.path.isfile(mp):
                    continue
                try:
                    with open(mp, encoding='utf-8') as fh:
                        meta = json.load(fh)
                except Exception:
                    continue
                lut_dir = os.path.join(ld, name)
                if not icc:
                    import icc_tools
                    icc = icc_tools.resolve_icc(meta.get('icc'),
                                               [root, os.path.dirname(root), lut_dir,
                                                os.path.dirname(lut_dir), os.getcwd()])
                break
            if lut_dir:
                break
    if not lut_dir:
        return None, None
    if not icc or not os.path.isfile(icc):
        # 额外兜底：LUT 目录同级放着的任意唯一 .icc（用户把 ICC 和 luts/ 拷到一起时）
        parent = os.path.dirname(lut_dir)
        cands = []
        for d in (parent, os.path.dirname(parent)):
            if os.path.isdir(d):
                cands += [os.path.join(d, f) for f in os.listdir(d)
                          if f.lower().endswith(('.icc', '.icm'))]
        if len(cands) == 1:
            icc = os.path.abspath(cands[0])
    if not icc or not os.path.isfile(icc):
        return None, lut_dir
    return icc, lut_dir


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    args = _parse(argv)
    if not args['paths']:
        return 2
    import config
    import core

    icc, lut_dir = _find_target(args)
    if not lut_dir:
        return 2
    if not icc:
        return 2

    # 收集输入
    files = core.collect_files(args['paths'])
    if not files:
        return 2

    out_dir = args['out'] or os.path.join(os.path.dirname(os.path.abspath(files[0])),
                                          'K-BOOST输出')
    os.makedirs(out_dir, exist_ok=True)
    core.configure_target(icc_path=icc, lut_dir=lut_dir)
    cfg = config.BoostConfig()
    prefix = args.get('prefix') or ''

    t_all = time.time()
    lines = ['k-boost-cmyk 无 GUI 转换  %s' % time.strftime('%Y-%m-%d %H:%M:%S'),
             'ICC  : %s' % icc, 'LUT  : %s' % lut_dir, '输出 : %s' % out_dir,
             '文件 : %d' % len(files), '']
    ok_n = 0
    for src in files:
        t0 = time.time()
        try:
            r = core.process_file(src, out_dir, prefix=prefix, cfg=cfg)
            if r.get('ok'):
                ok_n += 1
                lines.append('[OK]   %-38s %6.2fs -> %s%s' % (
                    os.path.basename(src), time.time() - t0,
                    'HI ' if r.get('use_hi') else 'LO ',
                    os.path.basename(str(r.get('out')))))
            else:
                lines.append('[FAIL] %-38s %r' % (os.path.basename(src), r.get('err')))
        except Exception as e:
            lines.append('[ERR]  %-38s %r' % (os.path.basename(src), e))

    lines += ['', '合计 %d/%d 成功   用时 %.1fs' % (ok_n, len(files), time.time() - t_all)]
    rep = os.path.join(out_dir, 'convert_report.txt')
    try:
        with open(rep, 'w', encoding='utf-8') as fh:
            fh.write('\n'.join(lines) + '\n')
    except Exception:
        pass
    try:
        print('\n'.join(lines), flush=True)
    except Exception:
        pass
    return 0 if ok_n == len(files) else 1
