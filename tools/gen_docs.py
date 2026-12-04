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
        out.append('共 **%d** 个可见参数：**运行期生效 %d 个**、'
                   '**构建期（在「构建 LUT」对话框生效）%d 个**、'
                   '**构建期但当前未接线 %d 个**。\n' % (
                       counts['total'], counts[config.STATUS_RUNTIME],
                       counts[config.STATUS_BUILDTIME_DIALOG],
                       counts[config.STATUS_BUILDTIME_UNWIRED]))
        out.append('> ⚠ 标注「构建期·未接线」的参数在当前版本**不会改变 LUT，也不会改变转换结果**'
                   '（GUI 里带 ⚠，CLI `--help` 有说明）。构建期参数要重建 LUT 才生效'
                   '（标 ⚠ 的未接线项即使重建也不生效）；运行期参数改完立即生效。\n')
    else:
        out.append('**%d** visible parameters: **%d effective at run time**, '
                   '**%d build-time via the Build-LUT dialog**, '
                   '**%d build-time but NOT wired**.\n' % (
                       counts['total'], counts[config.STATUS_RUNTIME],
                       counts[config.STATUS_BUILDTIME_DIALOG],
                       counts[config.STATUS_BUILDTIME_UNWIRED]))
        out.append('> ⚠ Parameters marked "build-time · not wired" do **not** change the LUT '
                   'or the conversion in this version (GUI shows ⚠, CLI `--help` says so). '
                   'Build-time parameters require rebuilding the LUT (unwired ones still have no '
                   'effect); runtime parameters apply immediately.\n')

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
