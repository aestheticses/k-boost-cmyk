# Third-Party Notices

本工具（k-boost-cmyk）自身代码以 **GPL-3.0-or-later** 发布。它依赖以下第三方组件，
各自保留其原始许可；再分发本工具或其 EXE 时请保留本文件。

## 运行时依赖

| 组件 | 许可 | 用途 | 备注 |
|---|---|---|---|
| [NumPy](https://numpy.org/) | BSD-3-Clause | 数值计算（全部核心算法） | 必需 |
| [Pillow](https://python-pillow.org/) | HPND / MIT-CMU | 图片读写、JPEG/PSD 编码 | 必需 |
| [psd-tools](https://github.com/psd-tools/psd-tools) | MIT | PSD 解析（回退路径） | 必需 |
| [tifffile](https://github.com/cgohlke/tifffile) | BSD-3-Clause | TIFF 读写 | 必需 |
| [tkinterdnd2](https://github.com/Eliav2/tkinterdnd2) | MIT | GUI 拖放 | 仅 GUI |
| [LittleCMS 2](https://www.littlecms.com/) (`liblcms2-2.dll`) | MIT | ICC 色彩转换（16-bit） | 必需，仓库内附带 DLL |
| [PyTorch](https://pytorch.org/) | BSD-3-Clause | GPU 加速 LUT 插值 | **可选**，没有则自动用 NumPy |

## 不在本仓库中的内容（重要）

- **ICC profile**：本仓库**不包含任何** ICC 色彩配置文件。运行时需要你自己准备目标印刷条件的
  打印机 profile（例如 `JapanColor2001Coated.icc`、`USWebCoatedSWOP.icc`）。
  `Japan Color 2001 Coated` 的 profile 由 **Japan Printing Machinery Association (JPMA)**
  制定、**Adobe Systems Incorporated** 打包分发（`Copyright 2002 Adobe Systems, Inc.`），
  其分发受 Adobe Color Profile 许可约束。请从你的 Adobe/Corel 安装目录取用，或按 JPMA 渠道获取，
  并自行确认使用范围。
- **LUT（`*.npz`）**：LUT 是「用某个 ICC 计算出的分色结果表」，不包含 ICC 文件本身，
  但其数值来源于该 ICC。本仓库不附带 LUT——**用你自己的 ICC 现场构建**（见 README）。
- **sRGB profile**：程序默认使用操作系统的
  `C:\Windows\System32\spool\drivers\color\sRGB Color Space Profile.icm`（Windows 自带）；
  如果找不到，会在同目录 `scripts/` 下找 `sRGB Color Space Profile.icm`。

## 商标

Japan Color 是 JPMA 的商标/标准名；Photoshop、Adobe 是 Adobe Inc. 的商标。
本项目与上述机构无隶属或背书关系。
