# Builds standalone Windows desktop app: D:\JARVIS_Build\dist\JARVIS\JARVIS.exe
# Stores build artifacts on D: drive so C: drive stays lean.

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$outRoot = 'D:\JARVIS_Build'
$distDir = Join-Path $outRoot 'dist'
$workDir = Join-Path $outRoot 'build'
$specDir = Join-Path $outRoot 'spec'

New-Item -ItemType Directory -Force -Path $distDir, $workDir, $specDir | Out-Null

$py = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    throw "Virtual environment python not found: $py"
}

Write-Output "Building JARVIS.exe into $distDir\JARVIS ..."
$iconArg = @()
$icoFile = Join-Path $projectRoot 'assets\jarvis_icon.ico'
if (Test-Path $icoFile) {
    $iconArg = @('--icon', $icoFile)
}
& $py -m PyInstaller `
    --noconfirm `
    --clean `
    --onedir `
    --windowed `
    --name JARVIS `
    @iconArg `
    --distpath $distDir `
    --workpath $workDir `
    --specpath $specDir `
    --hidden-import pyttsx3.drivers `
    --hidden-import pyttsx3.drivers.sapi5 `
    --hidden-import keyring.backends.Windows `
    --hidden-import win32timezone `
    --collect-all vosk `
    --collect-all sounddevice `
    --exclude-module PySide6.QtWebEngineCore `
    --exclude-module PySide6.QtWebEngineWidgets `
    --exclude-module PySide6.QtWebEngineQuick `
    --exclude-module PySide6.QtPdf `
    --exclude-module PySide6.QtPdfWidgets `
    --exclude-module PySide6.Qt3DCore `
    --exclude-module PySide6.Qt3DRender `
    --exclude-module PySide6.QtQml `
    --exclude-module PySide6.QtQuick `
    --exclude-module PySide6.QtQuickWidgets `
    (Join-Path $projectRoot 'main.py')

$exeDir = Join-Path $distDir 'JARVIS'
$pluginDst = Join-Path $exeDir 'plugins'
if (Test-Path (Join-Path $projectRoot 'plugins')) {
    Copy-Item -Path (Join-Path $projectRoot 'plugins') -Destination $pluginDst -Recurse -Force
}
$skillsDst = Join-Path $exeDir 'skills'
if (Test-Path (Join-Path $projectRoot 'skills')) {
    Copy-Item -Path (Join-Path $projectRoot 'skills') -Destination $skillsDst -Recurse -Force
}
$assetsDst = Join-Path $exeDir 'assets'
if (Test-Path (Join-Path $projectRoot 'assets')) {
    Copy-Item -Path (Join-Path $projectRoot 'assets') -Destination $assetsDst -Recurse -Force
}

Write-Output "BUILD_COMPLETE: $(Join-Path $exeDir 'JARVIS.exe')"
