# -*- coding: utf-8 -*-
"""sRGB → Lab 的 numpy 快速实现（替代 lcms 的逐像素 ICC 变换）。

用途：RGB 源图的 sRGB→Lab 是全量计算（15MP 约 1s），而 sRGB 是解析定义的颜色空间，
用 numpy 直接算比逐像素走 ICC 变换快一个数量级；精度也比 lcms 的 16bit 量化更好。

只适用于 **sRGB** 输入。源图带非 sRGB profile（Adobe RGB / ProPhoto 等）时必须回退 lcms。
"""
import numpy as np

# IEC 61966-2-1 sRGB → XYZ (D65)，与 lcms 内置 sRGB profile 用同一组矩阵
_M_RGB2XYZ = np.array([
    [0.4124564, 0.3575761, 0.1804375],
    [0.2126729, 0.7151522, 0.0721750],
    [0.0193339, 0.1191920, 0.9503041],
], dtype=np.float32)

# ICC 的 PCS 是 **D50** Lab（不是 D65）：lcms 输出的是 D50，
# 所以这里必须先做 Bradford 色适应 D65→D50，否则饱和色会差 3~4 ΔE。
_M_BRADFORD_D65_D50 = np.array([
    [1.0478112, 0.0228866, -0.0501270],
    [0.0295424, 0.9904844, -0.0170491],
    [-0.0092345, 0.0150436, 0.7521316],
], dtype=np.float32)

_WHITE_D50 = np.array([0.96422, 1.00000, 0.82521], dtype=np.float32)
_EPS = 216.0 / 24389.0        # 0.008856
_KAPPA = 24389.0 / 27.0       # 903.3
# 合并成一个矩阵：sRGB(线性) → XYZ(D50)，少一次矩阵乘
_M_LIN2XYZ_D50 = (_M_RGB2XYZ.T.copy() @ _M_BRADFORD_D65_D50.T).astype(np.float32)


def srgb8_to_lab(rgb8):
    """(...,3) uint8 sRGB → (...,3) float32 Lab（**D50**，与 lcms/ICC 一致）。

    与 KBooster.rgb8_to_lab 的 lcms 路径等价，差异在 16bit 量化级别。
    """
    x = rgb8.astype(np.float32) * (1.0 / 255.0)
    # sRGB gamma 解码（分段）
    lin = np.where(x <= 0.04045, x * (1.0 / 12.92), ((x + 0.055) * (1.0 / 1.055)) ** 2.4)
    xyz = lin @ _M_LIN2XYZ_D50
    t = xyz * (1.0 / _WHITE_D50)
    tc = np.where(t > 0.0, t, 0.0)
    f = np.where(t > _EPS, np.cbrt(tc), (_KAPPA * t + 16.0) * (1.0 / 116.0))
    L = 116.0 * f[..., 1] - 16.0
    a = 500.0 * (f[..., 0] - f[..., 1])
    b = 200.0 * (f[..., 1] - f[..., 2])
    return np.stack([L, a, b], axis=-1).astype(np.float32)


def is_srgb_profile(icc_bytes):
    """判断嵌入 profile 是否 sRGB（可以走快速路径）。空 profile 视为 sRGB。"""
    if not icc_bytes:
        return True
    try:
        import io
        from PIL import ImageCms
        prof = ImageCms.ImageCmsProfile(io.BytesIO(icc_bytes))
        desc = (ImageCms.getProfileDescription(prof) or '').lower()
        return ('srgb' in desc) or ('iec61966' in desc) or ('iec 61966' in desc)
    except Exception:
        return False


class PchipCurve:
    """（已迁移到 pipeline.PchipCurve，这里保留兼容别名。）"""
    def __new__(cls, *a, **kw):
        from pipeline import PchipCurve as _P
        return _P(*a, **kw)
