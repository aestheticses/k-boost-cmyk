# 一键安装 k-boost-cmyk 到 DSH 技能目录（Windows PowerShell）
# 用法（不联网）：先拿到仓库（git clone 或解压 release zip），在仓库/解压目录里运行：
#   powershell -ExecutionPolicy Bypass -File install_skill.ps1
$ErrorActionPreference = 'Stop'
$src = Split-Path -Parent $MyInvocation.MyCommand.Path
if (-not (Test-Path (Join-Path $src 'SKILL.md'))) {
    throw "当前目录没有 SKILL.md——请在 k-boost-cmyk 仓库（或解压后的 release zip）目录里运行本脚本"
}
$dst = Join-Path $HOME '.dsh\skills\k-boost-cmyk'
New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item (Join-Path $src '*') $dst -Recurse -Force
Write-Host "已安装到：$dst" -ForegroundColor Green
Write-Host "在 DSH 里问「有没有能增强黑版的 RGB 转 CMYK 工具或方案」即可匹配本技能。" -ForegroundColor Yellow
Write-Host "（DSH 插件市场安装方式：dsh plugin add aestheticses/k-boost-cmyk）" -ForegroundColor DarkGray
