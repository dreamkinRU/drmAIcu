#Requires -Version 5.1
<#
.SYNOPSIS
    OPS-01 (R-030): smoke check for the real Windows/MEGA machine.
.DESCRIPTION
    Target install path: 'G:\Mega\git\drmAIcu' (see docs/OPERATIONS.md).
    Default mode is dry (WhatIf-style): read-only checks only, nothing is fetched/pulled/built/restarted.
    Use -Apply to actually update (only when the machine is IDLE, see docs/OPERATIONS.md).
    Rules: ASCII-only, no BOM; paths containing $ stay in single quotes; git only via "& git $args".
.PARAMETER RepoPath
    Installation path of the project. Default: 'G:\Mega\git\drmAIcu'
.PARAMETER Apply
    When set, performs the update steps (fetch, pull --rebase, npm install if lock changed, npm run build if dist missing).
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$RepoPath = 'G:\Mega\git\drmAIcu',
    [switch]$Apply
)

$ErrorActionPreference = 'Stop'
$script:Failed = 0

function Write-Ok   { param([string]$Msg) Write-Host "[OK]   $Msg" }
function Write-Warn { param([string]$Msg) Write-Host "[WARN] $Msg" }
function Write-Fail {
    param([string]$Msg)
    $script:Failed++
    Write-Host "[FAIL] $Msg"
}

function Invoke-Git {
    # git is invoked ONLY via "& git $args" (no shell strings, no string concat of commands)
    & git $args
    if ($LASTEXITCODE -ne 0) { throw "git $($args -join ' ') exited with code $LASTEXITCODE" }
}

function Test-PathQuiet { param([string]$Path) return [bool](Test-Path -LiteralPath $Path) }

# 1. Repo path
if (-not (Test-PathQuiet -Path $RepoPath)) {
    Write-Fail "Repo path not found: '$RepoPath' (install per docs/OPERATIONS.md)"
    exit 1
}
Set-Location -LiteralPath $RepoPath
Write-Ok "Repo path: $RepoPath"

# 2. Toolchain
foreach ($tool in @('python', 'node', 'npm', 'git')) {
    $cmd = Get-Command $tool -ErrorAction SilentlyContinue
    if ($cmd) { Write-Ok "$tool found: $($cmd.Source)" } else { Write-Fail "$tool NOT found in PATH" }
}

# 3. Git state (read-only)
try {
    $inside = (& git rev-parse --is-inside-work-tree 2>$null)
    if ($inside -eq 'true') { Write-Ok 'git work tree OK' } else { Write-Fail 'not a git work tree' }
    $remote = (& git remote get-url origin 2>$null)
    if ($remote -match 'dreamkinRU/drmAIcu') { Write-Ok "origin: $remote" } else { Write-Warn "unexpected origin: '$remote'" }
    $dirty = (& git status --porcelain 2>$null)
    if ([string]::IsNullOrWhiteSpace($dirty)) {
        Write-Ok 'working tree clean'
    } else {
        $n = ($dirty -split "`n" | Where-Object { $_ -ne '' }).Count
        Write-Warn "working tree dirty: $n entr(y/ies) - commit or stash before update"
    }
    $branch = (& git rev-parse --abbrev-ref HEAD 2>$null)
    Write-Ok "branch: $branch"
} catch {
    Write-Fail "git check failed: $($_.Exception.Message)"
}

# 4. Launcher assets (dist\index.html missing -> launcher.bat builds it on start)
if (Test-PathQuiet -Path (Join-Path $RepoPath 'dist\index.html')) {
    Write-Ok 'frontend build present (dist\index.html)'
} else {
    Write-Warn 'dist\index.html missing - launcher.bat will run npm ci + npm run build on start'
}

# 5. IDLE check: no update in progress, no pending restart flag
$journalPath = Join-Path $RepoPath 'data\updater\journal.json'
if (Test-PathQuiet -Path $journalPath) {
    try {
        $journal = Get-Content -LiteralPath $journalPath -Raw | ConvertFrom-Json
        $state = [string]$journal.state
        if ($state -in @('APPLYING', 'PREPARING', 'RESTORING', 'RESTART_REQUIRED', 'RECOVERY_REQUIRED', 'UPDATE_NEEDS_REPAIR')) {
            Write-Fail "update in progress (journal state: $state) - wait until IDLE"
        } else {
            Write-Ok "updater journal state: $state"
        }
    } catch {
        Write-Warn "cannot parse updater journal: $($_.Exception.Message)"
    }
} else {
    Write-Ok 'no updater journal - IDLE'
}
if (Test-PathQuiet -Path (Join-Path $RepoPath 'restart.flag')) {
    Write-Fail 'restart.flag present - restart pending, close and reopen launcher.bat'
} else {
    Write-Ok 'no restart.flag'
}

# 6. Update readiness / apply
if ($Apply) {
    if ($PSCmdlet.ShouldProcess($RepoPath, 'git fetch + pull --rebase origin main + npm install/build if needed')) {
        try {
            Invoke-Git fetch --no-tags origin
            $counts = (& git rev-list --left-right --count 'HEAD...refs/remotes/origin/main' 2>$null)
            Write-Host "ahead/behind vs origin/main: $counts"
            $oldHead = (& git rev-parse HEAD 2>$null)
            Invoke-Git pull --rebase origin main
            if ($oldHead) {
                & git diff --quiet $oldHead HEAD -- package-lock.json
                if ($LASTEXITCODE -ne 0) {
                    Write-Host 'package-lock.json changed - running npm install'
                    & npm install --no-audit --no-fund
                    if ($LASTEXITCODE -ne 0) { throw 'npm install failed' }
                }
            }
            if (-not (Test-PathQuiet -Path (Join-Path $RepoPath 'dist\index.html'))) {
                Write-Host 'building frontend (npm run build)'
                & npm run build
                if ($LASTEXITCODE -ne 0) { throw 'npm run build failed' }
            }
            Write-Ok 'update applied - restart via launcher.bat (keep its window open)'
        } catch {
            Write-Fail "apply failed: $($_.Exception.Message)"
        }
    }
} else {
    Write-Host '[DRY] -Apply not set: fetch/pull/npm/restart skipped (WhatIf-style dry run)'
    try {
        $counts = (& git rev-list --left-right --count 'HEAD...refs/remotes/origin/main' 2>$null)
        if ($counts) { Write-Host "ahead/behind vs cached origin/main: $counts (no fetch in dry mode)" }
    } catch { }
}

if ($script:Failed -gt 0) {
    Write-Host "SMOKE FAILED: $script:Failed problem(s)"
    exit 1
}
Write-Host 'SMOKE OK'
exit 0
