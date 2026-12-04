# -*- coding: utf-8 -*-
"""k-boost-cmyk 命令行入口（GPU 版 / 也可纯 CPU）。

先把你的目标 ICC 构建成 LUT（只需一次）：
    python cli/build_lut.py --icc "C:\\Profiles\\JapanColor2001Coated.icc" --out luts/japan2001

然后转换：
    python cli/run.py --out 输出目录 --lut-dir luts/japan2001 图片1.jpg 图片2.png 某个文件夹

常用：
    --prefix CMYK_          低饱和路径的输出文件名前缀（默认空）
    --prefix-hi HI_         高饱和路径的前缀（默认同 --prefix）
    --config my.json        从 JSON 读参数（优先级低于命令行）
    --dry-run               只打印生效参数与目标，不真的转

全部参数（12 个主要 + 11 个高级）用 `--help` 查看，也可以直接写在同一个 JSON 里。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

import config  # noqa: E402


def _env():
    """延迟导入运行环境（放到参数解析之后，--help 不必加载 lcms/torch）。"""
    import core  # noqa: E402
    return core


def _find_lut_dir_by_icc(icc_path, root=ROOT):
    """在 <root>/luts/*/meta.json 里按 ICC md5 找已构建的 LUT 目录。"""
    import hashlib
    h = hashlib.md5()
    with open(icc_path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    md5 = h.hexdigest()
    luts = os.path.join(root, 'luts')
    if not os.path.isdir(luts):
        return None
    for name in sorted(os.listdir(luts)):
        meta_path = os.path.join(luts, name, 'meta.json')
        if not os.path.isfile(meta_path):
            continue
        try:
            with open(meta_path, encoding='utf-8') as fh:
                meta = json.load(fh)
        except Exception:
            continue
        if meta.get('icc', {}).get('md5') == md5:
            return os.path.join(luts, name), meta
    return None


def _lut_meta(lut_dir):
    p = os.path.join(lut_dir, 'meta.json')
    if os.path.isfile(p):
        try:
            with open(p, encoding='utf-8') as fh:
                return json.load(fh)
        except Exception:
            pass
    return {}


def build_parser():
    ap = argparse.ArgumentParser(
        prog='k-boost-cmyk',
        description='提黑保色转 CMYK —— 低饱和区改单色黑为主，保持 Lab，降低 TAC。',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    g = ap.add_argument_group('输入 / 输出')
    g.add_argument('--out', required=True, help='输出目录（不存在会创建）')
    g.add_argument('--prefix', default='', help='低饱和路径输出前缀，如 CMYK_')
    g.add_argument('--prefix-hi', default=None, help='高饱和路径输出前缀（默认同 --prefix）')
    g.add_argument('--config', default=None, help='JSON 参数文件（命令行优先）')
    g.add_argument('--dry-run', action='store_true', help='只打印生效参数与目标，不转换')
    g.add_argument('--quiet', action='store_true', help='少打印')
    g.add_argument('files', nargs='*', help='图片文件或文件夹（png/jpg/jpeg/tif/tiff/psd）')

    t = ap.add_argument_group('目标印刷条件')
    t.add_argument('--icc', default=None,
                   help='目标 CMYK profile（.icc）。不给则用程序自带默认（Japan Color 2001 Coated）')
    t.add_argument('--lut-dir', default=None,
                   help='LUT 目录（含 lut_cyl_lo.npz / lut_cyl_hi.npz）。不给则按 --icc 自动找 luts/*')

    # 参数覆盖：直接由 config.PARAM_META 生成，避免两处维护
    for key, meta in config.PARAM_META.items():
        if meta.get('group') == 'hidden':
            continue
        cli = '--' + key.replace('_', '-')
        group = ap.add_argument_group(
            '主要设置' if meta.get('group') == 'main' else '高级设置')
        help_txt = '%s / %s' % (meta.get('zh', key), meta.get('en', ''))
        typ = meta.get('type')
        if typ == 'bool':
            group.add_argument(cli, dest=key, action=argparse.BooleanOptionalAction,
                               default=None, help=help_txt)
        elif typ == 'list':
            group.add_argument(cli, dest=key, type=float, nargs=2, default=None,
                               metavar=('RADIUS', 'SIGMA'), help=help_txt)
        elif typ == 'int':
            en = meta.get('enum')
            group.add_argument(cli, dest=key, type=int, default=None,
                               choices=en if en else None, help=help_txt)
        else:
            group.add_argument(cli, dest=key, type=float, default=None, help=help_txt)
    return ap


def config_from_args(args):
    cfg = config.BoostConfig()
    if args.config:
        base = config.BoostConfig.from_json(args.config)
        for k in base.__dataclass_fields__:
            setattr(cfg, k, getattr(base, k))
    for key, meta in config.PARAM_META.items():
        v = getattr(args, key, None)
        if v is None:
            continue
        if meta.get('type') == 'list':
            v = [float(x) for x in v]
        elif meta.get('type') == 'int':
            v = int(v)
        setattr(cfg, key, v)
    return cfg


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    cfg = config_from_args(args)

    warns = cfg.warnings()
    errs = cfg.errors()
    for m in errs:
        print(m, file=sys.stderr)
    for m in warns:
        print(m, file=sys.stderr)
    if errs:
        return 2

    core = _env()

    # ---- 目标 ICC / LUT ----
    icc = args.icc
    lut_dir = args.lut_dir
    meta = {}
    if icc and not lut_dir:
        found = _find_lut_dir_by_icc(icc)
        if found:
            lut_dir, meta = found
            if not args.quiet:
                print('自动找到 LUT：%s' % lut_dir)
        else:
            print('[错误] 没找到用 %s 构建的 LUT。先运行：\n'
                  '   python cli/build_lut.py --icc "%s" --out luts/<名字>\n'
                  '再把这个目录传给 --lut-dir' % (icc, icc), file=sys.stderr)
            return 3
    if lut_dir:
        meta = _lut_meta(lut_dir)
    # 发布版不内置 ICC：只给 --lut-dir 时，从 LUT 的 meta.json 里找回目标 ICC
    if lut_dir and not icc:
        icc = (meta.get('icc') or {}).get('path')
        if icc and not os.path.isfile(icc):
            print('[警告] LUT 记录的目标 ICC 已不在：%s' % icc, file=sys.stderr)
            icc = None
    if not icc:
        print('[错误] 需要目标 ICC：用 --icc 指定，或 --lut-dir 指向由该 ICC 构建的 LUT 目录',
              file=sys.stderr)
        return 3
    info = core.configure_target(icc_path=icc, lut_dir=lut_dir)

    ink = meta.get('ink_limits', {})
    if not args.quiet:
        print('目标 ICC : %s' % info['icc'])
        print('        md5 %s' % info['jc_md5'])
        print('LUT      : %s' % info['lut_lo'].rsplit(os.sep, 1)[0])
        if ink:
            print('油墨上限 : TAC %.0f%% / K %.0f%%（构建时确定）'
                  % (ink.get('tac_pct', 0), ink.get('k_max_pct', 0)))
        print('参数指纹 : %s' % cfg.lut_hash())

    files = core.collect_files(args.files)
    if not files:
        print('[错误] 没有可处理的文件', file=sys.stderr)
        return 4
    outdir = os.path.abspath(args.out)
    os.makedirs(outdir, exist_ok=True)

    # 参数快照（可复现）
    snap = {
        'config': cfg.to_json(),
        'target': {'icc': info['icc'], 'md5': info['jc_md5'],
                   'lut_dir': os.path.dirname(info['lut_lo']),
                   'ink_limits': ink},
        'files': [os.path.basename(f) for f in files],
        'prefix': args.prefix, 'prefix_hi': args.prefix_hi or args.prefix,
    }
    with open(os.path.join(outdir, 'run_config.json'), 'w', encoding='utf-8') as fh:
        json.dump(snap, fh, ensure_ascii=False, indent=2)

    if args.dry_run:
        print('\n[dry-run] %d 个文件，参数已写入 %s' % (len(files), os.path.join(outdir, 'run_config.json')))
        return 0

    if not args.quiet:
        print('\n开始转换 %d 个文件 → %s\n' % (len(files), outdir))

    def progress(done, total, name):
        if not args.quiet:
            print('  [%d/%d] %s' % (done, total, name), flush=True)

    res = core.process_files_parallel(
        files, outdir, args.prefix,
        prefix_hi=args.prefix_hi or args.prefix,
        low_sat_ratio=cfg.split_threshold, cfg=cfg, progress=progress)

    ok = sum(1 for r in res if r.get('ok'))
    print('\n完成：成功 %d / %d' % (ok, len(res)))
    print('%-34s %-30s %-6s %-4s %s' % ('源文件', '输出', 'ΔE', '路线', '备注'))
    for r in res:
        if r.get('ok'):
            print('%-34s %-30s %-6.2f %-4s %s'
                  % (os.path.basename(str(r['file'])), os.path.basename(r['out']),
                     r['de_mean'], 'hi' if r.get('use_hi') else 'lo',
                     '; '.join(r.get('warns') or [])))
        else:
            print('%-34s %s' % (os.path.basename(str(r.get('file'))), r.get('err')))
    return 0 if ok == len(res) else 1


if __name__ == '__main__':
    sys.exit(main())
