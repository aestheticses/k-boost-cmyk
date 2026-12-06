# -*- coding: utf-8 -*-
"""k-boost-cmyk 命令行入口（GPU 版 / 也可纯 CPU）。

先把你的目标 ICC 构建成 LUT（只需一次）：
    python cli/build_lut.py --icc "C:\\Profiles\\JapanColor2001Coated.icc" --out luts/japan2001

然后转换：
    python cli/run.py --out 输出目录 --lut-dir luts/japan2001 图片1.jpg 图片2.png 某个文件夹

常用：
    --prefix CMYK_          低饱和路径的输出文件名前缀（默认空）
    --prefix-hi HI_         高饱和路径的前缀（默认同 --prefix）
    --config my.json        从 JSON 读参数（命令行优先级更高；也可直接传 run_config.json）
    --dry-run               只打印生效参数与目标，不转换、不创建输出目录、不写文件

全部可见参数（主要 11 + 高级 11）用 `--help` 查看。注意：22 个可见参数里**只有 8 个
运行期生效**；12 个构建期参数当前**未接线**（`--help` 里标「未接线」），改它们不会
改变 LUT，也不会改变转换结果；k_max/tac_max 只在 GUI「构建 LUT」对话框里生效。

退出码：0 全部成功 / 1 有文件失败 / 2 参数错误 / 3 目标 ICC 或 LUT 错误 / 4 没有可处理文件
"""
import argparse
import hashlib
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


def _md5_path(path):
    """文件 md5（ICC 指纹；与 LUT meta.json 里的 icc.md5 同口径）。"""
    h = hashlib.md5()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _find_lut_dir_by_icc(icc_path, root=ROOT):
    """在 <root>/luts/*/meta.json 里按 ICC md5 找已构建的 LUT 目录。"""
    md5 = _md5_path(icc_path)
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


def _default_text(meta):
    """argparse --help 里显示的真实默认值（生成的参数 default=None，不能靠 argparse 显示）。"""
    v = meta.get('default')
    t = meta.get('type')
    if t == 'bool':
        return '开' if v else '关'
    if t == 'list':
        return 'r%s σ%s' % (v[0], v[1])
    if t == 'int':
        return str(v)
    fmt = meta.get('gui', {}).get('fmt')
    try:
        return fmt.format(v) if fmt else str(v)
    except Exception:
        return str(v)


