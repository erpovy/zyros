<#
.SYNOPSIS
    Zyphra/ZONOS3-Mini (ggml C++ sunucusu + GGUF ağırlıkları) Windows kurulum betiği.
.DESCRIPTION
    1) Gerekli araçları (git, cargo, cmake, Visual Studio C++ Build Tools) kontrol eder.
       -InstallTools verilirse eksik CMake / VS Build Tools bileşenlerini winget ile kurar.
    2) Zyphra/ZONOS3-Mini deposunu klonlar ve servers/ggml hedefini Release modunda derler.
    3) GGUF ağırlıklarını (backbone-ptq, zac-keep2, spk-encoder) indirir.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\setup_zonos3.ps1 -InstallTools
#>
param(
    [switch]$InstallTools,
    [string]$BinDir = "E:\QairaData\bin\zonos3",
    [string]$ModelDir = "E:\QairaData\models\speech-chat\zonos3"
)

$ErrorActionPreference = "Stop"

function Test-CMake {
    if (Get-Command cmake -ErrorAction SilentlyContinue) { return $true }
    if (Test-Path "C:\Program Files\CMake\bin\cmake.exe") {
        $env:PATH = "C:\Program Files\CMake\bin;$env:PATH"
        return $true
    }
    return $false
}

function Test-VsBuildTools {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    if (-not (Test-Path $vswhere)) { return $false }
    $inst = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath
    return -not [string]::IsNullOrWhiteSpace($inst)
}

Write-Host "==> ZONOS3-Mini ortam kontrolü" -ForegroundColor Cyan

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "git.exe bulunamadı. Lütfen Git for Windows kurun."
}
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    throw "cargo.exe bulunamadı (Rust/rustup gerekli: winget install Rustlang.Rustup)."
}

if (-not (Test-CMake)) {
    if ($InstallTools) {
        Write-Host "CMake kuruluyor..." -ForegroundColor Yellow
        winget install -e --id Kitware.CMake --accept-package-agreements --accept-source-agreements
        if (-not (Test-CMake)) { throw "CMake kurulumu sonrası yeni bir terminal gerekebilir." }
    } else {
        Write-Host "Eksik: CMake. Kurmak için: winget install Kitware.CMake" -ForegroundColor Red
        Write-Host "Veya bu betiği '-InstallTools' parametresiyle çalıştırın." -ForegroundColor Yellow
        exit 1
    }
}

if (-not (Test-VsBuildTools)) {
    if ($InstallTools) {
        Write-Host "Visual Studio C++ Build Tools kuruluyor (~4 GB, yönetici onayı gerekebilir)..." -ForegroundColor Yellow
        winget install -e --id Microsoft.VisualStudio.2022.BuildTools `
            --override "--quiet --wait --norestart --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended" `
            --accept-package-agreements --accept-source-agreements
    } else {
        Write-Host "Eksik: Visual Studio C++ Build Tools." -ForegroundColor Red
        Write-Host "Kurmak için '-InstallTools' parametresiyle çalıştırın veya Visual Studio Installer'dan 'Desktop development with C++' yükleyin." -ForegroundColor Yellow
        exit 1
    }
}

New-Item -ItemType Directory -Force -Path $BinDir, $ModelDir | Out-Null
$srcDir = Join-Path $BinDir "src"

if (-not (Test-Path (Join-Path $srcDir ".git"))) {
    Write-Host "==> ZONOS3-Mini deposu klonlanıyor..." -ForegroundColor Cyan
    git clone --recurse-submodules https://github.com/Zyphra/ZONOS3-Mini.git $srcDir
} else {
    Write-Host "==> Mevcut kaynak kodu güncelleniyor..." -ForegroundColor Cyan
    git -C $srcDir pull --ff-only
    git -C $srcDir submodule update --init --recursive
}

$ggmlDir = Join-Path $srcDir "servers\ggml"
$buildDir = Join-Path $ggmlDir "build"
Write-Host "==> servers/ggml Release derleniyor (CPU + textnorm)..." -ForegroundColor Cyan
cmake -S $ggmlDir -B $buildDir -DCMAKE_BUILD_TYPE=Release
cmake --build $buildDir --config Release -j

Get-ChildItem -Path $buildDir -Recurse -Include "zonos3-server.exe", "zonos3-cli.exe" | ForEach-Object {
    Copy-Item $_.FullName -Destination (Join-Path $BinDir $_.Name) -Force
    Write-Host "Kopyalandı: $($_.Name) -> $BinDir" -ForegroundColor Green
}

$repoRoot = Split-Path -Parent $PSScriptRoot
$py = Join-Path $repoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { $py = "python" }

Write-Host "==> ZONOS3-Mini GGUF ağırlıkları indiriliyor (~1.2 GB)..." -ForegroundColor Cyan
$dlScript = @"
from huggingface_hub import hf_hub_download
import shutil, os
target = r'$ModelDir'
for fname in ('gguf/backbone-ptq.gguf', 'gguf/zac-keep2.gguf', 'gguf/spk-encoder.gguf'):
    p = hf_hub_download(repo_id='Zyphra/ZONOS3-Mini', filename=fname)
    shutil.copy2(p, os.path.join(target, os.path.basename(fname)))
    print('Hazır:', os.path.basename(fname))
"@
$dlScript | & $py -

$srv = Join-Path $BinDir "zonos3-server.exe"
$mdl = Join-Path $ModelDir "backbone-ptq.gguf"
Write-Host ""
Write-Host "Kurulum tamamlandı!" -ForegroundColor Green
Write-Host "Sunucuyu başlatmak için:" -ForegroundColor Cyan
Write-Host "  `"$srv`" `"$mdl`" --port 1919"
Write-Host "Ardından Zyros Ayarlar -> Ses motoru (TTS) içinden ZONOS3-Mini'yi seçebilirsiniz."
