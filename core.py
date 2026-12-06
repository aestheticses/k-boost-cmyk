# -*- coding: utf-8 -*-
"""提黑保色转 CMYK —— 独立程序核心

输出侧完全不启动 Photoshop：JPG 直接存，透明 PSD 由内置写入器 psdwrite.py 写。
唯一可能用到 PS 的是「CMYK 模式 PSD 的拼合读取」（更准；失败回退 psd-tools + 警告）。

读图（PNG/JPG/JPEG/TIF/PSD）→ 自动判断透明 → 颜色处理（RGB 提亮 + 增黑，柱坐标 LUT）
→ 有透明输出 CMYK+透明 PSD；无透明输出 CMYK JPG。
16bit 源图：PSD 由 psdread 按 depth 处理；灰度 TIFF/PNG（I;16 等）按 /257 归一化；
彩色 16bit TIFF 由 Pillow 降位后进 8bit 管线。EXIF Orientation 会先转正。

并行策略（自动）：
- 线程池，8 线程（numpy/lcms 的 C 函数释放 GIL，无进程启动开销）
- 小文件（≤30MP）并行；大文件（>30MP）串行（内存峰值控制）
- 文件数 <2 或内存预算不足时自动降并发
"""
import os, sys, threading, hashlib, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, 'scripts'))
import numpy as np
from PIL import Image, ImageOps
Image.MAX_IMAGE_PIXELS = None


# ---- 个人版 GPU exe 支持（v1.3.1-gpu）----
# 发布版 exe 不打包 torch（torch + CUDA 约 4.36 GB）。个人版用同一个瘦 exe（~40 MB），
# 运行时借用**本机 Python** 的 torch：PyInstaller 打进来的 Python 与构建机同版本（3.12），
# torch 的 C 扩展 ABI 匹配，CUDA DLL 从 torch\\lib 挂进进程。找不到外部 torch 时
# 静默回退纯 CPU，行为与发布版完全一致（发布版也是这么跑的）。
def _inject_external_torch():
    """frozen 时尝试从本机 site-packages 加载 torch；返回找到的路径或 None。"""
    if not getattr(sys, 'frozen', False) or 'torch' in sys.modules:
        return None
    # 发布版（packaging/pyinstaller.spec）把 no_gpu_probe.txt 打进包 → 严格纯 CPU：
    # 即使本机装了匹配版本的 torch 也不加载，保证发布版行为可预测。
    # 自用 GPU 版（packaging/pyinstaller_gpu.spec）不含该标记，才走下面的探测。
    try:
        if os.path.isfile(os.path.join(getattr(sys, '_MEIPASS', ''), 'no_gpu_probe.txt')):
            return None
    except Exception:
        pass
    try:
        import torch  # noqa: F401
        return 'bundled'
    except Exception:
        pass
    cands = []
    env = os.environ.get('KBOOST_TORCH_SITE')
    if env:
        cands.append(env)
    up = os.environ.get('USERPROFILE') or os.path.expanduser('~')
    dsh = os.path.join(up, '.dsh', 'dsh-runtimes')
    if os.path.isdir(dsh):
        try:
            for name in sorted(os.listdir(dsh)):
                cands.append(os.path.join(dsh, name, 'dependencies', 'python',
                                          'Lib', 'site-packages'))
        except Exception:
            pass
    for base in (os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Python'),
                 os.environ.get('PROGRAMFILES', ''), 'C:\\'):
        if not base or not os.path.isdir(base):
            continue
        try:
            for name in sorted(os.listdir(base)):
                if name.lower().startswith('python3'):
                    cands.append(os.path.join(base, name, 'Lib', 'site-packages'))
        except Exception:
            pass
    for sp in cands:
        try:
            if not os.path.isfile(os.path.join(sp, 'torch', '__init__.py')):
                continue
            lib = os.path.join(sp, 'torch', 'lib')
            if os.path.isdir(lib):
                os.environ['PATH'] = lib + os.pathsep + os.environ.get('PATH', '')
                try:
                    os.add_dll_directory(lib)
                except Exception:
                    pass
            if sp not in sys.path:
                sys.path.append(sp)
            import torch  # noqa: F401
            return sp
        except Exception:
            continue
    return None


_TORCH_SITE = _inject_external_torch()
if getattr(sys, 'frozen', False):
    # 自检日志：个人版 exe 启动时会写一行，用来确认到底加载了哪个 torch / 哪个 device
    try:
        try:
            import torch as _t
            _dev, _detail = 'cpu', ''
            if _t.cuda.is_available():
                try:
                    # 真初始化一次 CUDA（只看 is_available() 不能证明 cuBLAS/cuDNN 能加载）
                    _x = _t.zeros(8, device='cuda')
                    _s = (_x + 2).sum().item()
                    _dev = 'cuda'
                    _detail = ' [%s ok sum=%s]' % (_t.cuda.get_device_name(0), _s)
                except Exception as _ce:
                    _dev = 'cuda-avail-init-failed'
                    _detail = ' [%r]' % (_ce,)
            _msg = 'frozen=1 site=%r torch=%s device=%s%s' % (
                _TORCH_SITE, _t.__version__, _dev, _detail)
        except Exception as _e:
            _note = ''
            try:
                if os.path.isfile(os.path.join(getattr(sys, '_MEIPASS', ''),
                                               'no_gpu_probe.txt')):
                    _note = ' gpu_probe=disabled(release build)'
            except Exception:
                pass
            _msg = 'frozen=1 site=%r torch import failed: %r%s' % (_TORCH_SITE, _e, _note)
        with open(os.path.join(tempfile.gettempdir(), 'kboost_gpu_probe.txt'),
                  'a', encoding='utf-8') as _fh:
            _fh.write(_msg + '\n')
    except Exception:
        pass


from lcms16 import (LCMS, TYPE_CMYK16, TYPE_LAB16, lab16_to_float, float_to_cmyk16)
from kboost import KBooster, SRGB_PATH
import pipeline as bf
import lut_cmyk

try:                                  # 8×8 Bayer 矩阵/相位是 kboost 的常量；上游改名时用内置兜底
    from kboost import BAYER8 as _BAYER8, BAYER_PHASE as _BAYER_PHASE
