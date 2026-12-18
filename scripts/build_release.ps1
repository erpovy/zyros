param(
    [switch]$SkipTests,
    [switch]$Versioned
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
$BuildRoot = Join-Path $Root "build"
$DistRoot = Join-Path $Root "dist"
$RelDir = Join-Path $Root "dist\release"
if ($Versioned) {
    if ($Ver -notmatch '^\d+\.\d+\.\d+$') { throw "Geçersiz sürüm: $Ver" }
    $BuildRoot = Join-Path $BuildRoot "v$Ver"
    $DistRoot = Join-Path $BuildRoot "dist"
    $RelDir = Join-Path $RelDir "v$Ver"
}

if (-not $SkipTests) {
    Write-Host "==> Birim testleri çalıştırılıyor..." -ForegroundColor Cyan
    & $Py -m pytest -q
    if ($LASTEXITCODE -ne 0) { throw "Birim testleri başarısız." }
}

Write-Host "==> PyInstaller ile Zyros.exe derleniyor..." -ForegroundColor Cyan
$PreviousCache = $env:PYINSTALLER_CONFIG_DIR
try {
    $env:PYINSTALLER_CONFIG_DIR = Join-Path $BuildRoot "pyinstaller-cache"
    & $Py -m PyInstaller (Join-Path $Root "Zyros.spec") --clean --noconfirm --distpath $DistRoot --workpath $BuildRoot
} finally {
    $env:PYINSTALLER_CONFIG_DIR = $PreviousCache
}
if ($LASTEXITCODE -ne 0) { throw "PyInstaller derlemesi başarısız." }

$DistApp = Join-Path $DistRoot "Zyros"
$Exe = Join-Path $DistApp "Zyros.exe"
if (-not (Test-Path $Exe)) {
    throw "Derlenen EXE bulunamadı: $Exe"
}

Write-Host "==> Derlenen Zyros.exe duman testleri çalıştırılıyor..." -ForegroundColor Cyan
$SmokeRoot = Join-Path $BuildRoot ("smoke-" + [guid]::NewGuid().ToString("N"))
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

    $modules = @'
from zyros import app, mobile, skills
from zyros.config import settings
from zyros.store import SkillStore
import openpyxl, pypdf, imaplib
import runpy
for name in ("ekran_kayit_ocr", "tarayici_asistan", "akilli_yedek"):
    module = runpy.run_path(str(skills.BUILTIN_SKILLS_DIR / name / "skill.py"))
    assert callable(module["run"]), name
z = app.Zyros(lambda *args: None, voice=False)
try:
    pack = skills.SkillManager(settings.skills_dir, z.registry, z.confirm, builtin_root=skills.BUILTIN_SKILLS_DIR)
    count = pack.load_all()
    assert count == len(list(skills.BUILTIN_SKILLS_DIR.glob("*/meta.json"))) >= 46
    assert len(SkillStore(pack).action("list")["items"]) == count
    assert mobile._tls("127.0.0.1")[1] and mobile._qr("test")
    assert not z.mobile.action("state")["active"]
    assert not z.task_action("list")
    print("MODULES_OK", count)
finally:
    z.shutdown()
'@ | & $Exe --exec-python | Out-String
    if ($modules -notmatch "MODULES_OK") { throw "Modül testi başarısız: $modules" }
    Write-Host "  $($modules.Trim())" -ForegroundColor Green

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
    $SmokePath = (Resolve-Path -LiteralPath $SmokeRoot).ProviderPath
    if ((Split-Path -Parent $SmokePath) -eq $BuildRoot -and (Split-Path -Leaf $SmokePath) -match '^smoke-[0-9a-f]{32}$') {
        Remove-Item -LiteralPath $SmokePath -Recurse -Force -ErrorAction SilentlyContinue
    }
}

New-Item -ItemType Directory -Force -Path $RelDir | Out-Null

$ZipPath = Join-Path $RelDir "Zyros-$Ver-win-x64.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Write-Host "==> Taşınabilir ZIP hazırlanıyor: $ZipPath" -ForegroundColor Cyan
# Write the files and portable marker together with consistent ZIP separators.
$PackPortable = @'
from pathlib import Path
import sys, zipfile

dist = Path(sys.argv[1])
with zipfile.ZipFile(sys.argv[2], 'w', compression=zipfile.ZIP_DEFLATED) as archive:
    for path in sorted(dist.rglob('*')):
        if path.is_file():
            archive.write(path, path.relative_to(dist).as_posix())
    archive.writestr('.portable', b'')
'@
& $Py -c $PackPortable $DistApp $ZipPath
if ($LASTEXITCODE -ne 0) { throw "Taşınabilir ZIP oluşturulamadı." }
& $Py (Join-Path $Root "scripts\verify_release.py") $DistApp $ZipPath
if ($LASTEXITCODE -ne 0) { throw "EXE ve ZIP doğrulaması başarısız." }
$ReleaseFiles = @($ZipPath)

$IsccCandidates = @(
    (Get-Command iscc -ErrorAction SilentlyContinue | ForEach-Object { $_.Source }),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe",
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
) | Where-Object { $_ -and (Test-Path $_) }

$Iscc = $IsccCandidates | Select-Object -First 1
if ($Iscc) {
    Write-Host "==> Inno Setup kurulum EXE derleniyor ($Iscc)..." -ForegroundColor Cyan
    & $Iscc "/DAppVersion=$Ver" "/DAppSource=$DistApp" "/O$RelDir" (Join-Path $Root "scripts\zyros_installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "ISCC derlemesi başarısız." }
    $ReleaseFiles += Join-Path $RelDir "ZyrosSetup-$Ver.exe"
} else {
    Write-Warning "Inno Setup 6 (ISCC.exe) bulunamadı; yalnızca taşınabilir ZIP oluşturuldu."
}

$SumsPath = Join-Path $RelDir "SHA256SUMS.txt"
$SumLines = Get-Item -LiteralPath $ReleaseFiles | Sort-Object Name | ForEach-Object {
    $h = (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLower()
    "$h *$($_.Name)"
}
$SumLines | Set-Content -Path $SumsPath -Encoding ascii

Write-Host ""
Write-Host "==> Sürüm dosyaları hazır ($RelDir):" -ForegroundColor Green
Get-Item -LiteralPath ($ReleaseFiles + $SumsPath) | ForEach-Object {
    $mb = [math]::Round($_.Length / 1MB, 2)
    Write-Host ("  - {0} ({1} MB)" -f $_.Name, $mb)
}
