@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"
title drmAIcu Launcher [WATCHDOG]
color 0A

echo ========================================
echo   drmAIcu WATCHDOG Launcher v2.0
echo   This window must stay open!
echo ========================================
echo.

:check_deps
python --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Python not found!
    pause
    exit /b 1
)
node --version >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Node.js not found!
    pause
    exit /b 1
)
set "BUILD_NEEDED=1"
if exist "dist\index.html" (
    powershell -NoProfile -NonInteractive -Command "$d=(Get-Item 'dist\index.html').LastWriteTime; $latest=$d; Get-ChildItem -Recurse -File -Path 'src' -ErrorAction SilentlyContinue | ForEach-Object { if ($_.LastWriteTime -gt $latest) { $latest=$_.LastWriteTime } }; foreach ($f in 'package.json','package-lock.json','vite.config.js','index.html','vite-rollback-plugin.js') { if (Test-Path $f) { $t=(Get-Item $f).LastWriteTime; if ($t -gt $latest) { $latest=$t } } }; if ($latest -gt $d) { exit 1 } else { exit 0 }"
    if !errorlevel! equ 0 set "BUILD_NEEDED=0"
)
if !BUILD_NEEDED!==1 (
    echo [INFO] Building production frontend...
    if not exist "dist\index.html" (
        call npm ci --no-audit --no-fund
        if !errorlevel! neq 0 (
            echo [ERROR] npm ci failed. Stop other drmAIcu instances and pause cloud sync.
            pause
            exit /b 1
        )
    )
    call npm run build
    if !errorlevel! neq 0 (
        echo [ERROR] Frontend build failed.
        pause
        exit /b 1
    )
)
if not exist "patch" mkdir "patch"
if not exist "logs" mkdir "logs"
echo [OK] Systems ready.
echo.
python launcher_supervisor.py %*
if errorlevel 1 pause
