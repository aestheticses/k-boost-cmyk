# -*- coding: utf-8 -*-
"""lcms2 16 位封装：sRGB / Lab / CMYK 转换。"""
import ctypes, os, sys
import numpy as np


def _dll_candidates():
    cands = []
    here = os.path.dirname(os.path.abspath(__file__))
    mp = getattr(sys, '_MEIPASS', '')
    # 开发时 dll 在 scripts/ 本身；打包后本模块在 _internal/、dll 在 _internal/scripts/
    bases = [here, os.path.join(here, 'scripts')]
    if mp:
        bases += [mp, os.path.join(mp, 'scripts')]
    if getattr(sys, 'frozen', False):
        exe_dir = os.path.dirname(sys.executable)
        bases += [exe_dir, os.path.join(exe_dir, 'scripts')]
    for d in bases:
        if d:
            cands += [os.path.join(d, 'liblcms2-2.dll'), os.path.join(d, 'lcms2.dll')]
    cands += [
        r'D:\program files\GIMP 3\bin\liblcms2-2.dll',
        r'D:\program files\Corel\CorelDRAW Graphics Suite 2020\Programs64\lcms2.dll',
        r'D:\program files\JianyingPro\11.7.0.14652\lcms2.dll',
    ]
    return cands

PT_RGB, PT_CMYK, PT_Lab, PT_XYZ = 4, 6, 10, 9
CS = lambda x: x << 16
CH = lambda x: x << 3
BY = lambda x: x
TYPE_RGB8 = CS(PT_RGB) | CH(3) | BY(1)
TYPE_RGB16 = CS(PT_RGB) | CH(3) | BY(2)
TYPE_LAB8 = CS(PT_Lab) | CH(3) | BY(1)
TYPE_LAB16 = CS(PT_Lab) | CH(3) | BY(2)
TYPE_CMYK8 = CS(PT_CMYK) | CH(4) | BY(1)
TYPE_CMYK16 = CS(PT_CMYK) | CH(4) | BY(2)
INTENT_REL = 1
FLAGS_BPC = 0x2000


def _load():
    for p in _dll_candidates():
        if os.path.exists(p):
            if hasattr(os, 'add_dll_directory'):
                os.add_dll_directory(os.path.dirname(p))
            try:
                return ctypes.CDLL(p), p
            except OSError:
                continue
    raise RuntimeError('lcms2 dll not found')


class LCMS:
    def __init__(self):
        self.lib, self.dll_path = _load()
        L = self.lib
        L.cmsOpenProfileFromFile.restype = ctypes.c_void_p
        L.cmsOpenProfileFromFile.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
        L.cmsCreateLab4Profile.restype = ctypes.c_void_p
        L.cmsCreateLab4Profile.argtypes = [ctypes.c_void_p]
        L.cmsCreateTransform.restype = ctypes.c_void_p
        L.cmsCreateTransform.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p,
                                         ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32]
        L.cmsDoTransform.restype = None
        L.cmsDoTransform.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32]
        L.cmsDeleteTransform.restype = None
        L.cmsDeleteTransform.argtypes = [ctypes.c_void_p]
        L.cmsCloseProfile.restype = ctypes.c_int
        L.cmsCloseProfile.argtypes = [ctypes.c_void_p]
        L.cmsGetProfileInfoASCII.restype = ctypes.c_uint32
        L.cmsGetProfileInfoASCII.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_char_p,
                                             ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        L.cmsGetColorSpace.restype = ctypes.c_uint32
        L.cmsGetColorSpace.argtypes = [ctypes.c_void_p]
        self.h_lab = L.cmsCreateLab4Profile(None)
        self._profiles = []
        self._xforms = []

    def open(self, path):
        h = self.lib.cmsOpenProfileFromFile(path.encode('utf-8'), b'r')
        if not h:
            raise RuntimeError('open profile failed: ' + path)
        self._profiles.append(h)
        return h

    def desc(self, h):
        buf = ctypes.create_string_buffer(256)
        self.lib.cmsGetProfileInfoASCII(h, 0, b'en', b'US', buf, 256)
        return buf.value.decode('utf-8', 'replace')

    def color_space(self, h):
        sig = self.lib.cmsGetColorSpace(h)
        return {0x52474220: 'RGB', 0x434D594B: 'CMYK', 0x47524159: 'GRAY',
                0x4C616220: 'LAB', 0x58595A20: 'XYZ'}.get(sig, '0x%08X' % sig)

    def xform(self, src, sfmt, dst, dfmt, intent=INTENT_REL, flags=0):
        t = self.lib.cmsCreateTransform(src, sfmt, dst, dfmt, intent, flags)
        if not t:
            raise RuntimeError('create transform failed 0x%X->0x%X' % (sfmt, dfmt))
        self._xforms.append(t)
        return t

    def apply(self, t, arr, out_ch):
        a = np.ascontiguousarray(arr, dtype=np.uint16)
        out = np.empty((a.shape[0], out_ch), dtype=np.uint16)
        self.lib.cmsDoTransform(t, a.ctypes.data_as(ctypes.c_void_p),
                                out.ctypes.data_as(ctypes.c_void_p), a.shape[0])
        return out

    def close(self):
        for t in self._xforms:
            self.lib.cmsDeleteTransform(t)
        for p in self._profiles:
            self.lib.cmsCloseProfile(p)
        self.lib.cmsCloseProfile(self.h_lab)


# ---- 编码换算 ----
def lab16_to_float(lab16):
    # v4.7: 输出 float32（下游全是 float32 消费：曲线查表 / LUT / ΔE 回读）。
    # 15MP 图省 180MB，8 线程批量时省 1.4GB 峰值。
    f = np.asarray(lab16).astype(np.float32)
    return np.stack([f[..., 0] * (100.0 / 65535.0),
                     f[..., 1] * (255.0 / 65535.0) - 128.0,
                     f[..., 2] * (255.0 / 65535.0) - 128.0], -1)


def float_to_lab16(lab):
    return np.stack([np.clip(lab[..., 0] * 65535.0 / 100.0, 0, 65535),
                     np.clip((lab[..., 1] + 128.0) * 65535.0 / 255.0, 0, 65535),
                     np.clip((lab[..., 2] + 128.0) * 65535.0 / 255.0, 0, 65535)],
                    -1).round().astype(np.uint16)


def cmyk16_to_float(c):
    return c.astype(np.float64) / 65535.0


def float_to_cmyk16(c):
    return np.clip(c * 65535.0, 0, 65535).round().astype(np.uint16)
