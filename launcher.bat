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

rem --- npm cache: node_modules кэшируется по sha256(package-lock.json) ---
rem %LOCALAPPDATA%\drmAIcu\nm-cache\nm-<hash16>\ — валидный кэш (файл .ok); node_modules — junction на него.
rem Кэш живёт ВНЕ папки проекта: облак-синк (Mega и пр.) не трогает его во время сборки.
rem При смене lockfile кэш пересоздаётся (npm ci), иначе junction переиспользуется.
set "NMBASE=%LOCALAPPDATA%\drmAIcu\nm-cache"
if "%LOCALAPPDATA%"=="" set "NMBASE=%CD%\.cache"
set "LOCKHASH="
for /f "delims=" %%H in ('powershell -NoProfile -NonInteractive -Command "try { (Get-FileHash 'package-lock.json' -Algorithm SHA256).Hash.ToLower() } catch { '' }"') do set "LOCKHASH=%%H"
if not "%LOCKHASH%"=="" (
    set "NMHASH16=%LOCKHASH:~0,16%"
    set "NMCACHE=!NMBASE!\nm-!NMHASH16!"
    rem --- integrity: версия react в кэше должна совпадать с lock (защита от протухшего nm-кэша) ---
    if exist "!NMCACHE!\.ok" (
        set "LOCKREACT="
        for /f "delims=" %%V in ('powershell -NoProfile -NonInteractive -Command "try { (Get-Content 'package-lock.json' | ConvertFrom-Json).packages.'node_modules/react'.version } catch { '' }"') do set "LOCKREACT=%%V"
        set "CACHEREACT="
        for /f "delims=" %%V in ('powershell -NoProfile -NonInteractive -Command "try { (Get-Content '!NMCACHE!\react\package.json' | ConvertFrom-Json).version } catch { '' }"') do set "CACHEREACT=%%V"
        if not "!LOCKREACT!"=="" if not "!LOCKREACT!"=="!CACHEREACT!" (
            echo [WARN] nm-cache react !CACHEREACT! != lock !LOCKREACT! - пересборка node_modules
            rmdir /s /q "!NMCACHE!" >nul 2>&1
        )
        rem --- integrity 2: cjs-пейлоад react должен содержать экспорты react 18 (усечённое копирование при облак-синке/параллельных инстансах) ---
        if exist "!NMCACHE!\.ok" (
            findstr /c:"useSyncExternalStore" "!NMCACHE!\react\cjs\react.production.min.js" >nul 2>&1
            if !errorlevel! neq 0 (
                echo [WARN] nm-cache react payload broken (no useSyncExternalStore) - пересборка node_modules
                rmdir /s /q "!NMCACHE!" >nul 2>&1
            )
        )
    )
    if exist "!NMCACHE!\.ok" (
        if not exist "node_modules" (
            mklink /J "node_modules" "!NMCACHE!" >nul 2>&1
        ) else (
            findstr /x /c:"!NMHASH16!" "node_modules\.nm-lock" >nul 2>&1
            if !errorlevel! neq 0 (
                rmdir /s /q "node_modules" >nul 2>&1
                mklink /J "node_modules" "!NMCACHE!" >nul 2>&1
            )
        )
        if exist "node_modules" echo !NMHASH16!> "node_modules\.nm-lock"
    ) else (
        rem junction переносить нельзя (перестанет разрешаться) — снимаем ссылку, реальный каталог остаётся
        rmdir "node_modules" >nul 2>&1
        if not exist "node_modules" (
            call npm ci --no-audit --no-fund
            if !errorlevel! neq 0 (
                echo [ERROR] npm ci failed. Stop other drmAIcu instances and pause cloud sync.
                pause
                exit /b 1
            )
        )
        if exist "node_modules" (
            if exist "!NMCACHE!" rmdir /s /q "!NMCACHE!" >nul 2>&1
            if not exist "!NMBASE!" mkdir "!NMBASE!" >nul 2>&1
            move "node_modules" "!NMCACHE!" >nul 2>&1
            if exist "!NMCACHE!" (
                echo !NMHASH16!> "!NMCACHE!\.ok"
                mklink /J "node_modules" "!NMCACHE!" >nul 2>&1
            ) else (
                call npm ci --no-audit --no-fund
            )
        )
    )
) else (
    echo [WARN] package-lock.json hash unavailable — node_modules left as-is.
)

set "BUILD_NEEDED=1"
if exist "dist\index.html" (
    powershell -NoProfile -NonInteractive -Command "$d=(Get-Item 'dist\index.html').LastWriteTime; $latest=$d; Get-ChildItem -Recurse -File -Path 'src' -ErrorAction SilentlyContinue | ForEach-Object { if ($_.LastWriteTime -gt $latest) { $latest=$_.LastWriteTime } }; foreach ($f in 'package.json','package-lock.json','vite.config.js','index.html','vite-rollback-plugin.js') { if (Test-Path $f) { $t=(Get-Item $f).LastWriteTime; if ($t -gt $latest) { $latest=$t } } }; if ($latest -gt $d) { exit 1 } else { exit 0 }"
    if !errorlevel! equ 0 set "BUILD_NEEDED=0"
)
if !BUILD_NEEDED!==1 (
    echo [INFO] Building production frontend...
    powershell -NoProfile -NonInteractive -Command "New-Item -ItemType Directory -Force -Path 'data' | Out-Null; [IO.File]::WriteAllText('data\ui_build.json', ('{\"state\":\"building\",\"started\":' + [DateTimeOffset]::Now.ToUnixTimeSeconds() + ',\"finished\":null}'))"
    call npm run build
    powershell -NoProfile -NonInteractive -Command "New-Item -ItemType Directory -Force -Path 'data' | Out-Null; [IO.File]::WriteAllText('data\ui_build.json', ('{\"state\":\"done\",\"started\":' + [DateTimeOffset]::Now.ToUnixTimeSeconds() + ',\"finished\":' + [DateTimeOffset]::Now.ToUnixTimeSeconds() + '}'))"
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
