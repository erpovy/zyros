@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if exist ".venv\Scripts\pythonw.exe" if exist ".venv\.zyros_ok" goto :launch_w
if not exist ".venv\Scripts\python.exe" goto :setup
".venv\Scripts\python.exe" -c "import webview, httpx" >nul 2>&1
if not errorlevel 1 goto :mark_ok

:setup
echo [Zyros] Sanal ortam (.venv) hazirlaniyor, lutfen bekleyin...
set "PY_CMD="
call :try_py py -3.11
if not defined PY_CMD call :try_py py -3.12
if not defined PY_CMD call :try_py py -3
if not defined PY_CMD call :try_py python

if not defined PY_CMD goto :no_python

if exist ".venv" rmdir /s /q ".venv"
%PY_CMD% -m venv .venv
if errorlevel 1 goto :venv_fail

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :pip_fail

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :pip_fail
goto :mark_ok

:mark_ok
type nul > ".venv\.zyros_ok" 2>nul
goto :launch

:try_py
%* -c "import sys; raise SystemExit(0 if sys.version_info[0]==3 and sys.version_info[1]>=10 else 1)" >nul 2>&1
if not errorlevel 1 set "PY_CMD=%*"
goto :eof

:no_python
echo [HATA] Python 3.10+ bulunamadi.
echo Kurmak icin: winget install Python.Python.3.11
echo veya https://www.python.org/downloads/
pause
exit /b 1

:venv_fail
echo [HATA] Sanal ortam (.venv) olusturulamadi.
pause
exit /b 1

:pip_fail
echo [HATA] Gerekli Python paketleri kurulamadi.
pause
exit /b 1

:launch
if exist ".venv\Scripts\pythonw.exe" goto :launch_w
start "" ".venv\Scripts\python.exe" -X utf8 -m zyros %*
exit /b 0

:launch_w
start "" ".venv\Scripts\pythonw.exe" -X utf8 -m zyros %*
exit /b 0
