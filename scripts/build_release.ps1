param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) {
    throw "Sanal ortam bulunamadı: $Py"
}

$Ver = (& $Py -c "from zyros.version import __version__; print(__version__)").Trim()
if (-not $Ver) {
    throw "Sürüm okunamadı (zyros/version.py)."
}
Write-Host "==> Zyros v$Ver derleme başlatılıyor" -ForegroundColor Cyan

if (-not $SkipTests) {
    Write-Host "==> Birim testleri çalıştırılıyor..." -ForegroundColor Cyan
    & $Py -m pytest -q tests\test_core.py
    if ($LASTEXITCODE -ne 0) { throw "test_core.py başarısız." }
    & $Py -m pytest -q tests\test_skills_pack.py
    if ($LASTEXITCODE -ne 0) { throw "test_skills_pack.py başarısız." }
}

Write-Host "==> PyInstaller ile Zyros.exe derleniyor..." -ForegroundColor Cyan
& $Py -m PyInstaller (Join-Path $Root "Zyros.spec") --clean --noconfirm
if ($LASTEXITCODE -ne 0) { throw "PyInstaller derlemesi başarısız." }

$DistApp = Join-Path $Root "dist\Zyros"
$Exe = Join-Path $DistApp "Zyros.exe"
if (-not (Test-Path $Exe)) {
    throw "Derlenen EXE bulunamadı: $Exe"
}

Write-Host "==> Derlenen Zyros.exe duman testleri çalıştırılıyor..." -ForegroundColor Cyan
$SmokeRoot = Join-Path $Root "build\smoke"
New-Item -ItemType Directory -Force -Path (Join-Path $SmokeRoot "data"), (Join-Path $SmokeRoot "skills") | Out-Null
$PrevDataDir = $env:ZYROS_DATA_DIR
$PrevSkillsDir = $env:ZYROS_SKILLS_DIR
$env:ZYROS_DATA_DIR = Join-Path $SmokeRoot "data"
$env:ZYROS_SKILLS_DIR = Join-Path $SmokeRoot "skills"
try {
    $verOut = & $Exe --version | Out-String
    if ($verOut -notmatch [regex]::Escape("Zyros $Ver")) {
        throw "--version çıktısı beklenenden farklı: $verOut"
    }
    Write-Host "  --version OK: $($verOut.Trim())" -ForegroundColor Green

    $depsOut = & $Exe --check-deps | Out-String
    $depsJson = $depsOut | ConvertFrom-Json
    if (-not ($depsJson | Where-Object { $_.id -eq "webview2" })) {
        throw "--check-deps içinde webview2 bulunamadı."
    }
    Write-Host "  --check-deps OK ($($depsJson.Count) harici bağımlılık listelendi)" -ForegroundColor Green

    $execOut = "print(2 + 40)" | & $Exe --exec-python | Out-String
    if ($execOut -notmatch "42") {
        throw "--exec-python testi başarısız: $execOut"
    }
    Write-Host "  --exec-python OK" -ForegroundColor Green

    $skillCandidate = Join-Path $DistApp "_internal\zyros\builtin_skills\sistem_saglik\skill.py"
    if (-not (Test-Path $skillCandidate)) {
        $skillCandidate = Join-Path $Root "zyros\builtin_skills\sistem_saglik\skill.py"
    }
    $skillOut = & $Exe --run-skill $skillCandidate "{}" | Out-String
    if ($skillOut -notmatch "__ZYROS_RESULT__" -or $skillOut -notmatch '"ok": true') {
        throw "--run-skill testi başarısız: $skillOut"
    }
    Write-Host "  --run-skill OK" -ForegroundColor Green
} finally {
    if ($null -eq $PrevDataDir) { Remove-Item Env:ZYROS_DATA_DIR -ErrorAction SilentlyContinue } else { $env:ZYROS_DATA_DIR = $PrevDataDir }
    if ($null -eq $PrevSkillsDir) { Remove-Item Env:ZYROS_SKILLS_DIR -ErrorAction SilentlyContinue } else { $env:ZYROS_SKILLS_DIR = $PrevSkillsDir }
    Remove-Item $SmokeRoot -Recurse -Force -ErrorAction SilentlyContinue
}

$RelDir = Join-Path $Root "dist\release"
New-Item -ItemType Directory -Force -Path $RelDir | Out-Null

$ZipPath = Join-Path $RelDir "Zyros-$Ver-win-x64.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Write-Host "==> Taşınabilir ZIP hazırlanıyor: $ZipPath" -ForegroundColor Cyan
Compress-Archive -Path "$DistApp\*" -DestinationPath $ZipPath -CompressionLevel Optimal

$IsccCandidates = @(
    (Get-Command iscc -ErrorAction SilentlyContinue | ForEach-Object { $_.Source }),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
) | Where-Object { $_ -and (Test-Path $_) }

$Iscc = $IsccCandidates | Select-Object -First 1
if ($Iscc) {
    Write-Host "==> Inno Setup kurulum EXE derleniyor ($Iscc)..." -ForegroundColor Cyan
    & $Iscc "/DAppVersion=$Ver" (Join-Path $Root "scripts\zyros_installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "ISCC derlemesi başarısız." }
} else {
    Write-Warning "Inno Setup 6 (ISCC.exe) bulunamadı; yalnızca taşınabilir ZIP oluşturuldu."
}

$SumsPath = Join-Path $RelDir "SHA256SUMS.txt"
$SumLines = Get-ChildItem $RelDir -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object Name | ForEach-Object {
    $h = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
    "$h *$($_.Name)"
}
$SumLines | Set-Content -Path $SumsPath -Encoding ascii

Write-Host ""
Write-Host "==> Sürüm dosyaları hazır ($RelDir):" -ForegroundColor Green
Get-ChildItem $RelDir -File | ForEach-Object {
    $mb = [math]::Round($_.Length / 1MB, 2)
    Write-Host ("  - {0} ({1} MB)" -f $_.Name, $mb)
}
