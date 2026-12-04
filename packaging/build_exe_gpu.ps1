# 构建**自用 GPU 版** exe（不发布）：允许运行时从本机 site-packages 借用 torch。
# 与发布版 build_exe.ps1 的区别：用 pyinstaller_gpu.spec（不带 no_gpu_probe.txt 标记，
# 并额外打包外部 torch 需要的标准库模块），产物名 k-boost-cmyk-gpu.exe，输出到 dist_gpu。
#
# 用法（在仓库根目录执行）：
#   powershell -ExecutionPolicy Bypass -File packaging\build_exe_gpu.ps1
$ErrorActionPreference = 'Stop'
$ROOT = Split-Path -Parent $PSScriptRoot
Set-Location $ROOT

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw '找不到 python，请先安装 Python 3.10+ 并加入 PATH' }

# 清旧产物，避免把上一次的 exe 当成本次构建结果
$old = Join-Path $ROOT 'dist_gpu\k-boost-cmyk-gpu.exe'
if (Test-Path $old) { Remove-Item -LiteralPath $old -Force; Write-Host "已删除旧 exe：$old" }

Write-Host "构建自用 GPU 版 exe（不内置 torch；运行时借用本机 torch）..." -ForegroundColor Cyan
& python -m PyInstaller --noconfirm --clean `
    --distpath "$ROOT\dist_gpu" `
    --workpath "$ROOT\build_gpu" `
    "$PSScriptRoot\pyinstaller_gpu.spec"

$exe = Join-Path $ROOT 'dist_gpu\k-boost-cmyk-gpu.exe'
if (Test-Path $exe) {
    $mb = [math]::Round((Get-Item $exe).Length / 1MB, 2)
    Write-Host "完成：$exe  ($mb MB)" -ForegroundColor Green
    Write-Host "运行时若本机有匹配版本（Python 3.12）的 torch+CUDA 则自动加速，否则纯 CPU。" -ForegroundColor Yellow
} else {
    throw '构建失败：没找到 dist_gpu\k-boost-cmyk-gpu.exe'
}
