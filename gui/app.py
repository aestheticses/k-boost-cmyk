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


APP_DIR = (os.path.dirname(sys.executable) if getattr(sys, 'frozen', False) else ROOT)


def _icc_roots():
    """解析 LUT meta 里 ICC 路径时的搜索根（exe 目录、仓库根、luts/、cwd）。"""
    return [APP_DIR, os.path.dirname(APP_DIR), LUT_ROOT, ROOT, os.getcwd()]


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

APP_VERSION = '1.3.7'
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
        head.pack(fill='x', pady=(2, 0))
        tk.Label(head, text=title, font=F_H, bg=BG, fg=TXT).pack(side='left')
        self.head = head
        tk.Frame(self, bg=LINE, height=1).pack(fill='x')
        self.body = tk.Frame(self, bg=CARD)
        self.body.pack(fill='both', expand=True, pady=(0, 1))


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
        root.geometry('1180x%d' % normal_h)
        root.minsize(1100, min(760, max(560, screen_h - 160)))

        self._top()
        main = tk.Frame(root, bg=BG)
        main.pack(fill='both', expand=True, padx=8, pady=4)
        main.grid_columnconfigure(0, weight=4)   # ① 输入 + ② 目标 ICC
        main.grid_columnconfigure(1, weight=3)   # ③ 主要设置 + ⑤ 说明
        main.grid_columnconfigure(2, weight=3)   # ④ 输出 + ⑥ 高级设置
        main.grid_rowconfigure(0, weight=1)

        col_in = tk.Frame(main, bg=BG)
        col_in.grid(row=0, column=0, sticky='nsew', padx=(0, 6))
        col_main = tk.Frame(main, bg=BG)
        col_main.grid(row=0, column=1, sticky='nsew', padx=(0, 6))
        col_out = tk.Frame(main, bg=BG)
        col_out.grid(row=0, column=2, sticky='nsew')

        self._sec_input(col_in)
        self._sec_target(col_in)
        self._sec_main(col_main)
        self._sec_tips(col_main)
        self._sec_output(col_out)
        self._sec_adv(col_out)
        self._bottom()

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
        s.pack(fill='both', expand=True)
        box = tk.Frame(s.body, bg='#ffffff', highlightbackground=LINE, highlightthickness=1)
        box.pack(fill='both', expand=True, padx=8, pady=(ROW_PY + 1, 4))
        # 文件列表：Listbox + 滚动条（只读、可滚动；文件多了也不会超出框）
        self.file_list = tk.Listbox(box, font=F_N, bg='#ffffff', fg=TXT, relief='flat', bd=0,
                                    highlightthickness=0, activestyle='none',
                                    selectmode='browse', exportselection=False, height=10)
        self.file_list.pack(side='left', fill='both', expand=True, padx=(6, 0), pady=4)
        sb = tk.Scrollbar(box, orient='vertical', command=self.file_list.yview)
        sb.pack(side='right', fill='y', padx=(0, 4), pady=4)
        self.file_list.configure(yscrollcommand=sb.set)
        btns = tk.Frame(box, bg='#ffffff')
        btns.pack(side='right', fill='y', padx=(0, 6), pady=8)
        tk.Button(btns, text='浏览…', font=F_S, relief='flat', bg='#eef1f5', cursor='hand2',
                  padx=8, pady=2, command=self.pick_files).pack(fill='x', pady=(0, 5))
        tk.Button(btns, text='清空', font=F_S, relief='flat', bg='#eef1f5', cursor='hand2',
                  padx=8, pady=2, command=self.clear_files).pack(fill='x')
        self._show_files([])
        if HAS_DND:
            for w in (box, self.file_list):
                try:
                    w.drop_target_register(DND_FILES)
                    w.dnd_bind('<<Drop>>', self.on_drop)
                except Exception:
                    pass

    def _show_files(self, files):
        """清空列表后重填：空 → 灰色提示；有 → 每行一个文件名（滚动查看）。"""
        lb = self.file_list
        lb.delete(0, 'end')
        if not files:
            lb.insert('end', '把文件或文件夹拖到这里（可多次拖入，会累加）')
            lb.insert('end', '支持 JPG / TIF / PSD / PNG，也可点右侧「浏览…」')
            lb.itemconfig(0, fg=MUTED)
            lb.itemconfig(1, fg=MUTED)
            return
        lb.configure(fg=TXT)
        for f in files:
            lb.insert('end', os.path.basename(f))

    def _add_files(self, paths):
        """追加文件（去重，按绝对路径）；多次拖入/浏览不会清掉上一批。"""
        new = core.collect_files(list(paths))
        if not new:
            return
        seen = {os.path.normcase(os.path.abspath(f)) for f in self.files}
        for f in new:
            k = os.path.normcase(os.path.abspath(f))
            if k not in seen:
                self.files.append(f)
                seen.add(k)
        self._show_files(self.files)

    def on_drop(self, event):
        raw = self.root.tk.splitlist(event.data)
        self._add_files(raw)

    def pick_files(self):
        from tkinter import filedialog
        paths = filedialog.askopenfilenames(
            title='选择图片（可多选；再次选择会累加，不覆盖）',
            filetypes=[('图片', '*.jpg *.jpeg *.png *.tif *.tiff *.psd'), ('全部', '*.*')])
        if paths:
            self._add_files(paths)

    def clear_files(self):
        self.files = []
        self._show_files([])

    # ---------------- ② 目标 ICC 与 LUT ----------------
    def _sec_target(self, parent):
        s = Section(parent, '② 目标 ICC 与 LUT')
        s.pack(fill='x', pady=(3, 0))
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
                    import icc_tools
                    icc = icc_tools.resolve_icc(m.get('icc'), _icc_roots())
                    self.lut_dir, meta = os.path.join(LUT_ROOT, cands[0]), m
                    if icc:
                        self.icc_path = icc
                        self.icc_entry.delete(0, 'end')
                        self.icc_entry.insert(0, icc)
                    else:
                        self.lut_dir = None   # ICC 确实找不到，仍需用户重新指定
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
        row.pack(fill='x', padx=8, pady=0)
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
        s.pack(fill='both', expand=True, pady=(3, 0))
        tk.Label(s.body, text='构建期参数（平滑核 / ΔE 容差 / 木色 / 极浅灰）在「构建 LUT」时按面板值生效',
                 font=F_S, bg=CARD, fg=MUTED, anchor='w', wraplength=420,
                 justify='left').pack(fill='x', padx=9, pady=(2, 0))
        for k in [k for k, m in config.PARAM_META.items() if m['group'] == 'main']:
            self._ctrl(s.body, k)

    # ⑥ 高级设置：放在第三栏「输出」下方，折叠面板（展开/收起不改变窗口尺寸）
    def _sec_adv(self, parent):
        box = Section(parent, '⑥ 高级设置')
        box.pack(fill='x', pady=(4, 0))
        body = box.body
        body.pack_forget()
        self._adv_body = body

        def toggle():
            if body.winfo_ismapped():
                body.pack_forget()
                self._adv_btn.configure(text='展开 ▾')
            else:
                body.pack(fill='x')
                self._adv_btn.configure(text='收起 ▴')

        def reset():
            cfg.reset_to_default()
            self._refresh_from_cfg()
            messagebox.showinfo(
                '已恢复',
                '所有参数已恢复为默认值并刷新界面。\n\n'
                '注意：构建期参数（平滑核 / ΔE 容差 / 木色 / 极浅灰）恢复默认后需重新构建 LUT；\n'
                'K 上限 / TAC 上限请在「构建 LUT」对话框里设置。')
        tk.Button(box.head, text='恢复默认', font=F_S, relief='flat', bg=BG, fg=MUTED,
                  cursor='hand2', command=reset).pack(side='right', padx=(0, 6))
        self._adv_btn = tk.Button(box.head, text='展开 ▾', font=F_S, relief='flat', bg=BG,
                                  fg=ACC, cursor='hand2', command=toggle)
        self._adv_btn.pack(side='right')
        tk.Label(body, text='构建期参数在「构建 LUT」时按面板值生效',
                 font=F_S, bg=CARD, fg=MUTED, anchor='w', wraplength=320,
                 justify='left').pack(fill='x', padx=8, pady=(2, 0))
        keys = [k for k, m in config.PARAM_META.items() if m['group'] == 'advanced']
        for k in keys:
            self._ctrl(body, k, compact=True)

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
        s.pack(fill='both', expand=True, pady=(3, 0))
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
        self.prog.configure(mode='determinate', maximum=100, value=0)
        self.log('开始构建 LUT：TAC %.0f%% / K %.0f%% → %s' % (tac, kmax, out_dir))
        try:
            import build_lut as _bl
            _bl._stage('gui build_async enter out=%s' % out_dir)
        except Exception:
            pass

        def _build_progress(frac, stage):
            """真实进度：build_lut 每推进一步回调（0~1 + 阶段名）。"""
            def _do():
                if not self.building:
                    return
                pct = int(round(frac * 100))
                self.prog.configure(mode='determinate', maximum=100, value=pct)
                self.status.configure(text='构建 LUT：%s  %d%%' % (stage, pct))
            self.ui(_do)

        def work():
            import io
            import contextlib
            import build_lut

            _app = self   # 注意：_W.write 里的 self 是 _W 实例，日志必须走 App 实例

            class _W(io.TextIOBase):
                def write(self, s):
                    s = s.strip()
                    if s:
                        _app.log(s)
                    return len(s)

            try:
                build_lut._stage('gui worker enter')
                with contextlib.redirect_stdout(_W()):
                    build_lut.build(icc_path, out_dir, 'both',
                                    verbose=True, tac=tac, kmax=kmax,
                                    cfg=copy.deepcopy(cfg),
                                    progress=_build_progress)
                build_lut._stage('gui worker done')
                self.ui(lambda: self._build_done(out_dir, None))
            except Exception as e:
                try:
                    build_lut._stage('gui worker ERROR %r' % (e,))
                except Exception:
                    pass
                self.ui(lambda: self._build_done(out_dir, e))
        threading.Thread(target=work, daemon=True).start()

    def _build_done(self, out_dir, err):
        self.building = False
        self._lock_ui(False)
        self.build_btn.configure(state='normal')
        self.prog.configure(value=0)
        self.status.configure(text='')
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


def run_selftest():
    """--selftest：无 GUI 自检流程（报告写到 %TEMP%/kboost_selftest_report.txt）。"""
    import selftest
    return selftest.run()


if __name__ == '__main__':
    if '--convert' in sys.argv:
        import headless
        sys.exit(headless.main())
    if '--selftest' in sys.argv:
        sys.exit(run_selftest())
    main()
