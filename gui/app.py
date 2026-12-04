# -*- coding: utf-8 -*-
"""k-boost-cmyk 图形界面（开源版）。

两栏布局：左（输入 + 目标 ICC/LUT + 主要设置 ③）／右（输出 ④ + 说明 ⑤ + 高级设置 ⑥ 折叠）。
本程序**不自带 LUT 与 ICC**：首次使用先选一个目标 CMYK profile 构建 LUT（约 12 分钟）。

参数分两类：8 个运行期参数改完立即生效；12 个构建期参数（TAC/K 上限在「构建 LUT」
对话框里填，平滑核 / ΔE 容差 / 木色 / 极浅灰 10 个按主面板当前值传给构建器）改完需
重建 LUT 才生效。旧的 hi_r_lo / hi_r_hi 已归入隐藏参数（当前 hi 算法不使用）。
"""
import os
import sys
import time
import copy
import queue
import threading

ROOT = (sys._MEIPASS if getattr(sys, 'frozen', False)
        else os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, 'scripts'))

# PyInstaller --windowed（exe）下 sys.stdout/stderr 为 None：先补空设备，
# 否则任何 print（例如 core.save_psd 的回退提示）都会抛 AttributeError，
# 把可恢复的 PSD 写入失败变成硬失败。旧版 app.py 有同样的保护。
if sys.stdout is None:
    sys.stdout = open(os.devnull, 'w', encoding='utf-8')
if sys.stderr is None:
    sys.stderr = open(os.devnull, 'w', encoding='utf-8')


def _lut_root():
    """LUT 存放目录。

    - 源码运行：仓库根下的 luts/
    - 打包成 exe：**exe 所在目录**下的 luts/（_MEIPASS 是临时解包目录，重启会丢）
    """
    if getattr(sys, 'frozen', False):
        return os.path.join(os.path.dirname(sys.executable), 'luts')
    return os.path.join(ROOT, 'luts')


import tkinter as tk
from tkinter import ttk, messagebox

import config
import core

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
    HAS_DND = True
except Exception:
    HAS_DND = False
    TkinterDnD = tk.Tk
    DND_FILES = None

APP_VERSION = '1.3.3'
LUT_ROOT = _lut_root()

cfg = config.BoostConfig()

BG = '#f7f8fa'
CARD = '#ffffff'
ACC = '#2d6cdf'
TXT = '#1f2328'
MUTED = '#6b7280'
GOOD = '#059669'
WARN = '#b45309'
ERR = '#dc2626'
LINE = '#e5e7eb'

F_TITLE = ('Microsoft YaHei UI', 14, 'bold')
F_H = ('Microsoft YaHei UI', 10, 'bold')
F_N = ('Microsoft YaHei UI', 9)
F_S = ('Microsoft YaHei UI', 8)
ROW_PY = 1
SC_H = 14


class Section(tk.Frame):
    """带标题的区块。"""

    def __init__(self, master, title, **kw):
        super().__init__(master, bg=BG, **kw)
        head = tk.Frame(self, bg=BG)
        head.pack(fill='x', pady=(3, 1))
        tk.Label(head, text=title, font=F_H, bg=BG, fg=TXT).pack(side='left')
        self.head = head
        tk.Frame(self, bg=LINE, height=1).pack(fill='x')
        self.body = tk.Frame(self, bg=CARD)
        self.body.pack(fill='both', expand=True, pady=(0, 2))


def _fmt(meta, val):
    f = meta.get('gui', {}).get('fmt', '{}')
    return f.format(val)


