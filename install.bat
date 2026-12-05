@echo off
setlocal EnableExtensions DisableDelayedExpansion
rem Paths and .env are UTF-8; without this, folders with umlauts break.
chcp 65001 >nul
cd /d "%~dp0"

title Reat's Video Studio - Visual Installer

echo ============================================================================
echo   Reat's Video Studio - Visual Browser Installer (Windows 10/11)
echo   100%% Local  ^|  Isolated Runtime  ^|  No System PATH Changes
echo ============================================================================
echo.

set "RUNTIME_DIR=%~dp0.installer_runtime"
set "UV_EXE=%RUNTIME_DIR%\uv.exe"
set "PY_EXE="
set "PROBE=%TEMP%\rvs_installer_%RANDOM%%RANDOM%.txt"

rem --- Optional CLI override: install.bat --python "C:\path\to\python.exe"
if /i not "%~1"=="--python" goto find_python
set "CAND=%~2"
call :candidate
if defined PY_EXE goto run
echo [ERROR] --python does not point to a working Python 3.9 or newer:
echo         "%~2"
pause
exit /b 1

:find_python
rem --- 1. Isolated installer runtime from an earlier start
call :find_runtime
if defined PY_EXE goto run
rem --- 2. STUDIO_PYTHON from .env   3. local or parent venv. Broken ones are skipped so they can be repaired.
set "CAND="
call :env_python
if defined CAND if exist "%CAND%\Scripts\python.exe" set "CAND=%CAND%\Scripts\python.exe"
if defined CAND call :candidate
if defined PY_EXE goto run
set "CAND=%~dp0venv\Scripts\python.exe"
call :candidate
if defined PY_EXE goto run
set "CAND=%~dp0..\venv\Scripts\python.exe"
call :candidate
if defined PY_EXE goto run

rem --- 4. Zero-State Bootstrap: isolated uv.exe + Python 3.12 (never touches PATH/Registry)
echo [Bootstrap] No working Python environment found.
if not exist "%RUNTIME_DIR%" mkdir "%RUNTIME_DIR%"
if not exist "%RUNTIME_DIR%\" goto err_runtime_dir
call :check_uv
if defined UV_OK goto have_uv

echo [Bootstrap] Downloading isolated Astral uv runtime into .installer_runtime\ ...
if exist "%UV_EXE%" del /f /q "%UV_EXE%" >nul 2>&1
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $ProgressPreference='SilentlyContinue'; $dir=$env:RUNTIME_DIR; $zip=Join-Path $dir 'uv.zip'; try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri 'https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip' -OutFile $zip; Expand-Archive -LiteralPath $zip -DestinationPath $dir -Force; Remove-Item -LiteralPath $zip -Force } catch { Write-Host $_.Exception.Message; Remove-Item -LiteralPath $zip -Force -ErrorAction SilentlyContinue; exit 1 }"
if not "%errorlevel%"=="0" goto err_uv
call :check_uv
if not defined UV_OK goto err_uv

:have_uv
echo [Bootstrap] Installing isolated Python 3.12 into .installer_runtime\python ...
"%UV_EXE%" python install 3.12 --install-dir "%RUNTIME_DIR%\python" --no-bin --no-registry
if not "%errorlevel%"=="0" goto err_python
call :find_runtime
if not defined PY_EXE goto err_locate

:run
echo [Installer] Starting local web server with: "%PY_EXE%"
echo.
"%PY_EXE%" -I "%~dp0installer\server.py"
set "RC=%errorlevel%"
if "%RC%"=="0" exit /b 0
echo.
echo [ERROR] Installer server exited with code %RC%.
pause
exit /b %RC%

:err_runtime_dir
echo [ERROR] Cannot create the folder "%RUNTIME_DIR%". Is this folder write-protected?
pause
exit /b 1

:err_uv
if exist "%UV_EXE%" del /f /q "%UV_EXE%" >nul 2>&1
echo.
echo [ERROR] Could not download the uv runtime. Check your internet connection and start again, or pass:
echo         install.bat --python "C:\Path\To\Python312\python.exe"
pause
exit /b 1

:err_python
echo.
echo [ERROR] Failed to install the isolated Python 3.12. Check your internet connection and start again.
pause
exit /b 1

:err_locate
echo [ERROR] Could not locate a working Python executable after bootstrap.
pause
exit /b 1

rem ---------------------------------------------------------------- subroutines
:find_runtime
for /d %%D in ("%RUNTIME_DIR%\python\*") do call :try_dir "%%~fD"
goto :eof

:try_dir
if defined PY_EXE goto :eof
set "CAND=%~1\python.exe"
if not exist "%CAND%" set "CAND=%~1\Scripts\python.exe"
call :candidate
goto :eof

:env_python
rem same .env the studio and start_video_studio.bat use: its own folder first, then the parent folder
set "ENV_FILE=%~dp0.env"
if not exist "%ENV_FILE%" set "ENV_FILE=%~dp0..\.env"
if not exist "%ENV_FILE%" goto :eof
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\read_env.ps1" -Path "%ENV_FILE%" -Key STUDIO_PYTHON -Out "%PROBE%" >nul
if exist "%PROBE%" set /p "CAND=" <"%PROBE%"
if exist "%PROBE%" del /f /q "%PROBE%" >nul 2>&1
goto :eof

:check_uv
set "UV_OK="
if not exist "%UV_EXE%" goto :eof
rem an emptied uv.exe would make cmd open a blocking Windows dialog
for %%U in ("%UV_EXE%") do if "%%~zU"=="0" goto :eof
"%UV_EXE%" --version >nul 2>&1
if "%errorlevel%"=="0" set "UV_OK=1"
goto :eof

:candidate
rem Sets PY_EXE if CAND is a working Python. The base interpreter is used, so the installer never
rem runs from inside a venv it may have to repair or recreate.
if not defined CAND goto :eof
if not exist "%CAND%" goto :eof
set "CAND_EXT="
for %%E in ("%CAND%") do set "CAND_EXT=%%~xE"
if /i not "%CAND_EXT%"==".exe" goto :eof
rem an emptied python.exe would make cmd open a blocking Windows dialog (links also report size 0, they are fine)
for %%E in ("%CAND%") do (set "CAND_SIZE=%%~zE" & set "CAND_ATTR=%%~aE")
if "%CAND_SIZE%"=="0" if "%CAND_ATTR:l=%"=="%CAND_ATTR%" goto :eof
"%CAND%" -I -X utf8 -c "import sys; sys.version_info >= (3, 9) or sys.exit(1); print(getattr(sys, '_base_executable', '') or sys.executable)" >"%PROBE%" 2>nul
if not "%errorlevel%"=="0" goto candidate_done
set /p "PY_EXE=" <"%PROBE%"
if not defined PY_EXE goto candidate_done
if not exist "%PY_EXE%" set "PY_EXE=%CAND%"
:candidate_done
if exist "%PROBE%" del /f /q "%PROBE%" >nul 2>&1
goto :eof
