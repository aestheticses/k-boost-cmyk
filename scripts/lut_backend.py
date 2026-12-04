# -*- coding: utf-8 -*-
"""LUT 三线性插值后端：PyTorch（GPU）优先，numpy 回退。

同一份插值逻辑两套实现，设备自动探测：
  - NVIDIA CUDA
  - AMD ROCm（PyTorch 的 ROCm 版把 HIP 映射成 cuda，代码不用改）
  - Intel XPU / 华为 NPU（装了对应 torch 发行版时）
  - 都没有 → numpy（沿用原来的 float32 + 线性索引实现）

调用方不需要关心设备：`LutBackend.transform(lab)` 的输入输出与 numpy 版完全一致。
GPU 路径对小图不划算（启动开销），低于 min_pixels 自动走 numpy。
"""
import os
import threading
import numpy as np

_DEV_CACHE = {}

# 环境变量 KBOOST_NO_GPU=1 强制走 numpy（对照测试 / 显存不够 / GPU 驱动异常时用）
FORCE_CPU = os.environ.get('KBOOST_NO_GPU', '') not in ('', '0', 'false', 'False')


def pick_device():
    """返回 (torch_module, device) 或 (None, None)。结果缓存。"""
    if FORCE_CPU:
        return None, None
    if 'v' in _DEV_CACHE:
        return _DEV_CACHE['v']
    torch = None
    dev = None
    try:
        import torch as _t
        torch = _t
    except Exception:
        torch = None
    if torch is not None:
        try:
            if torch.cuda.is_available():
                dev = torch.device('cuda')
        except Exception:
            pass
        if dev is None:
            for api in ('xpu', 'npu'):
                try:
                    m = getattr(torch, api, None)
                    if m is not None and m.is_available():
                        dev = torch.device(api)
                        break
                except Exception:
                    pass
    _DEV_CACHE['v'] = (torch, dev)
    return torch, dev


def device_desc():
    torch, dev = pick_device()
    if torch is None:
        return 'numpy (CPU)'
    if dev is None:
        return 'torch 已装但无可用 GPU → numpy (CPU)'
    try:
        name = torch.cuda.get_device_name(0) if dev.type == 'cuda' else str(dev)
    except Exception:
        name = str(dev)
    return '%s (%s)' % (dev.type, name)


class LutBackend:
    def __init__(self, lut, Lg, ag, bg, min_pixels=4_000_000, max_chunk=8_000_000):
        """lut: (n,n,n,4) float32；Lg/ag/bg: 各轴网格。"""
        self.n = int(len(Lg))
        self.Lg0, self.Lg1 = float(Lg[0]), float(Lg[-1])
        self.ag0, self.ag1 = float(ag[0]), float(ag[-1])
        self.bg0, self.bg1 = float(bg[0]), float(bg[-1])
        self.min_pixels = int(min_pixels)
        self.max_chunk = int(max_chunk)
        self.lut_np = np.ascontiguousarray(np.asarray(lut, np.float32).reshape(-1, 4))
        self._lock = threading.Lock()
        self.torch, self.dev = pick_device()
        self.g_lut = None
        if self.torch is not None:
            try:
                self.g_lut = self.torch.from_numpy(self.lut_np).to(self.dev)
            except Exception:
                self.torch, self.dev = None, None
                self.g_lut = None

    # ---------- numpy ----------
    def _numpy(self, lab):
        n = self.n
        lut = self.lut_np
        lab = np.asarray(lab, dtype=np.float32)
        Li = np.clip((lab[:, 0] - self.Lg0) / (self.Lg1 - self.Lg0) * (n - 1), 0, n - 1.001)
        ai = np.clip((lab[:, 1] - self.ag0) / (self.ag1 - self.ag0) * (n - 1), 0, n - 1.001)
        bi = np.clip((lab[:, 2] - self.bg0) / (self.bg1 - self.bg0) * (n - 1), 0, n - 1.001)
        l0 = np.floor(Li).astype(np.int32)
        a0 = np.floor(ai).astype(np.int32)
        b0 = np.floor(bi).astype(np.int32)
        fl = (Li - l0).astype(np.float32)
        fa = (ai - a0).astype(np.float32)
        fb = (bi - b0).astype(np.float32)
        base = (l0 * n + a0) * n + b0
        n2 = n * n
        w000 = ((1 - fl) * (1 - fa) * (1 - fb))[:, None]
        w100 = (fl * (1 - fa) * (1 - fb))[:, None]
        w010 = ((1 - fl) * fa * (1 - fb))[:, None]
        w001 = ((1 - fl) * (1 - fa) * fb)[:, None]
        w110 = (fl * fa * (1 - fb))[:, None]
        w101 = (fl * (1 - fa) * fb)[:, None]
        w011 = ((1 - fl) * fa * fb)[:, None]
        w111 = (fl * fa * fb)[:, None]
        return (lut[base] * w000 + lut[base + n2] * w100 + lut[base + n] * w010 +
                lut[base + 1] * w001 + lut[base + n2 + n] * w110 +
                lut[base + n2 + 1] * w101 + lut[base + n + 1] * w011 +
                lut[base + n2 + n + 1] * w111)

    # ---------- torch ----------
    def _torch_chunk(self, t, x):
        n = self.n
        Li = t.clamp((x[:, 0] - self.Lg0) / (self.Lg1 - self.Lg0) * (n - 1), 0, n - 1.001)
        ai = t.clamp((x[:, 1] - self.ag0) / (self.ag1 - self.ag0) * (n - 1), 0, n - 1.001)
        bi = t.clamp((x[:, 2] - self.bg0) / (self.bg1 - self.bg0) * (n - 1), 0, n - 1.001)
        l0 = t.floor(Li).to(t.int64)
        a0 = t.floor(ai).to(t.int64)
        b0 = t.floor(bi).to(t.int64)
        fl = (Li - l0.to(t.float32)).unsqueeze(1)
        fa = (ai - a0.to(t.float32)).unsqueeze(1)
        fb = (bi - b0.to(t.float32)).unsqueeze(1)
        base = (l0 * n + a0) * n + b0
        lut = self.g_lut
        n2 = n * n
        w000 = (1 - fl) * (1 - fa) * (1 - fb)
        w100 = fl * (1 - fa) * (1 - fb)
        w010 = (1 - fl) * fa * (1 - fb)
        w001 = (1 - fl) * (1 - fa) * fb
        w110 = fl * fa * (1 - fb)
        w101 = fl * (1 - fa) * fb
        w011 = (1 - fl) * fa * fb
        w111 = fl * fa * fb
        return (lut[base] * w000 + lut[base + n2] * w100 + lut[base + n] * w010 +
                lut[base + 1] * w001 + lut[base + n2 + n] * w110 +
                lut[base + n2 + 1] * w101 + lut[base + n + 1] * w011 +
                lut[base + n2 + n + 1] * w111)

    def _torch(self, lab):
        t = self.torch
        lab = np.asarray(lab, dtype=np.float32)
        parts = []
        with self._lock:
            for s in range(0, len(lab), self.max_chunk):
                chunk = np.ascontiguousarray(lab[s:s + self.max_chunk])
                x = t.from_numpy(chunk).to(self.dev, non_blocking=True)
                out = self._torch_chunk(t, x)
                parts.append(out.to('cpu').numpy())
        return parts[0] if len(parts) == 1 else np.concatenate(parts, 0)

    # ---------- 统一入口 ----------
    def transform(self, lab):
        if self.torch is not None and len(lab) >= self.min_pixels:
            try:
                return self._torch(lab)
            except Exception:
                return self._numpy(lab)
        return self._numpy(lab)
