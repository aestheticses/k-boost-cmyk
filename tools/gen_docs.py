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
    total = sum(1 for m in config.PARAM_META.values() if m.get('group') in ('main', 'advanced'))
    n_main = sum(1 for m in config.PARAM_META.values() if m.get('group') == 'main')
    n_adv = sum(1 for m in config.PARAM_META.values() if m.get('group') == 'advanced')
    if zh:
        out.append('共 **%d** 个可调参数：主要设置 **%d** 项、高级设置 **%d** 项。\n' % (total, n_main, n_adv))
        out.append('> 参数用 `?` 按钮可看到完整物理意义；改「影响 LUT」的参数后需要重建 LUT。\n')
    else:
        out.append('**%d** adjustable parameters: **%d** main, **%d** advanced.\n' % (total, n_main, n_adv))
        out.append('> Click the `?` button for the full rationale; parameters that affect the LUT '
                   'require rebuilding it.\n')

    for group, title in (('main', '主要设置' if zh else 'Main settings'),
                         ('advanced', '高级设置' if zh else 'Advanced settings')):
        out.append('\n## %s\n' % title)
        out.append('| %s | key | %s | %s | %s |' % (
            '参数' if zh else 'Parameter', '默认' if zh else 'Default',
            '范围' if zh else 'Range', '说明' if zh else 'Notes'))
        out.append('|---|---|---|---|---|')
        for key, m in config.PARAM_META.items():
            if m.get('group') != group:
                continue
            name = m.get('zh') if zh else m.get('en')
            phys = (m.get('physics_zh') if zh else m.get('physics_en')) or ''
            phys = phys.replace('\n', '<br>').replace('|', '\\|')
            out.append('| **%s** | `%s` | %s | %s | %s |' % (
                name, key, fmt_default(m), fmt_range(m), phys))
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
