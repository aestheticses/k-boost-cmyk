# 一键安装 k-boost-cmyk 到 DSH 技能目录（Windows PowerShell）
# 用法：powershell -ExecutionPolicy Bypass -File install_skill.ps1
$ErrorActionPreference = 'Stop'
$repo = 'aestheticses/k-boost-cmyk'
$dst  = Join-Path $HOME '.dsh\skills\k-boost-cmyk'
$zip  = Join-Path $env:TEMP 'k-boost-cmyk-main.zip'
$tmp  = Join-Path $env:TEMP ('kboost_skill_' + [guid]::NewGuid().ToString('N'))

Write-Host "下载 $repo ..." -ForegroundColor Cyan
Invoke-WebRequest "https://github.com/$repo/archive/refs/heads/main.zip" -OutFile $zip -UseBasicParsing
Expand-Archive $zip -DestinationPath $tmp -Force
$src = Get-ChildItem $tmp -Directory | Select-Object -First 1
if (-not $src -or -not (Test-Path (Join-Path $src.FullName 'SKILL.md'))) {
    throw '压缩包里没有 SKILL.md，安装失败'
}

New-Item -ItemType Directory -Force $dst | Out-Null
Copy-Item (Join-Path $src.FullName '*') $dst -Recurse -Force
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "已安装到：$dst" -ForegroundColor Green
Write-Host "在 DSH 里问「有没有能增强黑版的 RGB 转 CMYK 工具或方案」即可匹配本技能。" -ForegroundColor Yellow