def _param_help(meta, key):
    """参数帮助文字：中英名 + 状态标注 + 默认值。

    注意：argparse 会对 help 字符串再做一次 % 格式化，默认值里的「93%」这类
    百分号必须转义成「%%」，否则 --help 会抛 ValueError。
    """
    help_txt = '%s / %s' % (meta.get('zh', key), meta.get('en', ''))
    status = config.param_status(meta)
    if status == config.STATUS_BUILDTIME_DIALOG:
        help_txt += '（构建期参数·仅在构建 LUT 时生效：GUI 对话框或 build_lut.py --tac/--kmax）'
    return ('%s（默认 %s）' % (help_txt, _default_text(meta))).replace('%', '%%')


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
    g.add_argument('--config', default=None,
                   help='JSON 参数文件（命令行优先；也可直接传 run_config.json）')
    g.add_argument('--dry-run', action='store_true',
                   help='只打印生效参数与目标：不转换、不创建输出目录、不写 run_config.json')
    g.add_argument('--quiet', action='store_true', help='少打印')
    g.add_argument('files', nargs='*', help='图片文件或文件夹（png/jpg/jpeg/tif/tiff/psd）')

    t = ap.add_argument_group('目标印刷条件')
    t.add_argument('--icc', default=None,
                   help='目标 CMYK profile（.icc）。发布版不内置 ICC：必须给 --icc 或 --lut-dir'
                        '（后者会从 LUT 的 meta.json 找回 ICC）；给了 --lut-dir 时本参数可选')
    t.add_argument('--lut-dir', default=None,
                   help='LUT 目录（含 lut_cyl_lo.npz / lut_cyl_hi.npz）。不给则按 --icc 自动找 luts/*')

    # 参数覆盖：直接由 config.PARAM_META 生成，避免两处维护
    for key, meta in config.PARAM_META.items():
        if meta.get('group') == 'hidden':
            continue
        cli = '--' + key.replace('_', '-')
        group = ap.add_argument_group(
            '主要设置' if meta.get('group') == 'main' else '高级设置')
        help_txt = _param_help(meta, key)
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
    try:
        cfg = config_from_args(args)
    except (ValueError, OSError) as e:
        print('[错误] 参数文件无效：%s' % e, file=sys.stderr)
        return 2

    warns = cfg.warnings()
    errs = cfg.errors()
    for m in errs:
        print(m, file=sys.stderr)
    for m in warns:
        print(m, file=sys.stderr)
    if errs:
        return 2

    core = _env()

    # ---- 目标 ICC / LUT（全部走错误码，不抛 traceback）----
    icc = os.path.abspath(args.icc) if args.icc else None
    lut_dir = os.path.abspath(args.lut_dir) if args.lut_dir else None
    meta = {}
    if icc and not os.path.isfile(icc):
        print('[错误] 目标 ICC 不存在：%s' % icc, file=sys.stderr)
        return 3
    if lut_dir:
        if not os.path.isdir(lut_dir):
            print('[错误] LUT 目录不存在：%s' % lut_dir, file=sys.stderr)
            return 3
        lo = os.path.join(lut_dir, 'lut_cyl_lo.npz')
        hi = os.path.join(lut_dir, 'lut_cyl_hi.npz')
        if not (os.path.isfile(lo) and os.path.isfile(hi)):
            print('[错误] LUT 目录缺文件（需要 lut_cyl_lo.npz + lut_cyl_hi.npz）：%s\n'
                  '先构建： python cli/build_lut.py --icc <你的.icc> --out %s'
                  % (lut_dir, lut_dir), file=sys.stderr)
            return 3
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
        import icc_tools
        icc = icc_tools.resolve_icc(meta.get('icc'),
                                    [ROOT, lut_dir, os.path.dirname(lut_dir),
                                     os.path.dirname(ROOT), os.getcwd()])
        if icc is None:
            print('[警告] LUT 记录的目标 ICC 找不到（meta 记录：%r）；请用 --icc 指定'
                  % ((meta.get('icc') or {}).get('path'),), file=sys.stderr)
    if not icc:
        print('[错误] 需要目标 ICC：用 --icc 指定，或 --lut-dir 指向由该 ICC 构建的 LUT 目录',
              file=sys.stderr)
        return 3

    # ---- --icc 与 --lut-dir 同时给：校验 md5，防止跨 ICC 误用 LUT ----
    if icc and lut_dir:
        want = _md5_path(icc)
        got = (meta.get('icc') or {}).get('md5')
        if got and got != want:
            print('[错误] --icc 与 --lut-dir 不是同一套：ICC md5=%s，LUT 记录的 md5=%s。\n'
                  'LUT 是按特定 ICC 算出的分色表，跨 ICC 复用会整体偏色；'
                  '请换用匹配的 LUT，或重新构建。' % (want, got), file=sys.stderr)
            return 3
        if not got:
            print('[警告] 该 LUT 的 meta.json 没有记录 ICC md5，跳过一致性校验',
                  file=sys.stderr)

    try:
        info = core.configure_target(icc_path=icc, lut_dir=lut_dir)
    except (FileNotFoundError, RuntimeError, OSError) as e:
        print('[错误] 目标设置失败：%s' % e, file=sys.stderr)
        return 3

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

    # 参数快照（可复现）：config 是对象（不是字符串），可直接喂回 --config
    snap = {
        'schema': 'k-boost-cmyk/run_config@2',
        'config': cfg.to_dict(),
        'lut_hash': cfg.lut_hash(),
        'target': {'icc': info['icc'], 'md5': info['jc_md5'],
                   'lut_dir': os.path.dirname(info['lut_lo']),
                   'ink_limits': ink},
        'files': [os.path.basename(f) for f in files],
        'prefix': args.prefix, 'prefix_hi': args.prefix_hi or args.prefix,
    }

    if args.dry_run:
        # dry-run 不落盘：不建目录、不写 run_config.json
        if not args.quiet:
            print('\n[dry-run] 生效参数（不会写入任何文件）：')
            print(cfg.to_json())
        print('[dry-run] %d 个文件；目标/LUT 校验通过；未创建输出目录、未写 run_config.json'
              % len(files))
        return 0

    outdir = os.path.abspath(args.out)
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, 'run_config.json'), 'w', encoding='utf-8') as fh:
        json.dump(snap, fh, ensure_ascii=False, indent=2)
    if not args.quiet:
        print('参数快照 : %s' % os.path.join(outdir, 'run_config.json'))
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
