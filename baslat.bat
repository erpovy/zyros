@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import webview, httpx" >nul 2>&1
    if not errorlevel 1 goto :launch
)

echo [Zyros] Sanal ortam (.venv) bulunamadı veya bu bilgisayara uygun değil; kurulum başlatılıyor...
set "PY_CMD="
for %%P in ("py -3.11" "py -3.12" "py -3" "python") do (
    if not defined PY_CMD (
        %%~P -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
        if not errorlevel 1 set "PY_CMD=%%~P"
    )
)

if not defined PY_CMD (
    echo [HATA] Python 3.10+ bulunamadı.
    echo Kurmak için: winget install Python.Python.3.11
    echo veya https://www.python.org/downloads/
    pause
    exit /b 1
)

if exist ".venv" rmdir /s /q ".venv"
%PY_CMD% -m venv .venv
if errorlevel 1 (
    echo [HATA] Sanal ortam oluşturulamadı.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 (
    echo [HATA] pip güncellenemedi.
    pause
    exit /b 1
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [HATA] Gerekli Python paketleri kurulamadı.
    pause
    exit /b 1
)

:launch
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -X utf8 -m zyros %*
) else (
    start "" ".venv\Scripts\python.exe" -X utf8 -m zyros %*
)
