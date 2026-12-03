# Setka Desktop — сборка для Windows
# Запуск из корня monorepo или из apps/desktop

$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Desktop = Join-Path $Root "apps\desktop"
$Webapp = Join-Path $Root "apps\web\webapp"
$OutDir = "C:\temp\setka-desktop-build"

Write-Host "==> 1/4 Сборка web-клиента (если webapp устарел — пересоберите вручную)"
if (-not (Test-Path (Join-Path $Webapp "index.html"))) {
    Set-Location $Root
    pnpm exec nx run element-web:build
}

Write-Host "==> 2/4 Иконки desktop из webapp"
Copy-Item (Join-Path $Webapp "vector-icons\512.png") (Join-Path $Desktop "build\icon.png") -Force
Set-Location $Desktop
node --input-type=module -e "import pngToIco from 'png-to-ico'; import fs from 'fs'; fs.writeFileSync('build/icon.ico', await pngToIco('build/icon.png'));"

Write-Host "==> 3/4 Упаковка webapp в asar"
$link = Join-Path $Desktop "webapp"
if (Test-Path $link) { Remove-Item $link -Force -Recurse -ErrorAction SilentlyContinue }
cmd /c "mklink /J `"$link`" `"$Webapp`""
pnpm run asar-webapp

Write-Host "==> 4/4 Electron build (Setka)"
$env:VARIANT_PATH = "setka/build.json"
pnpm exec nx run element-desktop:build:ts
pnpm exec nx run element-desktop:build:res
# Desktop в OneDrive/Защищённых папках даёт EPERM — пишем в C:\temp
pnpm exec electron-builder --win --x64 --publish=never --config.directories.output=$OutDir

Write-Host ""
Write-Host "Готово:"
Write-Host "  Portable:  $OutDir\win-unpacked\Setka.exe"
Write-Host "  Setup:     $OutDir\squirrel-windows\Setka Setup *.exe"
Write-Host "  MSI:       $OutDir\Setka *.msi"
