# -*- coding: utf-8 -*-
"""从 config.PARAM_META 自动生成参数文档（docs/switches.zh.md / switches.en.md）。

改参数文案只需要改 config.py，然后重跑本脚本。
"""
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402

DOCS = os.path.join(ROOT, 'docs')


def fmt_default(meta):
    v = meta.get('default')
    t = meta.get('type')
    if t == 'bool':
        return '开' if v else '关'
    if t == 'list':
        return 'r%s σ%s' % (v[0], v[1])
    if t == 'int':
        labels = meta.get('gui', {}).get('labels', {})
        return labels.get(v, str(v))
    fmt = meta.get('gui', {}).get('fmt', '{}')
    try:
        return fmt.format(v)
    except Exception:
        return str(v)


def fmt_range(meta):
    rng = meta.get('range')
    if not rng:
        return '—'
    if meta.get('type') == 'list':
        return 'r%s~%s / σ%s~%s' % (rng[0][0], rng[0][1], rng[1][0], rng[1][1])
    fmt = meta.get('gui', {}).get('fmt', '{}')
    try:
        return '%s ~ %s' % (fmt.format(rng[0]), fmt.format(rng[1]))
    except Exception:
        return '%s ~ %s' % (rng[0], rng[1])


def gen(lang):
    zh = (lang == 'zh')
    out = []
    out.append('# 参数说明（%s）\n' % ('中文' if zh else 'English'))
    counts = config.visible_param_counts()
    if zh:
        out.append('共 **%d** 个可见参数：**运行期生效 %d 个**；**构建期 %d 个**'
                   '（TAC/K 上限在「构建 LUT」对话框里填、共 %d 个；平滑核 / ΔE 容差 / 木色 / 极浅灰 '
                   '%d 个按主面板当前值传给构建器，v1.3.2 起已接线）；'
                   '**旧 hi 算法参数 %d 个**（当前爬山算法不使用）。\n' % (
                       counts['total'], counts[config.STATUS_RUNTIME],
                       counts[config.STATUS_BUILDTIME_DIALOG] + counts[config.STATUS_BUILDTIME_CONNECTED],
                       counts[config.STATUS_BUILDTIME_DIALOG],
                       counts[config.STATUS_BUILDTIME_CONNECTED],
                       counts[config.STATUS_BUILDTIME_UNWIRED]))
        out.append('> 构建期参数（含已接线的 10 个）要**重建 LUT 才生效**；运行期参数改完立即生效。'
                   '⚠ 只标在 `hi_r_lo` / `hi_r_hi` 上——它们是旧 hi 算法（r 自适应 K 提升）的参数，'
                   '现 hi 爬山算法不使用，保留字段仅为兼容旧 run_config。\n')
    else:
        out.append('**%d** visible parameters: **%d effective at run time**; **%d build-time** '
                   '(%d TAC/K limits set in the Build-LUT dialog; %d smoothing-kernel / '
                   'ΔE-tolerance / wood / light-grey parameters passed from the main panel, '
                   'wired since v1.3.2); **%d legacy hi-algorithm parameters** '
                   '(unused by the current hill-climb hi path).\n' % (
                       counts['total'], counts[config.STATUS_RUNTIME],
                       counts[config.STATUS_BUILDTIME_DIALOG] + counts[config.STATUS_BUILDTIME_CONNECTED],
                       counts[config.STATUS_BUILDTIME_DIALOG],
                       counts[config.STATUS_BUILDTIME_CONNECTED],
                       counts[config.STATUS_BUILDTIME_UNWIRED]))
        out.append('> Build-time parameters (including the 10 wired ones) only take effect after '
                   '**rebuilding the LUT**; runtime parameters apply immediately. ⚠ marks only '
                   '`hi_r_lo` / `hi_r_hi` — legacy hi-algorithm (r-adaptive K boost) parameters '
                   'that the current hill-climb hi path does not use; kept for old run_config '
                   'compatibility.\n')

    for group, title in (('main', '主要设置' if zh else 'Main settings'),
                         ('advanced', '高级设置' if zh else 'Advanced settings')):
        out.append('\n## %s\n' % title)
        out.append('| %s | key | %s | %s | %s | %s |' % (
            '参数' if zh else 'Parameter', '默认' if zh else 'Default',
            '范围' if zh else 'Range', '状态' if zh else 'Status',
            '说明' if zh else 'Notes'))
        out.append('|---|---|---|---|---|---|')
        for key, m in config.PARAM_META.items():
            if m.get('group') != group:
                continue
            name = m.get('zh') if zh else m.get('en')
            phys = (m.get('physics_zh') if zh else m.get('physics_en')) or ''
            phys = phys.replace('\n', '<br>').replace('|', '\\|')
            status = config.param_status_text(m, zh=zh)
            out.append('| **%s** | `%s` | %s | %s | %s | %s |' % (
                name, key, fmt_default(m), fmt_range(m), status, phys))
    out.append('')
    return '\n'.join(out)


def main():
    os.makedirs(DOCS, exist_ok=True)
    for lang, name in (('zh', 'switches.zh.md'), ('en', 'switches.en.md')):
        p = os.path.join(DOCS, name)
        io.open(p, 'w', encoding='utf-8', newline='\n').write(gen(lang))
        print('wrote', p, os.path.getsize(p), 'bytes')


if __name__ == '__main__':
    main()
