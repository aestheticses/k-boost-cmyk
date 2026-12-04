# 构建开源版 GUI exe（不含 ICC / LUT）
# 用法：在仓库根目录执行  powershell -ExecutionPolicy Bypass -File packaging\build_exe.ps1
$ErrorActionPreference = 'Stop'
$ROOT = Split-Path -Parent $PSScriptRoot
Set-Location $ROOT

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw '找不到 python，请先安装 Python 3.10+ 并加入 PATH' }

Write-Host "构建 k-boost-cmyk GUI exe（不含 ICC/LUT）..." -ForegroundColor Cyan
& python -m PyInstaller --noconfirm --clean `
    --distpath "$ROOT\dist" `
    --workpath "$ROOT\build" `
    "$PSScriptRoot\pyinstaller.spec"

$exe = Join-Path $ROOT 'dist\k-boost-cmyk.exe'
if (Test-Path $exe) {
    $mb = [math]::Round((Get-Item $exe).Length / 1MB, 2)
    Write-Host "完成：$exe  ($mb MB)" -ForegroundColor Green
    Write-Host "首次运行：选目标 CMYK ICC → 构建 LUT（约 12 分钟）→ 转换。" -ForegroundColor Yellow
} else {
    throw '构建失败：没找到 dist\k-boost-cmyk.exe'
}