except Exception:
    _BAYER8 = np.array([
        [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
        [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
        [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
        [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]], np.float64)
    _BAYER_PHASE = (0, 16, 32, 48)
# 有序抖动阈值表（0..1，等价随机取整）：按通道相位各一张，只算一次。
# 四通道用不同相位（与 kboost.quantize_dither 一致），避免 C/M/Y/K 同时进/退。
_BAYER_FRAC8_ALL = np.stack([
    (((np.asarray(_BAYER8, np.float64) + ph) % 64) + 0.5) / 64.0
    for ph in _BAYER_PHASE[:4]])


JC = os.path.join(HERE, 'scripts', 'JapanColor2001Coated.icc')
_JICC_CACHE = {'data': None, 'md5': None}


def jicc():
    """目标 ICC 的字节内容（**懒加载**）。

    发布版不内置 ICC：import 时不能读文件，否则 exe 一启动就 FileNotFoundError。
    第一次真正用到时才读；找不到给出可操作的错误提示。
    """
    if _JICC_CACHE['data'] is None:
        if not os.path.isfile(JC):
            raise RuntimeError(
                '未找到目标 ICC：%s\n'
                '· 用 --icc 指定目标 profile（命令行 / GUI 都能选）；\n'
                '· 或先构建 LUT： python cli/build_lut.py --icc <你的.icc> --out luts/<名字>'
                % JC)
        with open(JC, 'rb') as _fh:
            _JICC_CACHE['data'] = _fh.read()
        _JICC_CACHE['md5'] = hashlib.md5(_JICC_CACHE['data']).hexdigest()
    return _JICC_CACHE['data']


def jicc_md5():
    """目标 ICC 的 md5（懒加载）。"""
    jicc()
    return _JICC_CACHE['md5']


def _atomic_write_bytes(path, data):
    """线程/进程安全的落盘：唯一临时名 + os.replace（避免并发写同一 .tmp）。

    v1.3.1 修竞态：旧实现在 8 线程首批并发时会用固定 `<path>.tmp` 或直接
    truncate 同一目标文件，另一个线程可能读到被截断的 profile。
    """
    d = os.path.dirname(path) or '.'
    fd, tmp = tempfile.mkstemp(prefix='.tmp_', dir=d)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(data)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise


def _cmyk_lab_full(cmyk, icc_bytes, scale=255.0):
    """CMYK 全量 → Lab（A2B），用**源图自己的 ICC**；失败返回 None（回退 RGB 路径）。

    cmyk: 0..255（8bit 源，默认）或 0..65535（16bit 源，scale=65535.0）的 CMYK。
    为什么快：现状 `CMYK→RGB(8bit)→Lab` 要走两次 lcms（14MP 实测 1.61s + 0.87s = 2.48s），
    直接 A2B 只要 0.89s，**每张省 1.6s（64%）**。精度上两条路差 0.28–0.31 ΔE（8bit RGB 量化）。

    KBooster 按「线程 + 源 ICC」缓存（建实例要解析 557KB profile + 建 4 个 transform，约 0.4s）。
    """
    try:
        lc, kbc = _tls()
        if not icc_bytes:
            kb = _get_kb(None)
        else:
            key = hashlib.md5(icc_bytes).hexdigest()[:12]
            sig = 'lab2:' + key
            kb = kbc.get(sig)
            if kb is None:
                p = os.path.join(tempfile.gettempdir(), '_cmyk_src_%s.icc' % key)
                if not os.path.exists(p):
                    _atomic_write_bytes(p, icc_bytes)   # 唯一临时名 + 原子替换（并发安全）
                kb = KBooster(lc, SRGB_PATH, p)   # dst 换成源 profile → t_dst2lab 就是「源CMYK→Lab」
                kbc[sig] = kb
        c = np.asarray(cmyk, np.float32).reshape(-1, 4) * np.float32(1.0 / float(scale))
        return kb._cmyk2lab(c)
    except Exception:
        return None
LUT_PATH = os.path.join(HERE, 'scripts', 'lut_cyl_lo.npz')        # 低饱和路径（柱坐标，v5.13）
LUT_PATH_HI = os.path.join(HERE, 'scripts', 'lut_cyl_hi.npz')     # 高饱和路径（柱坐标，v5.13）
# 旧均匀网格 LUT（保留回退：环境变量 KBOOST_LUT_UNIFORM=1 时启用）
LUT_PATH_UNIFORM = os.path.join(HERE, 'scripts', 'lut_lab_to_cmyk_129_nocurve.npz')
LUT_PATH_HI_UNIFORM = os.path.join(HERE, 'scripts', 'lut_lab_to_cmyk_129_nocurve_hi.npz')
if os.environ.get('KBOOST_LUT_UNIFORM', '') not in ('', '0', 'false', 'False'):
    LUT_PATH, LUT_PATH_HI = LUT_PATH_UNIFORM, LUT_PATH_HI_UNIFORM
EXTS = ('.png', '.jpg', '.jpeg', '.tif', '.tiff', '.psd')
SMALL_PX = 30_000_000     # 并行阈值；>30MP 单张走串行（内存峰值控制）
MAX_WORKERS = 8           # 线程数上限（对应 i5-12600KF 的 10 物理核）
MEM_BUDGET = 12_000_000_000   # 并行内存预算（字节）：估算峰值超了就自动降并发

# 单张峰值实测（v1.3.1：6MP RGB 端到端、进程峰值增量，见 _review/B-core-flow.md B5）：
#   开发路径（torch 可用：LUT/台阶软化走 GPU）≈ 170 B/px；
#   发布 exe（spec 排除 torch/cv2：numpy LUT + Pillow 软化）≈ 360 B/px。
# 旧值 55 B/px 低估 3~6.5 倍——8 线程 24MP 只估 10.6GB，实际 30~70GB，会 OOM。
_PEAK_BYTES_GPU = 170
_PEAK_BYTES_CPU = 360
_HAS_TORCH = None


def _has_torch():
    """torch 是否可用（只查 spec、不 import，决定内存估算档位）。"""
    global _HAS_TORCH
    if _HAS_TORCH is None:
        try:
            import importlib.util
            _HAS_TORCH = importlib.util.find_spec('torch') is not None
        except Exception:
            _HAS_TORCH = False
    return _HAS_TORCH


def peak_bytes_per_px():
    """并行内存估算用的字节/像素（开发 GPU 路径 / 发布纯 CPU 路径两档）。"""
    return _PEAK_BYTES_GPU if _has_torch() else _PEAK_BYTES_CPU

# ---- 纯 K / 单色保护（v5.1，仅 CMYK 源）----
# 判据 v = max(0.93-K,0)·max(C-0.02,0)·max(M-0.02,0)·max(Y-0.02,0)
#   v=0 ⇔ K≥93% 或 min(C,M,Y)≤2%
#   v < PROTECT_V → 原样保留原 CMYK（纯K线稿 / 单色高饱和 / K已足）
#   过渡带 PROTECT_V ~ PROTECT_V+PK_BAND 用 smoothstep，避免硬边
PURE_K_PROTECT = True
PROTECT_V = 0.01      # v 低于此：完全保护（原样保留原 CMYK）
PK_BAND = 0.004       # 过渡带宽：PROTECT_V ~ PROTECT_V+PK_BAND 之间 smoothstep 过渡

# CMYK 源是否重分色。恢复 True 之前的直通后改为 False：Lab/LUT 照做，靠上面的判据保护
NOT_RESEPARATE_CMYK = False

# ---- 分流判据（v5.13）：彩色面积占比 ----
# colored = mean(C* > COLOR_C_THR)；colored > SPLIT_THRESHOLD → 高饱和图（走彩度优先 hi LUT）。
# 物理意义：C*≈5 是「肉眼勉强能辨出颜色」的门槛，colored 就是"图上有颜色的面积占比"。
# 为什么换掉 v5.6 的 v 判据：v 要求「四色同时高 + K 不足」，对暗调彩图（B2A 给的 K 已高）
# 和单通道饱和（CMY 不全高）会系统性判成"低饱和"——实测 22 张有标签样本旧判据错 10 张、
# 新判据 22/22 全对。而且新判据只看源 Lab，与 ICC/LUT 无关，也省掉一次 B2A（~30ms）。
COLOR_C_THR = 5.0          # 彩度门槛（Lab C*）
SPLIT_THRESHOLD = 0.475    # 彩色面积占比阈值：> 0.475 → 高饱和（hi）；零错区间 0.272~0.677
LOW_SAT_RATIO = SPLIT_THRESHOLD   # 兼容旧名（旧代码/界面按「低饱和度阈值」称呼）

# ---- E 方案（v5.4）：同族 CMYK 源不再走图级分流 ----
# 分流（ratio→lo/hi LUT）本质是「没有原 K 时，用图级统计猜该提多少黑」。
# 同族 CMYK 源手里有原 K，这个猜测就多余了，而且必然更差：
# 一图两况（上半该提、下半已足）时任何图级阈值都会错一半——fdsgdgfdfg 实测
# 上半 K 65.4%、下半 76.6%，按图级 K 均值 71% 一刀切 % 两个方向都错。
# E 方案 = 固定 lo LUT（强增黑） + 逐像素「K 不倒退」判据。
# 前提是「同族」：源 ICC 与目标 Japan 的 A2B 一致时，保留原 CMYK 数字颜色不变；
# 异族（SWOP 与 Japan 差 4.48）保留就会跨 profile 变色，所以只能走原分流路线。
E_ENABLE = True
E_ICC_FAMILY_TOL = 1.0    # 源 ICC 与目标 Japan 的 A2B 中位差 < 此值 → 同族
E_K_REGRESS_BAND = 0.02   # 「K 不倒退」过渡带宽：LUT 把 K 降超过此值即完全保留原像素
# 保险丝：混合后回读 ΔE，超此值的像素回退原分色。同族下回退 ΔE≈0，
# 代价极小（实测 p3 回退 4.44% → K 只从 50.0 降到 49.2，ΔE>1.5 归零）。
E_DE_FUSE = 1.5

# 高色域风险 R2 部分色域压缩（v5.2 默认关闭）
# 关的理由（实测，见 SKILL §4.2）：Cc = Cmax + (C-Cmax)*k 恒 > Cmax，压完仍在色域外，
# 下游 B2A 照旧软压缩——等于在软压缩之上再压一遍，净效果是降饱和 + ΔE 变大。
# 恢复只需改 True（k=0.5 写死在下面）。
R2_ENABLE = False

# ---- RGB 源提亮方式（v5.7）----
# True  = 在 RGB 域做：三通道加同一个平滑鼓包（低亮度最大、L*>=40 归零），幅度沿用原 PCHIP 曲线。
#         保饱和度更好：#011c4b 的 HSV 饱和度从 −29% 收到 −19%，色相完全不变。
# False = 回退旧的 Lab 曲线（只改 L*、a/b 不动，等价于「加白」，会降饱和度）。
RGB_ADD_CURVE = True

# ---- 噪点（v5.9）----
# 0.003 = ±0.3%（8bit 约 ±0.77 码值）。作用是在 16bit 域预抖动，打散 LUT 分色的量化色带。
# 覆盖范围：除 E 方案（同族 CMYK，直接用源 A2B 的 Lab）外，**所有分支**都加：
#   - RGB 源：8bit → 16bit → 加噪 → A2B
#   - CMYK 源·异族/无ICC：B2A 转 RGB → 8bit → 16bit → 加噪 → A2B
# v5.9 之前噪点加在 8bit 域后又被 round 回 8bit，噪声被量化吃掉大半（实测无效）。
NOISE_LEVEL = 0.003
# CMYK 源·异族的噪点改在 **Lab 域**直接微扰（±0.3）：不走 RGB 往返。
# 实测 p78 走 RGB 往返会让 TAC 从 177 涨到 202（8bit 量化丢精度），Lab 域则 K/TAC 不变、ΔE 仅 +0.001。
NOISE_LAB = 0.3

# ---- 台阶软化（Step Softening，v5.13y）----
# 8bit 源图的量化台阶（1 级 = 257/65535）在 10~20 像素尺度上表现为细台阶。
# 做法：8bit→16bit 分频（高斯低通，半径=长边/200+10，sigma=半径/3），
#       高频做软阈值（±192 = 0.75 个 8bit 级），再重建 → 台阶摊成斜坡。
# 只在 RGB 源生效（lo/hi 两条分流路径都做；CMYK 源走源 ICC 的 A2B，没有 8bit 台阶）。
# GPU 优先（torch conv2d）；CPU 回退用降采样做低通（缩小 4 倍再上采样）。
STEP_SOFTEN_ENABLE = os.environ.get('KBOOST_STEP_SOFTEN', '1') not in ('0', 'false', 'False')
STEP_SOFTEN_DEAD = 192


def _u8_to_u16(rgb8):
    """uint8 RGB → uint16（0..65535，值为 257 的整数倍）。只升位不量化。"""
    return (rgb8.astype(np.float32) * 257.0).round().astype(np.uint16)


def _clip_u16(f):
    """float 数组 → uint16（裁到 0..65535 并取整）。"""
    return np.clip(f, 0.0, 65535.0).round().astype(np.uint16)


def _step_soften(rgb8, dead=STEP_SOFTEN_DEAD):
    """台阶软化：8bit → 16bit 分频软阈值 → **uint16**（v1.3.8 起不降位）。

    v1.3.1：三条路径统一改为「先降采样 4× 做低通，再上采样回原尺寸」。
    台阶软化只关心低频成分（软阈值 ±0.75 码），4× 降采样无损：
    实测 12.8MP 与全分辨率卷积相比，差 >1 码值的像素占 0.0010%。
      · GPU 全分辨率卷积 2.38s → 降采样 0.33s（7.3×）
      · CPU（exe，无 torch/cv2）Pillow 回退 1.32s，比全分辨率快
    同时修 v1.3.0 的一个 bug：原 Pillow 回退把 float32 图交给
    ImageFilter.GaussianBlur（只接受 L/RGB 8bit），抛 ValueError 被 except 吞掉，
    在 exe（纯 CPU）里台阶软化从未生效（实测输出==输入）。现在改为
    先转 8bit 'L' 模式做低通，再回 16bit 域做软阈值与重建。

    v1.3.8：返回 uint16（0..65535 斜坡），不再 round 回 8bit——下游在 16bit 域继续
    加噪点/提亮，只在最终抖动之后做一次 8bit 量化。
    """
    H, W = rgb8.shape[:2]
    R = int(round(max(H, W) / 200.0 + 10))
    S = R / 3.0
    if R < 2 or H < 8 or W < 8:
        return _u8_to_u16(rgb8)
    SC = 4
    h, w = max(2, H // SC), max(2, W // SC)
    Rs = max(1, int(round(R / SC)))
    Ss = max(0.6, S / SC)
    # ---- GPU（torch；有 CUDA 用 CUDA，没有则用 CPU 的 conv2d，仍比 Pillow 快）----
    try:
        # KBOOST_NO_GPU=1：跳过 torch 路径，强制走下面的 numpy 回退。
        # 发布版 exe 是严格纯 CPU（没有 torch），这个开关让源码侧能逐位复现 exe 结果。
        if os.environ.get('KBOOST_NO_GPU', '') not in ('', '0', 'false', 'False'):
            raise ImportError('KBOOST_NO_GPU=1')
        import torch
        import torch.nn.functional as _F
        dev = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        t = torch.from_numpy(rgb8.astype(np.float32) * 257.0).to(dev).permute(2, 0, 1).unsqueeze(0)
        small = _F.interpolate(t, size=(h, w), mode='area')
        x = torch.arange(-Rs, Rs + 1, dtype=torch.float32, device=dev)
        kk = torch.exp(-x * x / (2 * Ss * Ss))
        kk = kk / kk.sum()
        kx = kk.view(1, 1, 1, -1).expand(3, 1, 1, -1)
        ky = kk.view(1, 1, -1, 1).expand(3, 1, -1, 1)
        tp = _F.pad(small, (Rs, Rs, Rs, Rs), mode='reflect')
        low_s = _F.conv2d(_F.conv2d(tp, ky, groups=3), kx, groups=3)
        low = _F.interpolate(low_s, size=(H, W), mode='bilinear', align_corners=False)
        high = t - low
        high = torch.sign(high) * torch.clamp(torch.abs(high) - dead, min=0.0)
        out = torch.clamp(low + high, 0, 65535)
        o = np.clip(np.round(out.squeeze(0).permute(1, 2, 0).cpu().numpy()), 0, 65535)
        return o.astype(np.uint16)
    except Exception:
        pass
    # ---- CPU 回退：numpy 降采样低通（exe 里既没 torch 也没 cv2 时靠这条）----
    # 注意：低通结果**必须留在 float32**。若先量化成 8bit 再乘 257，high = 16bit - low
    # 就只剩 257 的整数倍，软阈值 dead=192 恒触发 → 输出变成「每像素平移 ±0.75 码」，
    # 而不是保留高频（v1.3.1 首版 Pillow 方案就踩了这个，实测 changed 86.4% 全是平移）。
    try:
        img16 = rgb8.astype(np.float32) * 257.0
        hs, ws = (H // SC) * SC, (W // SC) * SC
        # 平均池化降采样（4×），float32
        small = img16[:hs, :ws].reshape(hs // SC, SC, ws // SC, SC, 3).mean(axis=(1, 3))
        # 小图上的可分离高斯（半径 Rs、sigma Ss），逐轴一维卷积
        xx = np.arange(-Rs, Rs + 1, dtype=np.float32)
        kk = np.exp(-xx * xx / (2.0 * Ss * Ss))
        kk /= kk.sum()
        sh, sw = small.shape[:2]
        pd = np.pad(small, ((Rs, Rs), (0, 0), (0, 0)), mode='edge')
        tmp = np.zeros_like(small)
        for k, wgt in enumerate(kk):
            tmp += wgt * pd[k:k + sh]
        pd = np.pad(tmp, ((0, 0), (Rs, Rs), (0, 0)), mode='edge')
        sm = np.zeros_like(tmp)
        for k, wgt in enumerate(kk):
            sm += wgt * pd[:, k:k + sw]
        # 双线性上采样回原尺寸：Pillow 'F' 模式 resize（C 实现，保持 float32 不量化）
        from PIL import Image as _Img
        low = np.empty((H, W, 3), np.float32)
        for _c in range(3):
            _im = _Img.fromarray(np.ascontiguousarray(sm[..., _c]))
            low[..., _c] = np.asarray(_im.resize((W, H), _Img.BILINEAR), np.float32)
        high = img16 - low
        high = np.sign(high) * np.maximum(np.abs(high) - dead, 0.0)
        out = np.clip(low + high, 0, 65535)
        return np.clip(np.round(out), 0, 65535).astype(np.uint16)
    except Exception:
        return _u8_to_u16(rgb8)


# 全局只读资源（线程安全）
_LUTS = {}
_LUT_LOCK = threading.Lock()
_TLS = threading.local()
_BF_READY = False


def configure_target(icc_path=None, lut_dir=None):
    """切换**目标印刷条件**与 LUT 目录（进程内全局，供 CLI / GUI 调用）。

    icc_path: 目标 CMYK profile 路径（None = 保持当前，默认技能自带的 Japan）。
    lut_dir : 含 lut_cyl_lo.npz / lut_cyl_hi.npz 的目录（None = 用 scripts/ 里的出厂 LUT）。

    会把旧 ICC 相关缓存（每线程 KBooster、同族判定表、LUT 实例）全部清掉，避免混用。
    返回 dict，便于调用方打印或记录到 run_config.json。
    """
    global JC, LUT_PATH, LUT_PATH_HI
    if icc_path:
        p = os.path.abspath(icc_path)
        if not os.path.isfile(p):
            raise FileNotFoundError('目标 ICC 不存在：%s' % p)
        JC = p
        _JICC_CACHE['data'] = None
        _JICC_CACHE['md5'] = None
    if lut_dir:
        d = os.path.abspath(lut_dir)
        lo = os.path.join(d, 'lut_cyl_lo.npz')
        hi = os.path.join(d, 'lut_cyl_hi.npz')
        if not (os.path.isfile(lo) and os.path.isfile(hi)):
            raise FileNotFoundError(
                'LUT 目录缺文件（需要 lut_cyl_lo.npz + lut_cyl_hi.npz）：%s\n'
                '先构建： python scripts/build_lut.py --icc <你的.icc> --out %s' % (d, d))
        LUT_PATH, LUT_PATH_HI = lo, hi
    with _LUT_LOCK:
        _LUTS.clear()
    with _ICC_FAMILY_LOCK:
        _ICC_FAMILY.clear()
        _ICC_FAMILY_LOCKS.clear()
    if hasattr(_TLS, 'kb'):
        _TLS.kb = {}
    if hasattr(_TLS, 'lc'):
        del _TLS.lc
    return dict(icc=JC, jc_md5=jicc_md5(), lut_lo=LUT_PATH, lut_hi=LUT_PATH_HI)


def _get_lut(path=None):
    """加载 LUT（自动识别两种格式）。

    v5.13 起出厂 LUT 是**柱坐标**（lut_cyl_*.npz，带 Cg/hg 键）；
    旧的均匀 Lab 立方体（lut_lab_to_cmyk_*）仍可加载，向后兼容。
    """
    path = path or LUT_PATH
    if path not in _LUTS:
        with _LUT_LOCK:
            if path not in _LUTS:
                _LUTS[path] = _load_lut(path)
    return _LUTS[path]


def _load_lut(path):
    try:
        z = np.load(path)
        is_cyl = ('Cg' in z.files) and ('hg' in z.files)
        z.close()
    except Exception:
        is_cyl = False
    if is_cyl:
        import lut_cyl
        return lut_cyl.CylLut(path, _get_kb(None))
    return lut_cmyk.LUTSeparator(path)


def _init_bf():
    global _BF_READY
    if not _BF_READY:
        bf.init_worker()
        _BF_READY = True


def _tls():
    """每线程独立的 LCMS/KBooster 缓存（lcms transform 非线程安全）。"""
    if not hasattr(_TLS, 'lc'):
        _TLS.lc = LCMS()
        _TLS.kb = {}
    return _TLS.lc, _TLS.kb


def _get_kb(icc_bytes, cmyk_source=False):
    lc, cache = _tls()
    sig = ('c' if cmyk_source else 's') + hashlib.md5((icc_bytes or b'')).hexdigest()
    if sig not in cache:
        if not icc_bytes and not os.path.isfile(JC):
            raise RuntimeError('未找到目标 ICC：%s（用 --icc 指定，或先构建 LUT）' % JC)
        if icc_bytes:
            p = os.path.join(tempfile.gettempdir(), '_app_src_%s.icc' % sig[:12])
            if not os.path.exists(p):
                _atomic_write_bytes(p, icc_bytes)   # 并发安全（旧实现直接 truncate 同一文件）
            src = p
        else:
            src = JC if cmyk_source else SRGB_PATH
        cache[sig] = KBooster(lc, src, JC)
    return cache[sig]


def _sample_rgb_lab(rgb, step=16):
    """采样 RGB -> Lab（sRGB 源，与扫描口径一致）。"""
    kb = _get_kb(None, cmyk_source=False)
    H, W = rgb.shape[:2]
    ys = np.arange(0, H, step)
    xs = np.arange(0, W, step)
    return kb.rgb8_to_lab(rgb[ys][:, xs].reshape(-1, 3))


def _sample_cmyk_lab(cmyk8, icc_bytes, step=16):
    """采样 CMYK -> Lab（**源 ICC 的 A2B**，与全图分色口径一致）。

    v1.3.1 修：旧实现 `_get_kb(icc_bytes, cmyk_source=True)` 再调 `_cmyk2lab`，
    而 KBooster._cmyk2lab 走的是 `t_dst2lab`（**目标 Japan** → Lab），于是异族源
    （SWOP 等）的采样 Lab 是按 Japan 解释的 —— 实测 SWOP 源与真实源 A2B 差 ΔE 均 7.0、
    20% 采样点的 C*>5 判定翻转，会选错 lo/hi 路线。这里改为与全图同一条源 A2B。
    """
    H, W = cmyk8.shape[:2]
    ys = np.arange(0, H, step)
    xs = np.arange(0, W, step)
    samp = np.ascontiguousarray(cmyk8[ys][:, xs], np.uint8).reshape(1, -1, 4)
    lab = _cmyk_lab_full(samp, icc_bytes)
    if lab is not None:
        return lab
    # 回退（仅源 profile 打不开时）：退回旧口径（假定源=目标），保证不抛异常
    kb = _get_kb(icc_bytes, cmyk_source=True)
    c01 = samp.reshape(-1, 4).astype(np.float32) / np.float32(255.0)
    return kb._cmyk2lab(c01)


# ---------- ICC 同族检测（E 方案前提） ----------
_ICC_FAMILY = {}
_ICC_FAMILY_LOCKS = {}          # 每个 ICC md5 一把锁：同一 profile 只算一次，不同 profile 不互相阻塞
_ICC_FAMILY_LOCK = threading.Lock()
# 5^4 = 625 点代表性网格：覆盖 C/M/Y/K 全组合，用于比较两个 profile 的分色行为
_ICC_GRID = np.stack(np.meshgrid(*([np.linspace(0.0, 1.0, 5)] * 4), indexing='ij'),
                     1).reshape(-1, 4)


def icc_family_delta(icc_bytes):
    """源 CMYK ICC 与目标 Japan 的 A2B 中位差；无 ICC 返回 None（按异族处理）。

    判据必须是 **A2B 差异**，不能看 md5 / 文件名 / profile 描述：
      · AW0011 与技能 Japan 的 ICC md5 完全相同 → 差 0.000
      · fdsgdgfdfg、p3 的 md5 **不同**，但 A2B 完全一致（同一 profile 的不同封装）→ 0.000
      · p5a、p78 是 SWOP → 3.37–4.48
    按 md5 判会把 fdsgdgfdfg/p3 误判成异族（已踩过一次）。

    实现用**轻量 A2B transform**（只建 transform，不建 KBooster）：
    15.7ms vs 61.2ms（4×），结果完全一致。按 ICC md5 缓存，整批只算一次。
    v1.3.1：计算段按 key 加锁（旧实现锁外计算 → 同 ICC 多线程重复计算 + 临时文件竞态，
    且失败结果 None 会写进缓存让整批按异族处理）。
    """
    if not icc_bytes:
        return None
    key = hashlib.md5(icc_bytes).hexdigest()
    with _ICC_FAMILY_LOCK:
        if key in _ICC_FAMILY:
            return _ICC_FAMILY[key]
        lk = _ICC_FAMILY_LOCKS.get(key)
        if lk is None:
            lk = _ICC_FAMILY_LOCKS[key] = threading.Lock()
    with lk:
        with _ICC_FAMILY_LOCK:
            if key in _ICC_FAMILY:
                return _ICC_FAMILY[key]
        val = None
        try:
            lc, _ = _tls()
            grid16 = float_to_cmyk16(_ICC_GRID)

            def _lab_of(b):
                p = os.path.join(tempfile.gettempdir(),
                                 '_icc_fam_%s.icc' % hashlib.md5(b).hexdigest()[:10])
                if not os.path.exists(p):
                    _atomic_write_bytes(p, b)   # 唯一临时名 + 原子替换（并发安全）
                h = lc.open(p)
                t = lc.xform(h, TYPE_CMYK16, lc.h_lab, TYPE_LAB16)
                return lab16_to_float(lc.apply(t, grid16, 3))

            lab_src = _lab_of(icc_bytes)
            lab_jc = _lab_of(jicc())
            val = float(np.median(np.linalg.norm(lab_src - lab_jc, axis=1)))
        except Exception:
            val = None
        with _ICC_FAMILY_LOCK:
            _ICC_FAMILY[key] = val
        return val


# ---------- Photoshop 辅助（CMYK PSD 拼合，可选） ----------
_PS_AVAILABLE = None
_PS_LOCK = threading.Lock()


def _ps_available():
    """快速检查 PS 是否可用：只查进程/安装注册表（不启动 PS，避免超时堆积）。"""
    global _PS_AVAILABLE
    if _PS_AVAILABLE is None:
        with _PS_LOCK:
            if _PS_AVAILABLE is None:
                try:
                    import subprocess
                    r = subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                                        'Get-Process Photoshop -ErrorAction SilentlyContinue | Select-Object -First 1 -ExpandProperty Id'],
                                       capture_output=True, text=True, timeout=10)
                    if (r.stdout or '').strip().isdigit():
                        _PS_AVAILABLE = True
                    else:
                        r2 = subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                                             "try { (Get-ItemProperty 'HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\Photoshop.exe').'(default)' } catch { '' }"],
                                            capture_output=True, text=True, timeout=10)
                        _PS_AVAILABLE = bool((r2.stdout or '').strip())
                except Exception:
                    pass
    return bool(_PS_AVAILABLE)


def _cmyk_to_rgb(cmyk8, icc_bytes):
    """CMYK uint8 -> RGB uint8（用 lcms，嵌入 ICC 或 Japan 假设）。"""
    lc, _ = _tls()
    if icc_bytes:
        p = os.path.join(tempfile.gettempdir(), '_cmyk_%s.icc' % hashlib.md5(icc_bytes).hexdigest()[:10])
        if not os.path.exists(p):
            _atomic_write_bytes(p, icc_bytes)
        src = p
    else:
        src = JC
    from lcms16 import TYPE_CMYK16, TYPE_RGB16, INTENT_REL
    t = lc.xform(lc.open(src), TYPE_CMYK16, lc.open(SRGB_PATH), TYPE_RGB16, intent=INTENT_REL, flags=0)
    H, W = cmyk8.shape[:2]
    c16 = cmyk8.reshape(-1, 4).astype(np.float64) * 257.0
    rgb16 = lc.apply(t, np.clip(c16, 0, 65535).round().astype(np.uint16), 3)
    rgb = (np.array(rgb16, np.float64) / 257.0).round().clip(0, 255).astype(np.uint8)
    return rgb.reshape(H, W, 3)


def psd_color_mode(path):
    from psd_tools import PSDImage
    return int(PSDImage.open(path).color_mode)


# Pillow 的 16bit **灰度**模式（彩色 16bit TIFF 会被 Pillow 正常降成 'RGB'）
_PIL_16BIT_MODES = ('I', 'I;16', 'I;16B', 'I;16L', 'I;16N', 'F')


def _pil16_to_rgb8(im):
    """Pillow 16bit 灰度（I;16 等）→ uint8 RGB：按 65535→255 线性归一化。

    v1.3.1 修：旧代码直接 `im.convert('RGB')`，而 Pillow 对 I;16 是**裁剪到 0..255**
    （>255 全变白），16bit 灰度源整图变白（实测 mean=254.5）。这里按位深缩放：
    uint16 用整数 `(v+128)//257`（65535 = 255×257，逐位精确且不产生 float 临时大数组，
    按 1024 行分块控制内存）；其它整型/浮点模式按值域判断后缩放。
    """
    arr = np.asarray(im)
    if arr.dtype == np.uint16:
        H, W = arr.shape
        out = np.empty((H, W, 3), np.uint8)
        for y0 in range(0, H, 1024):
            y1 = min(H, y0 + 1024)
            a8 = ((arr[y0:y1].astype(np.uint32) + 128) // 257).astype(np.uint8)
            out[y0:y1, :, 0] = a8
            out[y0:y1, :, 1] = a8
            out[y0:y1, :, 2] = a8
        return out
    a = arr.astype(np.float64)
    mx = float(np.nanmax(a)) if a.size else 0.0
    if mx <= 1.0:
        a = a * 255.0
    elif mx <= 255.0:
        pass
    elif mx <= 65535.0:
        a = a * (255.0 / 65535.0)
    else:
        a = a * (255.0 / max(mx, 1.0))
    a = np.clip(np.round(a), 0, 255).astype(np.uint8)
    return np.stack([a, a, a], -1)


def _tiff_lzw_decode(src):
    """TIFF LZW 解码（MSB-first，9-12 位，early change=1）。

    不依赖 imagecodecs：发布 exe 不带 imagecodecs（46MB），LZW 压缩的 16bit TIFF
    （Photoshop 常用保存格式）必须能自解，否则会静默回退 Pillow 降位 8bit。
    实测与 imagecodecs 解码结果逐字节一致。
    """
    out = bytearray()
    dic = [bytes([i]) for i in range(256)] + [b'', b'']
    bitpos = 0
    nbits = 9
    n = len(src)
    prev = None
    while bitpos + nbits <= n * 8:
        bp = bitpos >> 3
        sh = bitpos & 7
        chunk = src[bp:bp + 3]
        if len(chunk) < 3:
            chunk = chunk + b'\x00' * (3 - len(chunk))
        code = (((chunk[0] << 16) | (chunk[1] << 8) | chunk[2]) >> (24 - sh - nbits)) & ((1 << nbits) - 1)
        bitpos += nbits
        if code == 256:                       # ClearCode
            dic = dic[:258]
            nbits = 9
            prev = None
            continue
        if code == 257:                       # EOI
            break
        if prev is None:
            if code >= len(dic):
                raise ValueError('bad TIFF LZW code %d' % code)
            entry = dic[code]
        else:
            if code < len(dic):
                entry = dic[code]
            elif code == len(dic):
                entry = prev + prev[:1]
            else:
                raise ValueError('bad TIFF LZW code %d (dict %d)' % (code, len(dic)))
            dic.append(prev + entry[:1])
            if len(dic) == 511:
                nbits = 10
            elif len(dic) == 1023:
                nbits = 11
            elif len(dic) == 2047:
                nbits = 12
        out += entry
        prev = entry
    return bytes(out)


def _tiff_packbits_decode(src):
    """TIFF PackBits 解码。"""
    out = bytearray()
    i = 0
    n = len(src)
    while i < n:
        h = src[i]
        i += 1
        if h < 128:
            cnt = h + 1
            out += src[i:i + cnt]
            i += cnt
        elif h > 128:
            cnt = 257 - h
            out += bytes([src[i]]) * cnt
            i += 1
        # h == 128: noop
    return bytes(out)


def _tiff_raw16(page, path, byteorder='<'):
    """读 16bit TIFF 原始像素（不依赖 imagecodecs）。

    支持无压缩 / LZW / Deflate / PackBits 的 strip 布局（contig、非 tile，PS/相机常见）；
    其余情况回落 tifffile 的 page.asarray()（可能因缺 imagecodecs 失败 → 上层降位）。
    """
    comp = int(page.compression)
    if comp == 1:
        return page.asarray()
    if int(page.planarconfig) != 1 or bool(page.is_tiled):
        return page.asarray()
    try:
        H, W = int(page.imagelength), int(page.imagewidth)
        nch = int(page.samplesperpixel)
        data = open(path, 'rb').read()
        offs = [int(x) for x in page.dataoffsets]
        cnts = [int(x) for x in page.databytecounts]
        parts = []
        for o, c in zip(offs, cnts):
            seg = data[o:o + c]
            if comp == 5:
                parts.append(_tiff_lzw_decode(seg))
            elif comp in (8, 32946):
                import zlib
                parts.append(zlib.decompress(seg))
            elif comp == 32773:
                parts.append(_tiff_packbits_decode(seg))
            else:
                return page.asarray()
        raw = b''.join(parts)
        dt = np.dtype('>u2' if byteorder == '>' else '<u2')
        arr = np.frombuffer(raw, dtype=dt)
        if arr.size != H * W * nch:
            return page.asarray()
        return arr.reshape(H, W, nch).astype(np.uint16)
    except Exception:
        return page.asarray()


def _png_ihdr(path):
    """读 PNG IHDR → (W, H, bitdepth, colortype)；不是 PNG 返回 None。"""
    try:
        import struct
        with open(path, 'rb') as fh:
            head = fh.read(33)          # 8 签名 + 4 长度 + 4 'IHDR' + 13 数据 + 4 CRC
        if not head.startswith(b'\x89PNG\r\n\x1a\n'):
            return None
        if len(head) < 33 or head[12:16] != b'IHDR':
            return None
        W, H, bd, ct = struct.unpack('>IIBB', head[16:26])
        return int(W), int(H), int(bd), int(ct)
    except Exception:
        return None


def _load_png16(path, warns):
    """16bit PNG → load_image 的 9 元组；非 16bit/不支持返回 None（回退 Pillow 8bit）。

    优先 pyspng（libspng 的 C 解码，12MP 约 0.2s）；pyspng 对 16bit 的输出格式有限制：
      color_type 0（灰度）→ 返回 GA16（取第 0 通道）
      color_type 2（RGB）  → 返回 RGBA16（取前 3 通道；tRNS 透明色会体现在 alpha）
      color_type 6（RGBA） → 返回 RGBA16
      color_type 4（LA16） → pyspng 报 invalid format，回退纯 Python 解码器 pngread16
    Pillow 读 16bit RGB PNG 会降成 8bit（其解码器只保留 8bit），所以不能走 Pillow 分支。
    """
    ih = _png_ihdr(path)
    if ih is None:
        return None
    W, H, bd, ct = ih
    if bd != 16 or ct not in (0, 2, 4, 6):
        return None
    # 1) pyspng（快）
    try:
        import pyspng
        with open(path, 'rb') as fh:
            arr = pyspng.load(fh.read())
        if arr.ndim == 2:
            arr = arr[..., None]
        arr = np.ascontiguousarray(arr, np.uint16)
        if ct == 0:
            g = arr[..., 0]
            return (np.stack([g, g, g], -1), np.full((H, W), 65535, np.uint16),
                    None, warns, False, None, None, None, None)
        if ct == 2:
            rgb16 = np.ascontiguousarray(arr[..., :3], np.uint16)
            a16 = (np.ascontiguousarray(arr[..., 3], np.uint16)
                   if arr.shape[2] >= 4 else np.full((H, W), 65535, np.uint16))
            return (rgb16, a16, None, warns, False, None, None, None, None)
        if ct == 6:
            rgb16 = np.ascontiguousarray(arr[..., :3], np.uint16)
            a16 = np.ascontiguousarray(arr[..., 3], np.uint16)
            return (rgb16, a16, None, warns, False, None, None, None, None)
    except Exception:
        pass
    # 2) 回退：纯 Python 解码器（LA16 等 pyspng 不支持的格式；准确但慢）
    try:
        import pngread16
        got = pngread16.read_png16(path)
        if got is not None:
            px, ch, _ = got
            px = np.ascontiguousarray(px, np.uint16)
            full = np.full((H, W), 65535, np.uint16)
            if ch == 1:
                g = px[..., 0]
                return (np.stack([g, g, g], -1), full, None, warns, False, None, None, None, None)
            if ch == 2:
                g = px[..., 0]
                return (np.stack([g, g, g], -1), np.ascontiguousarray(px[..., 1], np.uint16),
                        None, warns, False, None, None, None, None)
            if ch == 3:
                return (px, full, None, warns, False, None, None, None, None)
            if ch == 4:
                return (np.ascontiguousarray(px[..., :3], np.uint16),
                        np.ascontiguousarray(px[..., 3], np.uint16),
                        None, warns, False, None, None, None, None)
    except Exception:
        pass
    return None


def _load_ti16(path, warns):
    """16bit TIFF → load_image 的 9 元组（rgb/alpha 为 uint16 = 16bit 标志）。

    Pillow 读 16bit TIFF 会降成 8bit 且无法恢复，所以这里用 tifffile 读原始数据。
    返回 None 表示「不是 16bit 或读不了」→ 调用方回落 Pillow 8bit 路径。
    """
    try:
        import tifffile
        with tifffile.TiffFile(path) as tf:
            page = tf.pages[0]
            if int(page.bitspersample) != 16:
                return None
            arr = _tiff_raw16(page, path, getattr(tf, 'byteorder', '<'))
            photo = int(page.photometric)
            icc = None
            try:
                tag = page.tags.get(34675)   # ICC profile
                if tag is not None:
                    icc = bytes(tag.value)
            except Exception:
                pass
        nch = arr.shape[2] if arr.ndim == 3 else 1
        if photo == 5 and nch == 4:                 # separated = CMYK16
            c16 = np.ascontiguousarray(arr[..., :4], np.uint16)
            lab_full = _cmyk_lab_full(c16, icc, scale=65535.0)             # 分色主路径：16bit Lab
            rgb_stub = np.empty(c16.shape[:2] + (3,), np.uint16)            # 16bit 标志占位
            warns.append('16bit CMYK 源：16bit Lab 分色（不降位）、不加噪')
            return (rgb_stub, np.full(c16.shape[:2], 65535, np.uint16), icc, warns,
                    True, None, np.ascontiguousarray(c16.reshape(-1, 4)), icc, lab_full)
        if nch == 3:                                # RGB16
            rgb16 = np.ascontiguousarray(arr[..., :3], np.uint16)
            warns.append('16bit RGB 源：16bit 分色（不降位）、不加噪')
            return (rgb16, np.full(rgb16.shape[:2], 65535, np.uint16), icc, warns,
                    False, None, None, None, None)
        if nch == 4:                                # RGBA16（RGB+alpha）
            rgb16 = np.ascontiguousarray(arr[..., :3], np.uint16)
            a16 = np.ascontiguousarray(arr[..., 3], np.uint16)
            warns.append('16bit RGB 源（含 alpha）：16bit 分色（不降位）、不加噪')
            return (rgb16, a16, icc, warns, False, None, None, None, None)
        if nch == 1:                                # 灰度16
            g = np.ascontiguousarray(arr if arr.ndim == 2 else arr[..., 0], np.uint16)
            rgb16 = np.stack([g, g, g], -1)
            warns.append('16bit 灰度源：16bit 分色（不降位）、不加噪')
            return (rgb16, np.full(g.shape, 65535, np.uint16), icc, warns,
                    False, None, None, None, None)
    except Exception:
        return None
    return None


def load_image(path, use_ps=False):
    """返回 (rgb uint8 HxWx3, alpha uint8 HxW, icc_bytes, warnings list, is_cmyk, src_lab_samp, src_cmyk)。

    is_cmyk=True 表示原文件是 CMYK 模式（不做曲线提亮）。
    src_lab_samp = 源 Lab 采样（与扫描分流同口径）。
    src_cmyk = 原图 CMYK (N,4) uint8（仅 CMYK 源），其它为 None。
    src_icc  = 原图 CMYK profile（仅 CMYK 源），用于「取消重分色」时原样输出不变色。
    v1.3.1：PIL 分支先按 EXIF Orientation 转正；16bit 灰度（I;16 等）按 /257 归一化
    （旧代码 convert('RGB') 会把 >255 的像素裁成白）。
    """
    warns = []
    ext = os.path.splitext(path)[1].lower()
    # 16bit TIFF：Pillow 会把 16bit 降成 8bit（信息不可恢复）→ 用 tifffile 读原始数据。
    # 16bit 源用 uint16 的 rgb/alpha 表示（下游以 rgb.dtype==uint16 为 16bit 标志）：
    # 分色走 16bit Lab，不降位、不加噪、不做 8bit 台阶软化。
    if ext in ('.tif', '.tiff'):
        got = _load_ti16(path, warns)
        if got is not None:
            return got
    if ext == '.png':
        got = _load_png16(path, warns)
        if got is not None:
            return got
    if ext == '.psd':
        # 1) 内置读取器：直读 PSD 自带的合成图（= PS 保存时的 flatten 结果），完全不启动 PS
        try:
            import psdread
            px, pmode, depth, icc_bytes, ch = psdread.read_composite(path, flatten_white=False)
            if depth == 16:
                px = (px.astype(np.float64) / 257.0).round().clip(0, 255).astype(np.uint8)
            if pmode == 4:                                   # CMYK
                cmyk8 = px[..., :4]
                alpha = px[..., 4] if ch >= 5 else np.full(cmyk8.shape[:2], 255, np.uint8)
                if alpha.ndim == 3:
                    alpha = alpha[..., 0]
                warns.append('PSD：内置读取器直读合成图（不经 PS）')
                # 已用 Japan ICC 转成 sRGB，所以后续源 profile 传 None（sRGB），不能把 CMYK profile 当 RGB 源用
                cmyk_flat = np.ascontiguousarray(cmyk8, np.uint8).reshape(-1, 4)
                lab_full = _cmyk_lab_full(cmyk8, icc_bytes)
                if lab_full is not None:
                    rgb = np.empty(cmyk8.shape[:2] + (3,), np.uint8)   # A2B 成功就不算 RGB，只占位给下游取形状
                else:
                    rgb = _cmyk_to_rgb(cmyk8, icc_bytes)
                return (rgb, alpha, None, warns, True, _sample_cmyk_lab(cmyk8, icc_bytes),
                        cmyk_flat, icc_bytes, lab_full)
            if pmode == 3:                                   # RGB
                rgb = px[..., :3]
                alpha = px[..., 3] if ch >= 4 else np.full(rgb.shape[:2], 255, np.uint8)
                if alpha.ndim == 3:
                    alpha = alpha[..., 0]
                return rgb, alpha, icc_bytes, warns, False, _sample_rgb_lab(rgb), None, None, None
            if pmode == 1:                                   # 灰度
                g = px[..., 0]
                rgb = np.stack([g, g, g], -1)
                alpha = np.full(g.shape, 255, np.uint8)
                return rgb, alpha, icc_bytes, warns, False, _sample_rgb_lab(rgb), None, None, None
            raise ValueError('不支持的色彩模式 %d' % pmode)
        except Exception as e:
            warns.append('内置读取器失败，回退 psd-tools：%r' % e)
        # 2) 回退：psd-tools 合成（CMYK 有约 2 的 ΔE 偏差，且拿不到原始 CMYK，不做纯 K 保护）
        cm = None
        try:
            cm = psd_color_mode(path)
        except Exception:
            pass
        if cm == 4:
            warns.append('CMYK PSD：psd-tools 近似转换，颜色可能有偏差')
        from psd_tools import PSDImage
        psd = PSDImage.open(path)
        comp = psd.composite()
        if comp is None:
            raise RuntimeError('PSD 无法合成（没有可见图层）')
        rgba = comp.convert('RGBA')
        arr = np.array(rgba)
        # 回退路径拿到的是 psd-tools 合成的 **RGB** 值（不是原始 CMYK），采样必须走 RGB 口径；
        # 旧代码在这里把 RGB 传给 _sample_cmyk_lab → reshape(-1,4) 报错/错位（B11）
        src_lab = _sample_rgb_lab(arr[..., :3])
        if cm == 4:
            warns.append('psd-tools 回退：Lab 采样按 RGB 口径（无原始 CMYK）')
        return arr[..., :3], arr[..., 3], None, warns, (cm == 4), src_lab, None, None, None
    im = ImageOps.exif_transpose(Image.open(path))   # EXIF Orientation=6/8 的源先转正（无 EXIF 时无副作用）
    icc = im.info.get('icc_profile')
    if im.mode == 'LAB':
        # Lab 色彩空间 TIFF（PS 可保存）：像素数值不是 RGB，必须用 lcms 转 sRGB；
        # 其内嵌 ICC 是 Lab profile，绝不能当 RGB 源 profile 传给下游（否则 create transform failed）。
        try:
            from PIL import ImageCms
            tr = ImageCms.buildTransform(ImageCms.createProfile('LAB'),
                                         ImageCms.createProfile('sRGB'), 'LAB', 'RGB')
            im = ImageCms.applyTransform(im, tr)
            warns.append('Lab 色彩空间源：已用 lcms 转 sRGB')
        except Exception as e:
            raise RuntimeError('不支持 Lab 色彩空间的图像（lcms 转换失败：%r）' % e)
        rgb = np.array(im)
        return (rgb, np.full(rgb.shape[:2], 255, np.uint8), None, warns, False,
                _sample_rgb_lab(rgb), None, None, None)
    if icc and im.mode not in ('RGB', 'RGBA', 'P', 'PA', 'CMYK'):
        # 灰度/索引等非 RGB 模式的内嵌 ICC 不能当「源 RGB profile」用（会创建 transform 失败）
        icc = None
    if im.mode == 'CMYK':
        cmyk8 = np.array(im.convert('CMYK'))
        cmyk_flat = np.ascontiguousarray(cmyk8, np.uint8).reshape(-1, 4)
        lab_full = _cmyk_lab_full(cmyk8, icc)
        if lab_full is not None:
            rgb = np.empty(cmyk8.shape[:2] + (3,), np.uint8)
        else:
            rgb = _cmyk_to_rgb(cmyk8, icc)
        return (rgb, np.full(rgb.shape[:2], 255, np.uint8), None, warns, True,
                _sample_cmyk_lab(cmyk8, icc), cmyk_flat, icc, lab_full)
    if im.mode in _PIL_16BIT_MODES:
        # 16bit 灰度（Pillow 的 I;16 等，如 16bit 灰度 PNG）：保持 16bit 输出，不降位。
        arr = np.asarray(im)
        if arr.dtype == np.uint16:
            g16 = arr
        else:
            g16 = np.clip(arr.astype(np.float64), 0.0, 65535.0).round().astype(np.uint16)
        if g16.ndim != 2:
            g16 = g16[..., 0]
        rgb16 = np.stack([g16, g16, g16], -1)
        warns.append('16bit 灰度源：16bit 分色（不降位）')
        return (rgb16, np.full(g16.shape, 65535, np.uint16), icc, warns, False,
                None, None, None, None)
    if im.mode in ('RGBA', 'LA', 'P', 'PA') or 'transparency' in im.info:
        rgba = im.convert('RGBA')
        arr = np.array(rgba)
        return arr[..., :3], arr[..., 3], icc, warns, False, _sample_rgb_lab(arr[..., :3]), None, None, None
    rgb = im.convert('RGB')
    return (np.array(rgb), np.full(rgb.size[::-1], 255, np.uint8), icc, warns, False,
            _sample_rgb_lab(np.array(rgb)), None, None, None)


def has_transparency(alpha):
    a = np.asarray(alpha)
    thr = 250 if a.dtype == np.uint8 else 250 * 257   # 16bit alpha 按比例阈值
    return int((a < thr).sum()) > 0


def _pure_k_crit(c, k_hi=0.93, floor=0.06):
    """保护判据 v = max(0.93-K,0) · √max(C-0.06,0) · √max(M-0.06,0) · √max(Y-0.06,0)。

    等价写法（少算两次开方）：k_room * sqrt((C-f)(M-f)(Y-f))

    语义：
      v = 0  当且仅当 K≥93% 或 min(C,M,Y)≤6%
      开方把小差值放大（x<1 时 √x > x）：「三色都明显超过 6%」的复合色 v 足够大 → 走 LUT 增黑；
      只有某色贴着 6% 时才留在保护侧。
    """
    k_room = np.maximum(k_hi - c[:, 3], 0.0)
    cmy = np.maximum(c[:, :3] - floor, 0.0)
    return k_room * np.sqrt(cmy[:, 0] * cmy[:, 1] * cmy[:, 2])


def _pure_k_blend(out, src_cmyk, protect_v=None, pk_band=None, scale=255.0):
    """纯 K / 单色保护：v < PROTECT_V 完全保留原 CMYK，PROTECT_V~+PK_BAND 之间 smoothstep 过渡。

    v 很小 = 纯 K 线稿 / 单色高饱和 / K 已足 → 原样保留（ΔE=0、TAC 不变）
    v 较大 = 复合色 → 走 LUT 增黑降 TAC
    protect_v / pk_band: 不传则用模块级 PROTECT_V / PK_BAND（旧行为）。
    scale: 源 CMYK 的满量程（8bit=255，16bit=65535）。
    v1.3.1：删掉未使用的 H/W 参数。
    """
    _pv = PROTECT_V if protect_v is None else float(protect_v)
    _pb = PK_BAND if pk_band is None else float(pk_band)
    c = np.asarray(src_cmyk, np.float32).reshape(-1, 4) * np.float32(1.0 / float(scale))
    v = _pure_k_crit(c)
    t = np.clip((v - _pv) * (1.0 / max(_pb, 1e-9)), 0.0, 1.0)
    w = 1.0 - (t * t * (3.0 - 2.0 * t))          # v 小 → w=1（保护）
    w = w.astype(np.float32)[:, None]
    return out * (1.0 - w) + c * w


def _k_no_regress(out, src_cmyk, band=None, scale=255.0):
    """E 方案：LUT 提议的 K 低于原图 → 逐像素保留原分色（「K 不倒退」）。

    返回校正后的 out（v1.3.1：不再返回保护权重 w —— ΔE 保险丝已移到全部保护之后，
    需要对整图回读，不再只查被混合过的像素）。

    与 `_pure_k_blend` 的区别：
      · `_pure_k_blend` 看「这个像素还剩多少 CMY 可换」（v 判据），保护纯K/单色；
      · `_k_no_regress` 看「LUT 相对原图把 K 砍了多少」，保护「原分色本来就好」的像素。
    两者互补，E 方案里依次叠加。

    只对「源 ICC 与目标 Japan 同族」的 CMYK 源启用：此时原 CMYK 数字在目标
    profile 下颜色不变，保留才安全；异族（SWOP 差 3.37–4.48）保留会跨 profile 变色。

    reg = max(原K - LUT_K, 0)：
      · reg = 0（LUT 提K或持平）→ w=0，直接用 LUT 结果
      · reg ≥ band（LUT 明显砍K）→ w=1，完全保留原像素
      · 中间 smoothstep 过渡，避免边界硬边
    scale: 源 CMYK 的满量程（8bit=255，16bit=65535）。
    """
    band = E_K_REGRESS_BAND if band is None else float(band)
    c = np.asarray(src_cmyk, np.float32).reshape(-1, 4) * np.float32(1.0 / float(scale))
    reg = np.maximum(c[:, 3] - out[:, 3], 0.0)
    t = np.clip(reg * np.float32(1.0 / band), 0.0, 1.0)
    w = (t * t * (3.0 - 2.0 * t)).astype(np.float32)[:, None]
    return out * (1.0 - w) + c * w


def _split_ratio(lab_s, thr, color_c_thr=None):
    """彩色面积占比 → (colored, use_hi)。

    v5.13 起改用 C* 面积占比，替代 v5.6 的「v 判据面积占比」：
      colored = mean(C* > COLOR_C_THR)        # C* = √(a*²+b*²)，源 Lab，不发散
      colored > thr → **高饱和图**（走彩度优先 hi LUT）

    v 判据要求「四色同时高 + K 不足」，对暗调彩图（B2A 给的 K 已高）和单通道饱和
    （CMY 不全高）会系统性判成"低饱和"；实测 22 张有标签样本旧判据错 10 张，
    C* 判据 22/22 全对。而且只看源 Lab，与 ICC/LUT 无关。

    color_c_thr：C* 门槛，None 时用模块级 COLOR_C_THR（v5.13ab 起可由 config 覆盖）。
    v1.3.1：删掉未使用的 kb / cmyk01 参数（旧调用点因此每张 CMYK 源白转一次整图 float64）。
    """
    lab = np.asarray(lab_s, np.float64)
    c_thr = COLOR_C_THR if color_c_thr is None else float(color_c_thr)
    C = np.hypot(lab[:, 1], lab[:, 2])
    colored = float((C > c_thr).mean())
    return colored, colored > thr        # colored 越大 → 越该走 hi


def process_colors(rgb, icc_bytes, is_cmyk=False, src_lab_samp=None, low_sat_ratio=None,
                   src_cmyk=None, src_lab_full=None, src_icc=None, info_out=None,
                   cfg=None):
    """RGB uint8 -> CMYK float (N,4)。返回 (cmyk, de_mean, de_max, ratio, use_hi)。

    三条路线（v5.4，见 SKILL §2.0 决策树）：
      1. RGB 源          → 分流 ratio → lo/hi LUT + v 判据（不变）
      2. CMYK 源·同族     → **E 方案**：固定 lo LUT + K不倒退 + v 判据（不看分流）
      3. CMYK 源·异族/无ICC → 分流 ratio → lo/hi LUT + v 判据（不变）

    cfg: 可选 `config.BoostConfig`。给出时用其中的参数；不给时全部回退到模块级
         常量（保持旧行为完全不变，便于双轨验证）。
    low_sat_ratio: 0..1，默认 SPLIT_THRESHOLD(0.475)；GUI 里填的是百分数。
        注意：给了 cfg 时以 cfg.split_threshold 为准，low_sat_ratio 优先级更高。
    分流判据（v5.6 A 方案）：score = 非保护区占比 − 过渡区占比，score > 阈值 → 低饱和图。
    is_cmyk=True（原文件是 CMYK 模式）时不做曲线提亮。
    src_cmyk: 原图 CMYK (N,4) uint8；给出时做纯 K 软保护 / E 方案不倒退保护。
    src_icc:  原图 CMYK profile（仅 CMYK 源），用于同族判定。
    info_out: 可选 dict，回填 use_e / icc_family，供上层报告用。
    分流/R2判断/回读de 用离散采样（约 30 万点），不参与输出像素计算。"""
    if R2_ENABLE:
        _init_bf()
    # ---- 参数来源：给了 cfg 就用 cfg，否则回退模块级常量（双轨，旧行为不变）----
    _noise_lv = cfg.noise_level if cfg is not None else NOISE_LEVEL
    _noise_lab = cfg.noise_level * 100.0 if cfg is not None else NOISE_LAB
    _rgb_lighten = cfg.rgb_lighten if cfg is not None else RGB_ADD_CURVE
    _protect_v = cfg.v_protect_threshold if cfg is not None else PROTECT_V
    _pk_band = cfg.v_transition_band if cfg is not None else PK_BAND
    thr = LOW_SAT_RATIO if low_sat_ratio is None else float(low_sat_ratio)
    if cfg is not None and low_sat_ratio is None:
        thr = cfg.split_threshold
    H, W = rgb.shape[:2]
    kb = _get_kb(icc_bytes)
    # ---- 先判 E 方案（决定是否加噪点，v5.9：判断提前）----
    fam = icc_family_delta(src_icc) if (src_cmyk is not None and E_ENABLE) else None
    use_e = (src_cmyk is not None) and (fam is not None) and (fam < E_ICC_FAMILY_TOL)
    # ---- E 方案前提校验：源 A2B 失败则必须显式降级（不能仍按 E 方案报告）----
    full_ok = (src_lab_full is not None) and (len(src_lab_full) == H * W)
    if use_e and not full_ok:
        use_e = False
        if info_out is not None:
            info_out['source_lab_failed'] = True
    # ---- Lab 获取：只有 E 方案不加噪点，其余全部分支都在 16bit 域加噪 ----
    _soft_on = (cfg.step_soften_enable if cfg is not None else STEP_SOFTEN_ENABLE)
    # 16bit 源：RGB16（rgb 为 uint16）或 CMYK16（src_cmyk 为 uint16）。
    # 16bit 源不降位、不加噪点、不做 8bit 台阶软化（原生 16bit 没有台阶问题）。
    _is16 = (np.asarray(rgb).dtype == np.uint16) or (
        src_cmyk is not None and np.asarray(src_cmyk).dtype == np.uint16)
    _src_scale = 65535.0 if (src_cmyk is not None and np.asarray(src_cmyk).dtype == np.uint16) else 255.0
    if use_e:
        # E 方案（同族 CMYK）：直接用源 profile 的 A2B，不加噪点、不走 RGB 往返
        lab0 = np.asarray(src_lab_full, np.float32).reshape(H * W, 3)
    elif full_ok:
        # CMYK 源·异族/无ICC：源 profile 的 A2B 精确 Lab + Lab 域微扰（不走 RGB 往返）
        lab0 = np.asarray(src_lab_full, np.float32).reshape(H * W, 3).copy()
        if _noise_lab > 0 and not _is16:
            _rng = np.random.default_rng(0)
            lab0 += _rng.uniform(-_noise_lab, _noise_lab, lab0.shape).astype(np.float32)
    else:
        # RGB 源（或 CMYK 源·源 A2B 失败的回退）：**台阶软化 → 加噪点 → 暗部提亮 → A2B**
        # → **只做一次**全图 A2B。
        # v1.3.8：顺序与位深都改了。8bit 源从软化到提亮全程 16bit（软化出斜坡、噪点在 16bit 域、
        #   提亮也在 16bit 域不重新量化），**输入侧不做任何 8bit 量化**——16bit 直接进 A2B；
        #   降位只发生在输出编码（源是 8bit 时：Bayer 抖动 → 8bit）。
        #   v1.3.7 及以前是「8bit 提亮 → 8bit 软化 → 16bit 加噪」：提亮与软化各自 round 回 8bit，
        #   等于在 8bit 域量化三次，软化辛苦算出的斜坡出门就被拍平，后一步噪点只能补、补不回形状。
        #   先软化后提亮也是刻意的：提亮是非线性重映射（[anchor,40]→[12,40]），会把原始台阶的
        #   间距压缩、位置移动；先软原始台阶再在 16bit 域提亮才干净。
        # is_cmyk=True 时不做曲线提亮（文档承诺）。
        if _is16:
            _rgb_in = bf.apply_rgb_add_curve16(rgb) if (_rgb_lighten and not is_cmyk) else rgb
            # 原生 16bit：不做台阶软化、不加噪点、不降位，直接 16bit Lab
            lab0 = kb.rgb16_to_lab(_rgb_in)
        else:
            _rgb16 = _step_soften(rgb) if (_soft_on and src_cmyk is None) else _u8_to_u16(rgb)
            if _noise_lv > 0:
                _rng = np.random.default_rng(0)
                _rgb16 = _clip_u16(
                    _rgb16.astype(np.float32)
                    + _rng.uniform(-_noise_lv, _noise_lv, _rgb16.shape).astype(np.float32) * 65535.0)
            if _rgb_lighten and not is_cmyk:
                _rgb16 = bf.apply_rgb_add_curve16(_rgb16)
            # 输入侧**不做** 8bit 量化：16bit 斜坡直接进 A2B。降位只发生在输出编码
            # （源是 8bit 时：Bayer 抖动 → 8bit，见输出段 dither）。
            lab0 = kb.rgb16_to_lab(_rgb16)
    # 采样索引（~30 万点）
    step = max(1, int(np.sqrt((H * W) / 300000.0)))
    ys = np.arange(0, H, step)
    xs = np.arange(0, W, step)
    if src_lab_samp is not None and len(src_lab_samp) >= 100:
        lab_s = src_lab_samp
    else:
        lab_s = lab0.reshape(H, W, 3)[ys][:, xs].reshape(-1, 3)
    # 分流（采样）：colored = mean(C* > 5)；> thr → 高饱和图（v5.13）
    # v1.3.1：删掉只为 _split_ratio 准备却从未使用的 c_samp（旧代码每张 CMYK 源都把
    # 整图转 float64：12MP 白占 366MB 临时内存 + 0.085s）。
    ratio, use_hi = _split_ratio(lab_s, thr,
                                 color_c_thr=(cfg.color_c_thr if cfg is not None else None))
    # v5.4 E 方案 / fam / use_e 已在函数开头算好（v5.9 提前，用于决定是否加噪点）
    # 曲线 / LUT（全量——参与输出）
    # v5.2: R2 默认关闭（R2_ENABLE=False），色域外交给 B2A 自带的 roll-off 软压缩。
    # v5.7: RGB 源的提亮已在上面 RGB 域做过（apply_rgb_add_curve），这里不再走 Lab 曲线；
    #       只剩「关掉 RGB_ADD_CURVE 时回退旧路径」这一种情况。
    lab_c = lab0 if (is_cmyk or _rgb_lighten) else bf.apply_curve(lab0)
    if R2_ENABLE:
        # R2 判断（采样）
        c0_s = kb.lab_to_cmyk(lab_s)
        dg_s = np.linalg.norm(kb._cmyk2lab(c0_s) - lab_s, axis=1)
        de_gt5 = 100 * float((dg_s > 5).mean())
        if de_gt5 > 5:
            lab_c = bf.partial_compress(lab_c, k=0.5)
    # E 方案固定低饱和 LUT（强增黑），交给逐像素判据收敛；其余照旧按分流选表
    sep = _get_lut(LUT_PATH if use_e else (LUT_PATH_HI if use_hi else LUT_PATH))
    out = sep.transform(lab_c)
    # K 不倒退（E 方案）：LUT 相对原图把 K 砍了就保留原像素
    if use_e:
        try:
            out = _k_no_regress(out, src_cmyk, scale=_src_scale)
        except Exception:
            use_e = False
    # 纯 K 软保护（方案 2，只对 CMYK 源；RGB 源没有「原 K」，src_cmyk 为 None）
    if src_cmyk is not None and PURE_K_PROTECT:
        try:
            out = _pure_k_blend(out, src_cmyk, protect_v=_protect_v, pk_band=_pk_band, scale=_src_scale)
        except Exception:
            pass
    # ΔE 保险丝：放在**全部保护之后**，一次全图回读覆盖 LUT + K不倒退 + 纯K 的全部改动。
    # 必须**全图**复查，不能只查「被混合过的像素」—— 实测 p3 有 4.44% 的像素没被混合
    # 但 ΔE 2.86，那是 LUT 插值误差，全靠这一步兜住。代价：一次全量 A2B（14MP 约 1.5s）。
    # v1.3.1：旧实现在 pure-K 保护之前熔断，pure-K 过渡带引入的偏差不再受保护（B8）。
    if use_e and E_DE_FUSE is not None:
        try:
            de_fuse = np.linalg.norm(kb._cmyk2lab(out) - lab_c, axis=1)
            bad = de_fuse > E_DE_FUSE
            if bad.any():
                c_fb = np.asarray(src_cmyk, np.float32).reshape(-1, 4) * np.float32(1.0 / 255.0)
                out[bad] = c_fb[bad]
        except Exception:
            if info_out is not None:
                info_out['de_fuse_failed'] = True
    if info_out is not None:
        info_out['use_e'] = bool(use_e)
        info_out['icc_family'] = fam
    # 回读 de（采样）
    out_s = out.reshape(H, W, 4)[ys][:, xs].reshape(-1, 4)
    lab_c_s = lab_c.reshape(H, W, 3)[ys][:, xs].reshape(-1, 3)
    lab_out_s = kb._cmyk2lab(out_s)
    de_s = np.linalg.norm(lab_out_s - lab_c_s, axis=1)
    # E 方案（同族 CMYK）实际固定 lo LUT；use_hi 必须随实际路径返回，
    # 否则输出前缀/报告会误标为 hi（彩度优先）与实际处理不符。
    return out, float(de_s.mean()), float(de_s.max()), float(ratio), bool(use_hi and not use_e)


_DITHER_BLOCK = 256       # 行分块：峰值内存 O(W*block)，不再整图 float64


def _dither8(cmyk01, H, W):
    """float CMYK (N,4) → 8bit (H,W,4)，带 Bayer 8×8 有序抖动。

    v4.8: 之前 save_jpg/save_psd 直接 round，SKILL 里写的抖动其实没生效——这里补上。
    v1.3.1：8×8 阈值常量按通道相位预计算一次（旧实现每次 np.tile 出 H×W 的 float64，
    12.8MP ≈100MB，再乘 64/65535 四通道循环）；并按 256 行分块控制峰值内存。
    数学与 kboost.quantize_dither 逐位相同：floor(clip(v)*65535/257 + frac)，
    frac = ((Bayer+phase[ch]) % 64 + 0.5) / 64（四通道不同相位，避免网点同相）。
    """
    v = np.asarray(cmyk01, np.float32).reshape(-1, 4)
    v16 = np.clip(v, 0.0, 1.0) * np.float32(65535.0)
    out = np.empty((H, W, 4), np.uint8)
    rows8 = np.arange(H) % 8
    cols8 = np.arange(W) % 8
    for y0 in range(0, H, _DITHER_BLOCK):
        y1 = min(H, y0 + _DITHER_BLOCK)
        bh = y1 - y0
        rr = rows8[y0:y1][:, None]
        for ch in range(4):
            frac = _BAYER_FRAC8_ALL[ch][rr, cols8[None, :]] * 257.0   # (bh, W) float64
            d16 = v16[y0 * W:y1 * W, ch].reshape(bh, W).astype(np.float64) + frac
            out[y0:y1, :, ch] = np.clip(np.floor(d16 / 257.0), 0, 255).astype(np.uint8)
    return out


def save_jpg(cmyk01, H, W, path, dpi=300, icc=None, dither=True):
    c8 = (_dither8(cmyk01, H, W) if dither
          else (np.clip(np.asarray(cmyk01, np.float32), 0, 1) * 255.0).round().astype(np.uint8).reshape(H, W, 4))
    Image.fromarray(c8, 'CMYK').save(path, 'JPEG', quality=100, subsampling=0,
                                     icc_profile=icc or jicc(), dpi=(dpi, dpi))


def _save_psd_via_ps(cmyk01, alpha, H, W, path):
    """[回退] 用 Photoshop 脚本合成透明 PSD。
    流程：CMYK TIFF + alpha PNG → PS 脚本：新建 alpha 通道 → 载入选区 → 反选清除 → 存 PSD。
    只在内置写入器失败时调用（正常流程不需要启动 PS）。"""
    import subprocess, tempfile, time
    if not _ps_available():
        raise RuntimeError('输出透明 PSD 需要 Photoshop（pytoshop 方案 PS 打开错色，已弃用）')
    tmpdir = tempfile.mkdtemp(prefix='psd_')
    tif = os.path.join(tmpdir, 'c.tif')
    png = os.path.join(tmpdir, 'a.png')
    jsx = os.path.join(tmpdir, 'make.jsx')
    c8 = _dither8(cmyk01, H, W)
    import tifffile
    tifffile.imwrite(tif, c8, photometric='separated', compression='lzw',
                     extratags=[(34675, 'B', len(jicc()), jicc(), False)])
    Image.fromarray(np.asarray(alpha, np.uint8).reshape(H, W)).save(png)
    jsx_src = (
        "#target photoshop\n"
        "app.displayDialogs = DialogModes.NO;\n"
        "var a = app.open(new File('%s'));\n"
        "a.selection.selectAll(); a.selection.copy(); a.close(SaveOptions.DONOTSAVECHANGES);\n"
        "var doc = app.open(new File('%s'));\n"
        "if (doc.activeLayer.isBackgroundLayer) { doc.activeLayer.isBackgroundLayer = false; }\n"
        "var ch = doc.channels.add();\n"
        "doc.activeChannels = [ch];\n"
        "doc.paste(); doc.selection.deselect();\n"
        "doc.activeChannels = [doc.channels[0], doc.channels[1], doc.channels[2], doc.channels[3]];\n"
        "doc.selection.load(ch, SelectionType.REPLACE);\n"
        "doc.selection.invert();\n"
        "doc.selection.clear(); doc.selection.deselect();\n"
        "ch.remove();\n"
        "var opt = new PhotoshopSaveOptions(); opt.layers = true; opt.embedColorProfile = true;\n"
        "doc.saveAs(new File('%s'), opt, true, Extension.LOWERCASE);\n"
        "doc.close(SaveOptions.DONOTSAVECHANGES);\n"
        "'OK';\n"
    ) % (png.replace('\\', '/'), tif.replace('\\', '/'), path.replace('\\', '/'))
    open(jsx, 'w', encoding='utf-8').write(jsx_src)
    script = ("$app = New-Object -ComObject Photoshop.Application;"
              "$app.Visible=$false; $app.DisplayDialogs=3;"
              "$r = $app.DoJavaScriptFile('%s'); $app.Quit(); $r" % jsx.replace("'", "''"))
    last = None
    for attempt in range(2):
        try:
            with _PS_LOCK:
                r = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass',
                                    '-Command', script], capture_output=True, text=True,
                                   encoding='utf-8', errors='replace', timeout=120)
            if os.path.exists(path):
                break
            last = (r.stderr or r.stdout or '')[:300]
        except Exception as e:
            last = repr(e)
        time.sleep(4)
    for f in (tif, png, jsx):
        try:
            os.remove(f)
        except Exception:
            pass
    if not os.path.exists(path):
        # 清理可能卡住的 PS 实例
        try:
            subprocess.run(['powershell.exe', '-NoProfile', '-Command',
                            'Get-Process Photoshop -ErrorAction SilentlyContinue | Stop-Process -Force'],
                           capture_output=True, text=True, timeout=20)
        except Exception:
            pass
        raise RuntimeError('PS 生成透明 PSD 失败: %s' % last)


def save_psd(cmyk01, alpha, H, W, path, dpi=300, icc=None, dither=True):
    """写 CMYK+透明图层 PSD：默认用内置写入器 psdwrite（完全不启动 Photoshop）。
    只有写入器异常时才回退到 PS 脚本（_save_psd_via_ps）。"""
    try:
        import psdwrite
        cmyk8 = (_dither8(cmyk01, H, W) if dither
                 else (np.clip(np.asarray(cmyk01, np.float32), 0, 1) * 255.0).round().astype(np.uint8).reshape(H, W, 4))
        alpha = np.asarray(alpha).reshape(H, W)
        psdwrite.write_psd(path, cmyk8, alpha, icc or jicc(), compress=1, dpi=dpi)
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return
        raise RuntimeError('写入器输出为空')
    except Exception as e:
        err = repr(e)
        print('[psdwrite] 回退 PS：%s' % err, flush=True)
    _save_psd_via_ps(cmyk01, alpha, H, W, path)


def save_tif16(cmyk01, H, W, path, dpi=300, icc=None):
    """写 16bit CMYK TIFF（tifffile；不降位，无透明图的 16bit 输出）。

    photometric=separated = CMYK；样本 16bit；ICC 写 tag 34675；DPI 写 resolution 标签。
    无压缩（16bit 印刷交付常见体积，换取不依赖 imagecodecs 的读写路径）。
    """
    import tifffile
    a = np.asarray(cmyk01, np.float32).reshape(H, W, 4)
    arr = np.clip(a * np.float32(65535.0), 0.0, 65535.0).round().astype(np.uint16)
    extratags = []
    if icc:
        extratags.append((34675, 'B', int(len(icc)), icc, False))
    kw = dict(photometric='separated', planarconfig='contig', compression=None)
    if dpi and float(dpi) > 1:
        kw['resolution'] = (float(dpi), float(dpi))
        kw['resolutionunit'] = 'INCH'
    if extratags:
        kw['extratags'] = extratags
    tifffile.imwrite(path, arr, **kw)


def save_psd16(cmyk01, alpha, H, W, path, dpi=300, icc=None):
    """写 16bit CMYK+透明 PSD（内置 psdwrite，16bit 不降位）。"""
    import psdwrite
    a = np.asarray(cmyk01, np.float32).reshape(H, W, 4)
    cmyk16 = np.clip(a * np.float32(65535.0), 0.0, 65535.0).round().astype(np.uint16)
    a16 = np.asarray(alpha)
    if a16.dtype != np.uint16:
        a16 = (np.clip(a16.astype(np.float32), 0.0, 255.0) * np.float32(257.0)).round().astype(np.uint16)
    psdwrite.write_psd16(path, cmyk16, a16.reshape(H, W), icc or jicc(), dpi=dpi)


def _src_dpi(src, default=300.0):
    """读源图 DPI（PSD 解析 resource 1005，其余用 PIL）；读不到按 300。"""
    try:
        if src.lower().endswith('.psd'):
            import psdread
            d = psdread.read_dpi(src)
            return float(d) if (d and d > 1) else float(default)
        with Image.open(src) as im:
            d = im.info.get('dpi')
            if d and d[0] and d[0] > 1:
                return float(d[0])
    except Exception:
        pass
    return float(default)


def process_file(src, outdir, prefix='', progress=None, use_ps=False, out_stem=None,
                 prefix_hi=None, low_sat_ratio=None, cfg=None):
    """处理单个文件。返回 dict(ok/err, out, transparent, de_mean, de_max, ratio, use_hi, warns)。
    prefix: 低饱和路径的输出前缀；prefix_hi: 高饱和路径的前缀（None 时沿用 prefix）。
    cfg: 可选 `config.BoostConfig`；不给时全部回退模块常量（旧行为不变）。"""
    name = os.path.basename(src)
    stem = out_stem if out_stem else os.path.splitext(name)[0]
    rgb, alpha, icc, warns, is_cmyk, src_lab, src_cmyk, src_icc, src_lab_full = load_image(src, use_ps=use_ps)
    H, W = rgb.shape[:2]
    info = {}
    trans = has_transparency(alpha)
    if progress:
        progress('处理中: %s (%dx%d%s%s)' % (name, W, H, ' 有透明' if trans else '',
                                       ' CMYK源(不曲线)' if is_cmyk else ''))
    # CMYK 源：不做重分色 —— 原图 CMYK 已经是印刷分色，绕 Lab 重算只会丢失它自己的 K/降不了 TAC
    # （NOT_RESEPARATE_CMYK 目前恒为 False，保留为调试分支）
    if src_cmyk is not None and NOT_RESEPARATE_CMYK:
        cmyk = np.asarray(src_cmyk, np.float32) * np.float32(1.0 / 255.0)
        thr_v = LOW_SAT_RATIO if low_sat_ratio is None else float(low_sat_ratio)
        if cfg is not None and low_sat_ratio is None:
            thr_v = cfg.split_threshold
        try:
            ratio, use_hi = _split_ratio(
                src_lab, thr_v, color_c_thr=(cfg.color_c_thr if cfg is not None else None))
        except Exception:
            ratio, use_hi = 1.0, False
        de_m = de_x = 0.0
        out_icc = src_icc or jicc()
        dither = False
        warns.append('CMYK 源：取消重分色，原样输出（TAC 与 ΔE 均不变）')
    else:
        cmyk, de_m, de_x, ratio, use_hi = process_colors(
            rgb, icc, is_cmyk=is_cmyk, src_lab_samp=src_lab,
            low_sat_ratio=low_sat_ratio, src_cmyk=src_cmyk, src_lab_full=src_lab_full,
            src_icc=src_icc, info_out=info, cfg=cfg)
        out_icc = jicc()
        dither = (cfg.bayer_dither if cfg is not None else True)
        if info.get('use_e'):
            fam_txt = ('%.3f' % info['icc_family']) if info.get('icc_family') is not None else '?'
            warns.append('E 方案：同族 CMYK 源，固定低饱和 LUT + 逐像素 K 不倒退'
                         '（源 ICC 与 Japan 的 A2B 中位差 %s）' % fam_txt)
        if info.get('source_lab_failed'):
            warns.append('警告：源 ICC 的 A2B 失败，已退回 RGB 近似路径（E 方案未启用）')
        if info.get('de_fuse_failed'):
            warns.append('警告：ΔE 保险丝回读异常，本图未做全图熔断')
    pre = prefix_hi if (use_hi and prefix_hi is not None) else prefix
    os.makedirs(outdir, exist_ok=True)
    _is16 = np.asarray(rgb).dtype == np.uint16      # 16bit 源：输出 16bit（不降位）
    if _is16:
        if trans:
            out = os.path.join(outdir, pre + stem + '.psd')
            save_psd16(cmyk, alpha, H, W, out, dpi=_src_dpi(src), icc=out_icc)
        else:
            out = os.path.join(outdir, pre + stem + '.tif')
            save_tif16(cmyk, H, W, out, dpi=_src_dpi(src), icc=out_icc)
    elif trans:
        out = os.path.join(outdir, pre + stem + '.psd')
        save_psd(cmyk, alpha, H, W, out, dpi=_src_dpi(src), icc=out_icc, dither=dither)
    else:
        out = os.path.join(outdir, pre + stem + '.jpg')
        save_jpg(cmyk, H, W, out, dpi=_src_dpi(src), icc=out_icc, dither=dither)
    return dict(ok=True, out=out, transparent=trans, de_mean=de_m, de_max=de_x,
                ratio=ratio, use_hi=use_hi, use_e=bool(info.get('use_e')),
                icc_family=info.get('icc_family'), warns=warns)


# ---------- 并行调度 ----------
def collect_files(paths):
    files = []
    for p in paths:
        if os.path.isdir(p):
            for f in sorted(os.listdir(p)):
                if f.lower().endswith(EXTS):
                    files.append(os.path.join(p, f))
        elif os.path.isfile(p) and p.lower().endswith(EXTS):
            files.append(p)
    return files


def _worker(task):
    src, out_stem, outdir, prefix, extra_warns, use_ps, display, prefix_hi, thr, cfg = task
    last = None
    # 偶发异常（首批并发冷启动时的竞态）自动重试一次；落盘是 os.replace 原子的，重试安全
    for _attempt in (1, 2):
        try:
            r = process_file(src, outdir, prefix, use_ps=use_ps, out_stem=out_stem,
                             prefix_hi=prefix_hi, low_sat_ratio=thr, cfg=cfg)
            return dict(file=display or src, ok=True, out=r['out'], transparent=r['transparent'],
                        de_mean=r['de_mean'], de_max=r['de_max'],
                        ratio=r.get('ratio', 0.0), use_hi=r.get('use_hi', False),
                        warns=list(extra_warns) + r.get('warns', []))
        except Exception as e:
            last = e
    return dict(file=display or src, ok=False, err=repr(last), warns=list(extra_warns))


def _estimate_px(path):
    try:
        if path.lower().endswith('.psd'):
            import psdread
            H, W = psdread.read_size(path)
            return int(H) * int(W)
        im = Image.open(path)
        return int(im.width) * int(im.height)
    except Exception:
        return 0


def process_files_parallel(files, outdir, prefix='', max_workers=MAX_WORKERS, progress=None, use_ps=False,
                           prefix_hi=None, low_sat_ratio=None, cfg=None):
    """自动并行调度：≤30MP 线程池（8 线程，12GB 预算自动降并发），>30MP 串行。
    CMYK 模式 PSD 由 load_image 内置读取器直读合成图（不经 PS）。
    prefix: 低饱和前缀；prefix_hi: 高饱和前缀。
    low_sat_ratio: 0..1 分流阈值（None=默认 0.475）。
    cfg: 可选 config.BoostConfig（None = 沿用模块级常量，旧行为）。
    progress(done, total, name)。返回 results。"""
    from concurrent.futures import ThreadPoolExecutor, as_completed

    # CMYK 模式 PSD 不再需要 PS 批量拼合：load_image 的内置读取器直读合成图（与 PS flatten 逐像素一致）
    normal = list(files)
    thr = None if low_sat_ratio is None else float(low_sat_ratio)

    # 构建任务：(src, out_stem, outdir, prefix, extra_warns, use_ps, display, prefix_hi, thr, cfg)
    tasks = []
    for f in normal:
        tasks.append((f, os.path.splitext(os.path.basename(f))[0], outdir, prefix, [], False, None,
                      prefix_hi, thr, cfg))

    # 4) 小文件并行 / 大文件串行
    total = len(tasks)
    results = []
    done = 0

    def _collect(r):
        nonlocal done
        results.append(r)
        done += 1
        if progress:
            progress(done, total, os.path.basename(r['file']))

    px = [_estimate_px(t[0]) for t in tasks]
    small, big = [], []
    for t, p in zip(tasks, px):
        (small if p <= SMALL_PX else big).append((t, p))
    if len(small) >= 2:
        # 按内存预算自动降并发：单张峰值实测 ≈170 B/px（开发 GPU 路径）/ 360 B/px（发布纯 CPU）。
        # v1.3.1：旧值 55 B/px 低估 3~6.5 倍，8 线程 24MP 实占 30~70GB 会 OOM。
        bpp = peak_bytes_per_px()
        est = sorted((p * bpp for _, p in small), reverse=True)
        workers = min(max_workers, len(small))
        while workers > 1 and sum(est[:workers]) > MEM_BUDGET:
            workers -= 1
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futs = {ex.submit(_worker, t): t for t, _ in small}
            for fut in as_completed(futs):
                _collect(fut.result())
    else:
        for t, _ in small:
            _collect(_worker(t))
    for t, _ in big:
        _collect(_worker(t))
    return results


if __name__ == '__main__':
    # 命令行测试：python core.py <输出目录> <前缀可为空> <文件...>
    import sys as _s
    outdir = _s.argv[1] if len(_s.argv) > 1 else os.path.join(HERE, 'out')
    prefix = _s.argv[2] if len(_s.argv) > 2 else ''
    for p in collect_files(_s.argv[3:]):
        try:
            r = process_file(p, outdir, prefix, progress=print)
            print('  ->', r['out'], 'transparent=%s de=%.3f/%.2f' % (r['transparent'], r['de_mean'], r['de_max']))
        except Exception as e:
            print('  ERR', p, repr(e))