class App:
    def __init__(self, root):
        self.root = root
        self.files = []
        self.running = False
        self.building = False
        self.results = []
        self.icc_path = None
        self.lut_dir = None
        # 参数面板：控件引用（转换时禁用）+ 同步函数（恢复默认时刷新显示）
        self._param_widgets = []
        self._target_widgets = []
        self._syncers = []
        self._syncing = False
        self._closing = False

        root.title('提黑保色转 CMYK  v%s' % APP_VERSION)
        root.configure(bg=BG)
        screen_h = root.winfo_screenheight()
        normal_h = min(900, max(620, screen_h - 120))
        root.geometry('980x%d' % normal_h)
        root.minsize(960, min(760, max(560, screen_h - 160)))

        self._top()
        main = tk.Frame(root, bg=BG)
        main.pack(fill='both', expand=True, padx=8, pady=4)
        main.grid_columnconfigure(0, weight=5)
        main.grid_columnconfigure(1, weight=3)
        main.grid_columnconfigure(2, weight=0)   # ⑥ 高级设置栏（收起=竖条，展开=固定宽）
        main.grid_rowconfigure(0, weight=1)

        left = tk.Frame(main, bg=BG)
        left.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        right = tk.Frame(main, bg=BG)
        right.grid(row=0, column=1, sticky='nsew')
        adv_col = tk.Frame(main, bg=BG)
        adv_col.grid(row=0, column=2, sticky='ns', padx=(6, 0))

        self._sec_input(left)
        self._sec_target(left)
        self._sec_main(left)
        self._sec_output(right)
        self._sec_tips(right)
        self._bottom()
        self._sec_adv(adv_col)

        self._detect_lut()
        self._q = queue.Queue()
        self._pump()
        # 关窗统一走 _on_close：转换/构建进行中时拒绝关闭，避免留下半写产物
        self.root.protocol('WM_DELETE_WINDOW', self._on_close)
        self.log('就绪。首次使用：② 选择目标 ICC → 构建 LUT（约 12 分钟）。')

    # ---------------- 顶部 ----------------
    def _top(self):
        top = tk.Frame(self.root, bg=CARD)
        top.pack(fill='x')
        tk.Label(top, text='提黑保色转 CMYK', font=F_TITLE, bg=CARD, fg=TXT).pack(
            side='left', padx=12, pady=6)
        tk.Label(top, text='v%s' % APP_VERSION, font=F_S, bg=CARD, fg=MUTED).pack(side='left')
        try:
            import lut_backend
            _torch, _dev = lut_backend.pick_device()
            # 注意：pick_device() 返回 (torch, device)；装了 torch 但没有可用 GPU 时
            # device 为 None，仍走 numpy。只看 torch 会误报 GPU（C 报告 C06）。
            dev = 'GPU' if (_torch is not None and _dev is not None) else 'CPU'
            txt = '● ' + dev
        except Exception:
            dev, txt = 'CPU', '● CPU'
        tk.Label(top, text=txt, font=F_S, bg=CARD, fg=GOOD).pack(side='right', padx=12)
        tk.Frame(self.root, bg=LINE, height=1).pack(fill='x')

    # ---------------- ① 输入 ----------------
    def _sec_input(self, parent):
        s = Section(parent, '① 输入')
        s.pack(fill='x')
        box = tk.Frame(s.body, bg='#ffffff', highlightbackground=LINE, highlightthickness=1)
        box.pack(fill='x', padx=8, pady=ROW_PY + 1)
        # 4 行高的投放框（提示文字就在框里）
        self.in_text = tk.Text(box, height=4, font=F_N, bg='#ffffff', fg=TXT,
                               relief='flat', bd=0, wrap='word', padx=8, pady=6,
                               cursor='arrow', takefocus=0)
        self.in_text.pack(side='left', fill='both', expand=True)
        btns = tk.Frame(box, bg='#ffffff')
        btns.pack(side='right', fill='y', padx=(0, 8), pady=8)
        tk.Button(btns, text='浏览…', font=F_S, relief='flat', bg='#eef1f5', cursor='hand2',
                  padx=8, pady=2, command=self.pick_files).pack(fill='x', pady=(0, 5))
        tk.Button(btns, text='清空', font=F_S, relief='flat', bg='#eef1f5', cursor='hand2',
                  padx=8, pady=2, command=self.clear_files).pack(fill='x')
        self._show_files([])
        if HAS_DND:
            for w in (box, self.in_text):
                try:
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind('<<Drop>>', self.on_drop)
                except Exception:
                    pass

    def _show_files(self, files):
        """框内显示：空 → 拖放提示（灰）；有 → 文件列表（最多 3 个 + 省略）。"""
        if not files:
            txt = ('把文件或文件夹拖到这里\n'
                   '支持 JPG / TIF / PSD / PNG，也可点右侧「浏览…」选择')
            fg = MUTED
        else:
            names = [os.path.basename(f) for f in files]
            lines = ['已载入 %d 个文件：' % len(names)] + names[:3]
            if len(names) > 3:
                lines.append('… 还有 %d 个' % (len(names) - 3))
            txt = '\n'.join(lines)
            fg = TXT
        self.in_text.configure(state='normal', fg=fg)
        self.in_text.delete('1.0', 'end')
        self.in_text.insert('1.0', txt)
        self.in_text.configure(state='disabled')

    def on_drop(self, event):
        raw = self.root.tk.splitlist(event.data)
        self.files = core.collect_files(list(raw))
        self._show_files(self.files)

    def pick_files(self):
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(
            title='选择图片（可多选）',
            filetypes=[('图片', '*.jpg *.jpeg *.png *.tif *.tiff *.psd'), ('全部', '*.*')])
        if paths:
            self.files = core.collect_files(list(paths))
            self._show_files(self.files)

    def clear_files(self):
        self.files = []
        self._show_files([])

    # ---------------- ② 目标 ICC 与 LUT ----------------
    def _sec_target(self, parent):
        s = Section(parent, '② 目标 ICC 与 LUT')
        s.pack(fill='x', pady=(5, 0))
        r = tk.Frame(s.body, bg=CARD)
        r.pack(fill='x', padx=8, pady=ROW_PY)
        self.icc_entry = tk.Entry(r, font=F_N, relief='solid', bd=1)
        self.icc_entry.pack(side='left', fill='x', expand=True)
        self.icc_entry.insert(0, '（未选择 —— 点右侧按钮）')
        self.icc_btn = tk.Button(r, text='选择…', font=F_S, relief='flat', bg='#eef1f5',
                                 cursor='hand2', padx=6, command=self.pick_icc)
        self.icc_btn.pack(side='left', padx=(4, 0))
        r2 = tk.Frame(s.body, bg=CARD)
        r2.pack(fill='x', padx=8, pady=(0, 4))
        tk.Label(r2, text='LUT', font=F_N, bg=CARD, fg=TXT, width=3, anchor='w').pack(side='left')
        self.lut_label = tk.Label(r2, text='○ 未构建', font=F_S, bg=CARD, fg=WARN)
        self.lut_label.pack(side='left')
        self.build_btn = tk.Button(r2, text='构建…', font=F_S, relief='flat', bg='#eef1f5',
                                   cursor='hand2', padx=6, command=self.start_build)
        self.build_btn.pack(side='left', padx=6)
        self._target_widgets += [self.icc_entry, self.icc_btn, self.build_btn]

    def pick_icc(self):
        from tkinter import filedialog
        p = filedialog.askopenfilename(
            title='选择目标 CMYK profile',
            filetypes=[('ICC profile', '*.icc *.icm'), ('全部', '*.*')])
        if p:
            self.icc_path = p
            self.icc_entry.delete(0, 'end')
            self.icc_entry.insert(0, p)
            self._detect_lut()

    def _detect_lut(self):
        """按 ICC 找已构建的 LUT；未选 ICC 时，若 luts/ 里只有一个 LUT 就自动选它。"""
        self.lut_dir = None
        meta = {}
        # 未指定 ICC 且 luts/ 里恰好一个构建结果 → 自动选用（exe 首次运行体验）
        if not self.icc_path and os.path.isdir(LUT_ROOT):
            cands = sorted(d for d in os.listdir(LUT_ROOT)
                           if os.path.isfile(os.path.join(LUT_ROOT, d, 'meta.json')))
            if len(cands) == 1:
                try:
                    import json
                    with open(os.path.join(LUT_ROOT, cands[0], 'meta.json'), encoding='utf-8') as fh:
                        m = json.load(fh)
                    icc = m.get('icc', {}).get('path')
                    self.lut_dir, meta = os.path.join(LUT_ROOT, cands[0]), m
                    if icc and os.path.isfile(icc):
                        self.icc_path = icc
                        self.icc_entry.delete(0, 'end')
                        self.icc_entry.insert(0, icc)
                    else:
                        self.lut_dir = None   # ICC 已不在，仍需用户重新指定
                except Exception:
                    self.lut_dir = None
        if self.icc_path:
            try:
                import hashlib
                h = hashlib.md5()
                with open(self.icc_path, 'rb') as fh:
                    for c in iter(lambda: fh.read(1 << 20), b''):
                        h.update(c)
                md5 = h.hexdigest()
                if os.path.isdir(LUT_ROOT):
                    for name in sorted(os.listdir(LUT_ROOT)):
                        mp = os.path.join(LUT_ROOT, name, 'meta.json')
                        if not os.path.isfile(mp):
                            continue
                        import json
                        with open(mp, encoding='utf-8') as fh:
                            m = json.load(fh)
                        if m.get('icc', {}).get('md5') == md5:
                            self.lut_dir, meta = os.path.join(LUT_ROOT, name), m
                            break
            except Exception:
                self.lut_dir = None
        if self.lut_dir:
            ink = meta.get('ink_limits') or {}
            if ink:
                txt = '● 已就绪 · %s · TAC %.0f%% / K %.0f%%' % (
                    os.path.basename(self.lut_dir), ink.get('tac_pct', 0), ink.get('k_max_pct', 0))
            else:
                txt = '● 已就绪 · %s（旧版 LUT，未记录油墨上限）' % os.path.basename(self.lut_dir)
            self.lut_label.configure(text=txt, fg=GOOD)
        else:
            self.lut_label.configure(text='○ 未构建 —— 点「构建…」（约 12 分钟）', fg=WARN)

    # ---------------- ③ 主要设置 / ⑥ 高级设置 ----------------
    def _on_check(self, key, var):
        if self._syncing:
            return
        setattr(cfg, key, bool(var.get()))

    def _ctrl(self, parent, key, compact=False):
        meta = config.PARAM_META[key]
        mark = ''
        fg = TXT
        lbl_w = 11 if compact else 14          # 标签字符宽
        slider_len = 120 if compact else 180   # 单滑块长度
        sub_len = 50 if compact else 70        # 双滑块每条长度
        ent_w = 5 if compact else 6            # 数值输入框宽
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill='x', padx=8, pady=ROW_PY)
        w = meta.get('gui', {}).get('widget', 'slider')
        if w == 'check':
            var = tk.BooleanVar(value=getattr(cfg, key))
            cb = tk.Checkbutton(row, text='%s  %s%s' % (meta['zh'], meta['en'], mark), variable=var,
                                font=F_N, bg=CARD, fg=fg, anchor='w', activebackground=CARD,
                                selectcolor=CARD, command=lambda: self._on_check(key, var))
            cb.pack(side='left')
            self._param_widgets.append(cb)
            self._syncers.append(lambda k=key, v=var: v.set(bool(getattr(cfg, k))))
        elif w == 'combo':
            labels = meta.get('gui', {}).get('labels', {})
            vals = list(labels.keys()) if labels else meta.get('enum', [])
            var = tk.StringVar(value=labels.get(getattr(cfg, key), str(getattr(cfg, key))))
            cb = ttk.Combobox(row, values=[labels[v] for v in vals], textvariable=var,
                              width=14 if compact else 22, state='readonly', font=F_S)
            cb.pack(side='left')
            tk.Label(row, text=meta['zh'] + mark, font=F_N, bg=CARD, fg=fg, width=lbl_w,
                     anchor='w').pack(side='left', padx=(0, 6))
            self._param_widgets.append(cb)
            self._syncers.append(
                lambda k=key, v=var, l=labels: v.set(l.get(getattr(cfg, k), str(getattr(cfg, k)))))
        elif w == 'slider2':
            tk.Label(row, text=meta['zh'] + mark, font=F_N, bg=CARD, fg=fg, width=lbl_w,
                     anchor='w').pack(side='left')
            subs = []
            rng = meta.get('range', [[0, 1], [0, 1]])
            steps = meta.get('gui', {}).get('step', [1, 0.1])
            fmts = meta.get('gui', {}).get('fmt', ['{}', '{}'])
            for j in range(2):
                sv = tk.DoubleVar(value=float(getattr(cfg, key)[j]))
                sc = tk.Scale(row, from_=rng[j][0], to=rng[j][1], resolution=steps[j],
                              orient='horizontal', variable=sv, length=sub_len,
                              showvalue=False, bg='#20a4c0', highlightthickness=0, bd=0,
                              troughcolor='#dcf0f7', sliderlength=11, width=SC_H,
                              activebackground='#14879e', fg=TXT)
                sc.pack(side='left', padx=(0, 2))
                lb = tk.Label(row, text=fmts[j].format(sv.get()), font=F_S, bg=CARD,
                              fg=MUTED, width=5)
                lb.pack(side='left', padx=(0, 6))
                subs.append((sv, lb, j))
                self._param_widgets.append(sc)

            def on2(*_a, _k=key, _subs=subs, _fmts=fmts):
                if not self._syncing:
                    setattr(cfg, _k, [float(s[0].get()) for s in _subs])
                for s in _subs:
                    s[1].configure(text=_fmts[s[2]].format(s[0].get()))
            for sv, _, _ in subs:
                sv.trace_add('write', on2)

            def sync2(_k=key, _subs=subs):
                vals = list(getattr(cfg, _k))
                for s, _lb, j in _subs:
                    s.set(float(vals[j]))
            self._syncers.append(sync2)
        else:
            rng = meta.get('range', [0, 1])
            step = meta.get('gui', {}).get('step', 0.01)
            val = float(getattr(cfg, key))
            sv = tk.DoubleVar(value=val)
            tk.Label(row, text=meta['zh'] + mark, font=F_N, bg=CARD, fg=fg, width=lbl_w,
                     anchor='w').pack(side='left')
            sc = tk.Scale(row, from_=rng[0], to=rng[1], resolution=step,
                          orient='horizontal', variable=sv, length=slider_len,
                          showvalue=False, bg='#20a4c0', highlightthickness=0, bd=0,
                          troughcolor='#dcf0f7', sliderlength=11, width=SC_H,
                          activebackground='#14879e', fg=TXT)
            sc.pack(side='left', padx=(0, 4))
            ent = tk.Entry(row, font=F_N, width=ent_w, justify='right', relief='solid', bd=1)
            ent.insert(0, _fmt(meta, val))
            ent.pack(side='left')
            self._param_widgets += [sc, ent]

            def apply_entry(*_a, _k=key, _e=ent, _v=sv, _m=meta):
                if self._syncing:
                    return
                try:
                    v = float(_e.get().strip())
                except ValueError:
                    return
                _v.set(v)
                setattr(cfg, _k, v)
            ent.bind('<Return>', apply_entry)
            ent.bind('<FocusOut>', apply_entry)

            def on_slider(*_a, _k=key, _e=ent, _v=sv, _m=meta):
                if not self._syncing:
                    setattr(cfg, _k, float(_v.get()))
                _e.delete(0, 'end')
                _e.insert(0, _fmt(_m, _v.get()))
            sv.trace_add('write', on_slider)

            def sync1(_k=key, _v=sv, _e=ent, _m=meta):
                val = float(getattr(cfg, _k))
                _v.set(val)
                _e.delete(0, 'end')
                _e.insert(0, _fmt(_m, val))
            self._syncers.append(sync1)
        hb = tk.Button(row, text='?', font=F_S, relief='flat', bg='#eef1f5', cursor='hand2',
                       padx=3, command=lambda k=key: self.show_help(k))
        hb.pack(side='left', padx=(4, 0))
        self._param_widgets.append(hb)

    def _refresh_from_cfg(self):
        """把 cfg 的真实值刷到所有控件上（恢复默认/载入配置后用）。"""
        self._syncing = True
        try:
            for fn in self._syncers:
                try:
                    fn()
                except Exception:
                    pass
        finally:
            self._syncing = False

    def _set_widgets_state(self, widgets, enabled):
        for w in widgets:
            try:
                if isinstance(w, ttk.Combobox):
                    w.configure(state='readonly' if enabled else 'disabled')
                else:
                    w.configure(state='normal' if enabled else 'disabled')
            except Exception:
                pass

    def _lock_ui(self, locked):
        """转换/构建期间锁住参数与目标控件，避免「跑一半改参数」。"""
        self._set_widgets_state(self._param_widgets, not locked)
        self._set_widgets_state(self._target_widgets, not locked)

    def show_help(self, key):
        meta = config.PARAM_META[key]
        win = tk.Toplevel(self.root)
        win.title(meta['zh'])
        win.configure(bg=CARD)
        win.geometry('520x460')
        t = tk.Text(win, wrap='word', font=F_N, bg=CARD, relief='flat', padx=12, pady=10)
        t.pack(fill='both', expand=True)
        t.insert('1.0', '%s / %s\n\n状态：%s\n\n%s\n\n%s\n' % (
            meta['zh'], meta['en'], config.param_status_text(meta, zh=True),
            meta.get('physics_zh', ''), meta.get('physics_en', '')))
        t.configure(state='disabled')

    def _sec_main(self, parent):
        s = Section(parent, '③ 主要设置')
        s.pack(fill='both', expand=True, pady=(5, 0))
        tk.Label(s.body, text='构建期参数（平滑核 / ΔE 容差 / 木色 / 极浅灰）在「构建 LUT」时按面板值生效',
                 font=F_S, bg=CARD, fg=MUTED, anchor='w', wraplength=520,
                 justify='left').pack(fill='x', padx=9, pady=(3, 1))
        for k in [k for k, m in config.PARAM_META.items() if m['group'] == 'main']:
            self._ctrl(s.body, k)

    # ⑥ 高级设置：右侧独立一栏。收起时是一根竖条；展开时窗口向右扩展（宽度 + ADV_W）。
    ADV_W = 360          # 展开时的栏宽
    ADV_STRIP_W = 30     # 收起时的竖条宽

    def _sec_adv(self, parent):
        root = self.root
        base_w = 980

        def expand_width():
            return min(root.winfo_screenwidth() - 80, base_w + self.ADV_W)

        # —— 收起态：一根竖条（竖排文字）——
        strip = tk.Frame(parent, bg=CARD, width=self.ADV_STRIP_W)
        strip.pack_propagate(False)
        self._adv_strip = strip
        tk.Button(strip, text='高\n级\n设\n置', font=F_S, relief='flat', bg=CARD, fg=ACC,
                  cursor='hand2', width=2, padx=0, pady=0, command=lambda: toggle()
                  ).pack(fill='both', expand=True)

        # —— 展开态：整栏 ——
        panel = tk.Frame(parent, bg=BG, width=self.ADV_W)

        def toggle():
            if panel.winfo_ismapped():
                panel.pack_forget()
                strip.pack(fill='y', expand=True)
                root.geometry('%dx%d' % (base_w, root.winfo_height()))
            else:
                strip.pack_forget()
                panel.pack(fill='both', expand=True)
                root.geometry('%dx%d' % (expand_width(), root.winfo_height()))

        box = Section(panel, '⑥ 高级设置')
        box.pack(fill='both', expand=True)
        self._adv_panel = panel

        def reset():
            cfg.reset_to_default()
            self._refresh_from_cfg()
            messagebox.showinfo(
                '已恢复',
                '所有参数已恢复为默认值并刷新界面。\n\n'
                '注意：构建期参数（平滑核 / ΔE 容差 / 木色 / 极浅灰）恢复默认后需重新构建 LUT；\n'
                'K 上限 / TAC 上限请在「构建 LUT」对话框里设置。')
        tk.Button(box.head, text='收起 ▶', font=F_S, relief='flat', bg=BG, fg=ACC,
                  cursor='hand2', command=lambda: toggle()).pack(side='right')
        tk.Button(box.head, text='恢复默认', font=F_S, relief='flat', bg=BG, fg=MUTED,
                  cursor='hand2', command=reset).pack(side='right', padx=(0, 6))
        tk.Label(box.body, text='构建期参数在「构建 LUT」时按面板值生效',
                 font=F_S, bg=CARD, fg=MUTED, anchor='w', wraplength=self.ADV_W - 30,
                 justify='left').pack(fill='x', padx=8, pady=(3, 1))
        keys = [k for k, m in config.PARAM_META.items() if m['group'] == 'advanced']
        for k in keys:
            self._ctrl(box.body, k, compact=True)

        strip.pack(fill='y', expand=True)      # 默认收起

    # ---------------- ④ 输出 / ⑤ 说明 ----------------
    def _sec_output(self, parent):
        s = Section(parent, '④ 输出')
        s.pack(fill='x')
        r = tk.Frame(s.body, bg=CARD)
        r.pack(fill='x', padx=8, pady=ROW_PY)
        tk.Label(r, text='输出目录', font=F_N, bg=CARD, fg=TXT, width=8, anchor='w').pack(side='left')
        self.out_entry = tk.Entry(r, font=F_N, relief='solid', bd=1)
        self.out_entry.insert(0, os.path.join(os.path.expanduser('~'), 'Desktop', 'CMYK输出'))
        self.out_entry.pack(side='left', fill='x', expand=True)
        tk.Button(r, text='浏览…', font=F_S, relief='flat', bg='#eef1f5', cursor='hand2',
                  padx=6, command=self.pick_out).pack(side='left', padx=(4, 0))
        for lbl, attr, default in (('低饱和前缀', 'prefix_entry', 'CMYK_'),
                                   ('高饱和前缀', 'prefix_hi_entry', 'HI_')):
            r = tk.Frame(s.body, bg=CARD)
            r.pack(fill='x', padx=8, pady=ROW_PY)
            tk.Label(r, text=lbl, font=F_N, bg=CARD, fg=TXT, width=8, anchor='w').pack(side='left')
            e = tk.Entry(r, font=F_N, relief='solid', bd=1)
            e.insert(0, default)
            e.pack(side='left', fill='x', expand=True)
            setattr(self, attr, e)

    def pick_out(self):
        from tkinter import filedialog
        d = filedialog.askdirectory(title='选择输出目录')
        if d:
            self.out_entry.delete(0, 'end')
            self.out_entry.insert(0, d)

    def _sec_tips(self, parent):
        s = Section(parent, '⑤ 说明')
        s.pack(fill='both', expand=True, pady=(5, 0))
        tips = [
            '· 程序不自带 ICC/LUT：先选目标 profile 构建一次 LUT，之后可复用。',
            '· LUT 构建约 12 分钟（lo 8 分钟 + hi 4 分钟）。',
            '· TAC 上限 / K 上限在「构建…」对话框里设置（③/⑥ 里的 k_max/tac_max 不会传给构建器）。',
            '· 平滑核 / ΔE 容差 / 木色 / 极浅灰是构建期参数：改完点「构建 LUT」才生效（转换不受影响）。',
            '· 运行期参数（提亮/噪点/抖动/台阶软化/V 判据/分流/平滑开关等）改完立即生效。',
            '· 开始转换后会锁定参数与目标控件，避免同一批文件用不同参数。',
            '· 「恢复默认」会同时刷新界面显示；参数旁的「?」可查看中英物理意义。',
            '· 平台：目前仅 Windows x64（lcms2 为 Windows DLL）。',
        ]
        for t in tips:
            tk.Label(s.body, text=t, font=F_S, bg=CARD, fg=MUTED, wraplength=250,
                     justify='left', anchor='w').pack(fill='x', padx=9, pady=1)

    # ---------------- 底部 ----------------
    def _bottom(self):
        bottom = tk.Frame(self.root, bg=BG)
        bottom.pack(fill='x', padx=8, pady=(0, 6))
        bar = tk.Frame(bottom, bg=BG)
        bar.pack(fill='x')
        self.start_btn = tk.Button(bar, text='开始转换', font=F_H, bg=ACC, fg='white',
                                   relief='flat', cursor='hand2', padx=16, pady=4,
                                   command=self.start_convert)
        self.start_btn.pack(side='left')
        self.prog = ttk.Progressbar(bar, length=260, mode='determinate')
        self.prog.pack(side='left', padx=10)
        self.status = tk.Label(bar, text='', font=F_S, bg=BG, fg=MUTED)
        self.status.pack(side='left')
        tk.Button(bar, text='打开输出目录', font=F_S, relief='flat', bg='#eef1f5',
                  cursor='hand2', padx=8, pady=3,
                  command=self.open_out).pack(side='right')
        self.log_box = tk.Text(bottom, height=4, font=F_S, bg='#ffffff',
                               relief='solid', bd=1)
        self.log_box.pack(fill='x', pady=(4, 0))
        self.log_box.configure(state='disabled')

    # ---------------- 线程安全 UI 调度 ----------------
    def ui(self, fn):
        """把要在主线程执行的闭包排进队列（工作线程只调这个）。"""
        self._q.put(fn)

    def _pump(self):
        try:
            while True:
                fn = self._q.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        self.root.after(120, self._pump)

    def log(self, msg):
        def _do():
            self.log_box.configure(state='normal')
            self.log_box.insert('end', '[%s] %s\n' % (time.strftime('%H:%M:%S'), msg))
            self.log_box.see('end')
            self.log_box.configure(state='disabled')
        self.ui(_do)

    def open_out(self):
        d = self.out_entry.get().strip()
        if d and os.path.isdir(d):
            os.startfile(d)
        else:
            messagebox.showinfo('提示', '输出目录还不存在')

    # ---------------- LUT 构建 ----------------
    def start_build(self):
        if self.building or self.running:
            return
        if not self.icc_path:
            messagebox.showwarning('先选 ICC', '请先点 ② 里的「选择…」选一个目标 CMYK profile')
            return
        try:
            import icc_tools
            ok, msgs = icc_tools.validate(self.icc_path)
        except Exception as e:
            messagebox.showerror('ICC 校验失败', repr(e))
            return
        if not ok:
            messagebox.showerror('ICC 校验失败', '\n'.join(msgs))
            return
        info = icc_tools.describe(self.icc_path)
        rec_tac, rec_kmax, reason = icc_tools.recommend_ink_limits(info['desc'])
        dlg = tk.Toplevel(self.root)
        dlg.title('构建 LUT')
        dlg.configure(bg=CARD)
        dlg.geometry('520x300')
        # 模态：防止同时开多个构建对话框、各起一个线程写同一个目录
        dlg.transient(self.root)
        dlg.grab_set()
        dlg.protocol('WM_DELETE_WINDOW', dlg.destroy)
        tk.Label(dlg, text=info['desc'] or os.path.basename(self.icc_path), font=F_H,
                 bg=CARD, fg=TXT).pack(anchor='w', padx=14, pady=(12, 2))
        tk.Label(dlg, text='md5 %s' % info['md5'], font=F_S, bg=CARD, fg=MUTED).pack(anchor='w', padx=14)
        tk.Label(dlg, text='推荐依据：%s' % reason, font=F_S, bg=CARD, fg=MUTED,
                 wraplength=480, justify='left').pack(anchor='w', padx=14, pady=(6, 2))
        fr = tk.Frame(dlg, bg=CARD)
        fr.pack(fill='x', padx=14, pady=8)
        tk.Label(fr, text='TAC 上限 %', font=F_N, bg=CARD, fg=TXT).pack(side='left')
        tac_e = tk.Entry(fr, width=6, relief='solid', bd=1)
        tac_e.insert(0, str(int(rec_tac)))
        tac_e.pack(side='left', padx=(4, 14))
        tk.Label(fr, text='K 上限 %', font=F_N, bg=CARD, fg=TXT).pack(side='left')
        kmax_e = tk.Entry(fr, width=6, relief='solid', bd=1)
        kmax_e.insert(0, str(int(rec_kmax)))
        kmax_e.pack(side='left', padx=(4, 0))
        tk.Label(dlg, text='构建约 12 分钟（lo 8 分钟 + hi 4 分钟），期间可继续干别的。',
                 font=F_S, bg=CARD, fg=MUTED).pack(anchor='w', padx=14)
        bf = tk.Frame(dlg, bg=CARD)
        bf.pack(fill='x', padx=14, pady=10)
        name = (info['desc'] or os.path.basename(self.icc_path)).replace(' ', '_')
        name = ''.join(ch for ch in name if ch.isalnum() or ch in '_-')[:40]
        out_dir = os.path.join(LUT_ROOT, name or 'custom')

        def go():
            # 再查一次：防止对话框打开期间另一处已开始构建/转换
            if self.building or self.running:
                dlg.destroy()
                messagebox.showwarning('正在运行', '已有构建/转换在跑，等它完成再试。')
                return
            try:
                tac = float(tac_e.get())
                kmax = float(kmax_e.get())
            except ValueError:
                messagebox.showerror('数值无效', 'TAC / K 要填数字（百分数，如 330 / 93）')
                return
            dlg.grab_release()
            dlg.destroy()
            self._build_async(out_dir, tac, kmax)
        tk.Button(bf, text='开始构建', font=F_H, bg=ACC, fg='white', relief='flat',
                  cursor='hand2', padx=14, pady=4, command=go).pack(side='left')
        tk.Button(bf, text='取消', font=F_N, relief='flat', bg='#eef1f5', cursor='hand2',
                  padx=10, pady=4, command=dlg.destroy).pack(side='left', padx=8)

    def _build_async(self, out_dir, tac, kmax):
        self.building = True
        icc_path = self.icc_path          # 线程内用快照，避免用户中途改 ICC
        self._lock_ui(True)
        self.build_btn.configure(state='disabled')
        self.prog.configure(mode='indeterminate')
        self.prog.start(12)
        self.log('开始构建 LUT：TAC %.0f%% / K %.0f%% → %s' % (tac, kmax, out_dir))

        def work():
            import io
            import contextlib
            import build_lut

            class _W(io.TextIOBase):
                def write(self, s):
                    s = s.strip()
                    if s:
                        self.log(s)
                    return len(s)

            try:
                with contextlib.redirect_stdout(_W()):
                    build_lut.build(icc_path, out_dir, 'both',
                                    verbose=True, tac=tac, kmax=kmax,
                                    cfg=copy.deepcopy(cfg))
                self.ui(lambda: self._build_done(out_dir, None))
            except Exception as e:
                self.ui(lambda: self._build_done(out_dir, e))
        threading.Thread(target=work, daemon=True).start()

    def _build_done(self, out_dir, err):
        self.building = False
        self._lock_ui(False)
        self.build_btn.configure(state='normal')
        self.prog.stop()
        self.prog.configure(mode='determinate', value=0)
        if err:
            self.log('构建失败：%r' % err)
            messagebox.showerror('构建失败', repr(err))
        else:
            self.log('LUT 构建完成：%s' % out_dir)
            self._detect_lut()
            messagebox.showinfo('完成', 'LUT 已就绪：\n%s' % out_dir)

    # ---------------- 转换 ----------------
    def start_convert(self):
        if self.running or self.building:
            return
        if not self.files:
            messagebox.showwarning('没有输入', '先选要转换的图片')
            return
        outdir = self.out_entry.get().strip()
        if not outdir:
            messagebox.showwarning('没有输出目录', '请指定输出目录')
            return
        if not self.lut_dir:
            messagebox.showwarning('LUT 未就绪', '先构建 LUT（或选择已构建过的 ICC）')
            return
        # 参数快照：worker 只读这份副本，用户在转换中拖滑块也不会影响本批结果
        snapshot = copy.deepcopy(cfg)
        errs = snapshot.errors()
        if errs:
            messagebox.showerror('参数错误', '\n'.join(errs))
            return
        warns = snapshot.warnings()
        for w in warns:
            self.log(w)

        try:
            core.configure_target(icc_path=self.icc_path, lut_dir=self.lut_dir)
        except Exception as e:
            messagebox.showerror('目标设置失败', repr(e))
            return
        os.makedirs(outdir, exist_ok=True)
        prefix = self.prefix_entry.get().strip()
        prefix_hi = self.prefix_hi_entry.get().strip() or prefix

        # 参数快照（可复现）：config 是对象（不是字符串），可直接喂回 --config
        import json
        try:
            with open(os.path.join(outdir, 'run_config.json'), 'w', encoding='utf-8') as fh:
                json.dump({
                    'schema': 'k-boost-cmyk/run_config@2',
                    'config': snapshot.to_dict(),
                    'lut_hash': snapshot.lut_hash(),
                    'target': {'icc': self.icc_path, 'lut_dir': self.lut_dir},
                    'files': [os.path.basename(f) for f in self.files],
                    'prefix': prefix, 'prefix_hi': prefix_hi,
                }, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass

        self.running = True
        self.start_btn.configure(state='disabled', text='转换中…')
        self._lock_ui(True)          # 转换期间锁住参数与目标控件
        self.prog.configure(mode='determinate', value=0, maximum=len(self.files))
        n = len(self.files)
        self.log('开始转换 %d 个文件 → %s' % (n, outdir))

        def prog(done, total, name):
            def _do():
                self.prog.configure(value=done, maximum=total)
                self.status.configure(text='%d / %d · %s' % (done, total, name))
            self.ui(_do)

        def work():
            try:
                res = core.process_files_parallel(
                    list(self.files), outdir, prefix, prefix_hi=prefix_hi,
                    low_sat_ratio=snapshot.split_threshold, cfg=snapshot, progress=prog)
                self.ui(lambda: self._convert_done(res, None))
            except Exception as e:
                self.ui(lambda: self._convert_done([], e))
        threading.Thread(target=work, daemon=True).start()

    def _convert_done(self, res, err):
        self.running = False
        self._lock_ui(False)
        self.start_btn.configure(state='normal', text='开始转换')
        if err:
            self.log('转换失败：%r' % err)
            messagebox.showerror('转换失败', repr(err))
            return
        ok = sum(1 for r in res if r.get('ok'))
        for r in res:
            if r.get('ok'):
                self.log('✓ %s → %s  [%s, ΔE %.2f]' % (
                    os.path.basename(str(r['file'])), os.path.basename(r['out']),
                    'hi' if r.get('use_hi') else 'lo', r['de_mean']))
            else:
                self.log('✗ %s 失败：%s' % (os.path.basename(str(r.get('file'))), r.get('err')))
        self.status.configure(text='完成：成功 %d / %d' % (ok, len(res)))
        if ok == len(res):
            messagebox.showinfo('完成', '全部 %d 个文件转换完成' % ok)

    def _on_close(self):
        """关窗：转换/构建进行中拒绝关闭，避免线程被直接杀死、留下半写产物。"""
        if self.running or self.building:
            messagebox.showwarning(
                '正在运行',
                '转换 / LUT 构建还在进行，直接关窗会中断并可能留下不完整文件。\n'
                '请等它完成后再关闭。')
            return
        self._closing = True
        self.root.destroy()


def main():
    root = TkinterDnD.Tk() if HAS_DND else tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
