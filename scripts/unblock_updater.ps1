#Requires -Version 5.1
<#
    drmAIcu: one-shot unblock of a stuck update. Run manually, once.
    ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less files as ANSI (cp1251).

    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1 -DryRun
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1 -NoFetch   # skip network fetch, use cached origin/main

    Safety rule that prevents the old "call depth overflow" crash: a Run/Git result
    object is NEVER interpolated into a string. Out is flattened to a plain string at
    creation, and logging goes through Format-Run (code= + first line of out= only).
#>
[CmdletBinding()]
param(
    [string]$RepoPath = '',
    [switch]$DryRun,
    [switch]$NoIncoming,
    [switch]$NoBuild,
    [switch]$NoFetch,
    [switch]$Yes,
    [int]$ReadyTimeoutSec = 240,
    [int]$UpdateTimeoutSec = 1800
)

$ErrorActionPreference = 'Stop'
$Repo = if ($RepoPath) { $RepoPath } elseif (Test-Path (Join-Path $PSScriptRoot '..\launcher.bat')) { Split-Path -Parent $PSScriptRoot } else { $PSScriptRoot }
$Core = 'http://127.0.0.1:8080'
$Ui = 'http://127.0.0.1:5173'
$Ports = @(8080, 5173)
$Headers = @{ Origin = 'http://127.0.0.1:8080'; Accept = 'application/json' }
$LogDir = Join-Path $Repo 'logs'
if (-not (Test-Path $LogDir)) { $null = New-Item -ItemType Directory -Path $LogDir -Force }
$Log = Join-Path $LogDir ('unblock-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
$script:Sw = [System.Diagnostics.Stopwatch]::StartNew()

function Say {
    param([string]$Level, [string]$Message)
    $line = '[{0}] {1,-4} [+{2}s] {3}' -f (Get-Date -Format 'HH:mm:ss'), $Level, ([Math]::Round($script:Sw.Elapsed.TotalSeconds, 1)), $Message
    Write-Host $line
    Add-Content -LiteralPath $Log -Value $line -Encoding ASCII
}
function Run {
    # Out is ALWAYS a flat string; the returned object never contains itself or any other object.
    param([string]$Exe, [string[]]$Arguments, [string]$WorkDir = $Repo)
    $saved = (Get-Location).Path
    $t0 = [System.Diagnostics.Stopwatch]::StartNew()
    try {
        Set-Location -LiteralPath $WorkDir
        $out = & $Exe @Arguments 2>&1
        $flat = ((@($out) | ForEach-Object { [string]$_ }) -join "`n")
        $res = @([pscustomobject]@{ Code = [int]$LASTEXITCODE; Out = [string]$flat })
    }
    catch { $res = @([pscustomobject]@{ Code = -1; Out = [string]$_.Exception.Message }) }
    finally {
        Set-Location -LiteralPath $saved
        $t0.Stop()
        if ($t0.Elapsed.TotalSeconds -ge 1) {
            Say 'SLOW' ($Exe + ' ' + ($Arguments -join ' ') + ' took ' + [Math]::Round($t0.Elapsed.TotalSeconds, 1) + 's code=' + $res[0].Code)
        }
    }
    return $res
}
function Git { param([string[]]$Arguments) Run -Exe 'git' -Arguments (@('-C', $Repo) + $Arguments) | Select-Object -First 1 }
function Format-Run {
    # Render ONLY scalar fields of a Run result; never interpolate the object itself.
    param($Result)
    $lines = @([string]$Result.Out -split "`r?`n" | Where-Object { $_ -ne '' })
    $first = if ($lines.Count -gt 0) { $lines[0] } else { '' }
    if ($first.Length -gt 160) { $first = $first.Substring(0, 160) + '...' }
    return ('code=' + $Result.Code + ' out=''' + $first + '''')
}
function Short {
    param([string]$Text, [int]$Len)
    if ($null -eq $Text) { return '' }
    return $Text.Substring(0, [Math]::Min($Len, $Text.Length))
}
function Journal { param($Method, [string]$Path, $Body = $null, [int]$TimeoutSec = 60)
    $uri = $Core + $Path
    try {
        if ($null -eq $Body) {
            $data = Invoke-RestMethod -Method $Method -Uri $uri -Headers $Headers -TimeoutSec $TimeoutSec -UseBasicParsing
        }
        else {
            $data = Invoke-RestMethod -Method $Method -Uri $uri -Headers $Headers -ContentType 'application/json' -Body ($Body | ConvertTo-Json -Compress -Depth 5) -TimeoutSec $TimeoutSec -UseBasicParsing
        }
        return [pscustomobject]@{ Ok = $true; Data = $data; Body = '' }
    }
    catch {
        $detail = ''
        try { $detail = [string]$_.ErrorDetails.Message } catch { }
        if (-not $detail) { $detail = $_.Exception.Message }
        return [pscustomobject]@{ Ok = $false; Data = $null; Body = $detail }
    }
}
function PortOwners {
    $map = @{}
    foreach ($line in @(& netstat -ano 2>$null)) {
        $f = @(([string]$line) -split '\s+' | Where-Object { $_ -ne '' })
        if ($f.Count -lt 5 -or $f[0] -ne 'TCP' -or $f[3] -ne 'LISTENING') { continue }
        $local = [string]$f[1]
        $port = [int]$local.Substring($local.LastIndexOf(':') + 1)
        if ($Ports -notcontains $port) { continue }
        $procId = [int]([string]$f[4])
        if (-not $map.ContainsKey($port)) { $map[$port] = @() }
        if ($map[$port] -notcontains $procId) { $map[$port] += $procId }
    }
    return $map
}
function Owned { param([int]$TargetId)
    $cl = ''
    try { $cl = [string](Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $TargetId)).CommandLine } catch { return $false }
    if (-not $cl) { return $false }
    $inRepo = $cl.IndexOf($Repo, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
    $isOurs = ($cl -like '*main.py*') -or ($cl -like '*frontend_server.py*') -or ($cl -like '*launcher_supervisor.py*') -or ($cl -like '*launcher.bat*')
    return ($inRepo -and $isOurs)
}

Say 'INFO' ('repo: ' + $Repo + '  (log: ' + $Log + ')')
if ($DryRun) { Say 'INFO' 'DRY RUN: nothing is changed' }

Say 'STEP' 'diagnostics'
# local checks first (sub-second): HEAD + dirty count print BEFORE any network call
Say 'INFO' 'diag: local git (rev-parse HEAD, status --porcelain)'
$headR = Git @('rev-parse', 'HEAD')
$head = ([string]$headR.Out).Trim()
$dirtyR = Git @('status', '--porcelain')
$dirty = @(([string]$dirtyR.Out) -split "`n" | Where-Object { $_.Trim() })
Say 'INFO' ('HEAD ' + (Short $head 12) + '  [' + (Format-Run $headR) + ']')
Say 'INFO' ('git changes: ' + $dirty.Count)
if ($DryRun -or $NoFetch) {
    Say 'INFO' ('diag: fetch skipped (' + $(if ($DryRun) { 'DRY RUN' } else { 'NoFetch' }) + ') - using cached origin/main')
}
else {
    Say 'INFO' 'diag: git fetch --no-tags origin (network - the only slow step)...'
    $fetchR = Git @('fetch', '--no-tags', 'origin')
    if ($fetchR.Code -ne 0) { Say 'WARN' ('fetch failed: ' + (Format-Run $fetchR) + ' - falling back to cached origin/main') }
}
Say 'INFO' 'diag: origin/main + ahead/behind (local)'
$originR = Git @('rev-parse', '--verify', 'origin/main')
$origin = ([string]$originR.Out).Trim()
$countsR = Git @('rev-list', '--left-right', '--count', 'HEAD...origin/main')
$counts = ([string]$countsR.Out).Trim()
Say 'INFO' ('origin/main ' + (Short $origin 12) + ' | diff(ahead/behind) ' + $counts + '  [' + (Format-Run $countsR) + ']')
Say 'INFO' 'diag: journal'
$journalPath = Join-Path $Repo 'data\updater\journal.json'
if (Test-Path $journalPath) {
    try {
        $j = Get-Content -LiteralPath $journalPath -Raw | ConvertFrom-Json
        Say 'INFO' ('journal: state=' + $j.state + ' id=' + $j.id + ' code=' + $j.error_code + ' pid=' + $j.process_pid)
    }
    catch { Say 'WARN' ('cannot parse journal: ' + $_.Exception.Message) }
}
else { Say 'INFO' 'journal: absent' }
Say 'INFO' 'diag: ports :8080/:5173 (netstat -ano)'
$owners = PortOwners
foreach ($port in @($owners.Keys)) { Say 'INFO' ('port :' + $port + ' pid ' + (@($owners[$port]) -join ',')) }

if (-not ($Yes -or $DryRun)) {
    $answer = Read-Host 'Stop drmAIcu, set the journal aside, restart the panel and run the update? [Y/n]'
    if ($answer -and -not $answer.Trim().ToLower().StartsWith('y')) { Say 'WARN' 'cancelled'; exit 1 }
}

Say 'STEP' 'stop Core/UI/watchdog of this repository only'
$targets = @()
foreach ($port in @($owners.Keys)) {
    foreach ($procId in @($owners[$port])) {
        if (-not (Owned -TargetId $procId)) { Say 'WARN' ('foreign process pid ' + $procId + ' on :' + $port + ' - left untouched'); continue }
        $targets += [pscustomobject]@{ Id = $procId; Kind = 'child' }
    }
}
try {
    foreach ($p in @(Get-CimInstance Win32_Process)) {
        $cl = [string]$p.CommandLine
        if (-not $cl -or $cl.IndexOf($Repo, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
        if ($cl -like '*launcher_supervisor.py*' -or $cl -like '*launcher.bat*') {
            $targets += [pscustomobject]@{ Id = [int]$p.ProcessId; Kind = 'supervisor' }
        }
    }
}
catch { Say 'WARN' 'cannot read process list (Get-CimInstance)' }
# distinct by PID (the old Sort-Object Kind -Unique kept at most one process per kind and left the rest alive)
$targets = @($targets | Sort-Object Id -Unique)
foreach ($t in @($targets)) {
    if ($t.Id -eq $PID) { continue }
    Say 'INFO' ('stop pid ' + $t.Id + ' (' + $t.Kind + ')')
    if (-not $DryRun) { try { Stop-Process -Id $t.Id -Force -ErrorAction Stop } catch { Say 'WARN' ('pid ' + $t.Id + ': ' + $_.Exception.Message) } }
}
if (-not $DryRun) {
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline -and (PortOwners).Count -gt 0) { Start-Sleep -Milliseconds 500 }
    if ((PortOwners).Count -gt 0) { Say 'FAIL' 'ports are still busy - close the owner manually'; exit 1 }
    Say 'OK' 'ports :8080/:5173 are free'
    foreach ($name in @('restart.flag', 'restart-elevated.flag')) {
        $flag = Join-Path $Repo $name
        if (Test-Path $flag) { Remove-Item -LiteralPath $flag -Force; Say 'INFO' ('removed stale ' + $name) }
    }
}

Say 'STEP' 'journal aside (kept, not deleted)'
$backupDir = Join-Path $Repo 'data\updater\backup'
if ($DryRun) {
    Say 'INFO' ('DRY RUN: would move ' + $journalPath + ' -> ' + $backupDir)
}
else {
    if (-not (Test-Path $backupDir)) { $null = New-Item -ItemType Directory -Path $backupDir -Force }
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    foreach ($src in @($journalPath, ($journalPath + '.tmp'))) {
        if (-not (Test-Path $src)) { continue }
        $suffix = if ($src.EndsWith('.tmp')) { '.tmp' } else { '' }
        $dst = Join-Path $backupDir ('journal-' + $stamp + $suffix + '.json')
        Move-Item -LiteralPath $src -Destination $dst -Force
        Say 'OK' ('journal moved to ' + $dst)
    }
}

Say 'STEP' 'git + frontend'
if ($DryRun) { Say 'INFO' 'DRY RUN: git/npm steps skipped' }
else {
    $parts = $counts -split '\s+'
    $ahead = if ($parts.Count -gt 0) { [int]$parts[0] } else { 0 }
    $behind = if ($parts.Count -gt 1) { [int]$parts[1] } else { 0 }
    if ($ahead -gt 0 -or $dirty.Count -gt 0) {
        Say 'WARN' ('manual git state (ahead=' + $ahead + ', changes=' + $dirty.Count + '): ff-only merge skipped, the panel will keep its backup flow')
    }
    elseif ($behind -gt 0) {
        $merge = Git @('merge', '--ff-only', 'origin/main')
        if ($merge.Code -eq 0) { Say 'OK' ('main fast-forwarded, ' + $behind + ' commit(s)') } else { Say 'WARN' ('merge failed: ' + (Format-Run $merge)) }
    }
    else { Say 'OK' 'code is up to date' }

    if (-not $NoBuild) {
        $npm = (Get-Command 'npm.cmd' -ErrorAction SilentlyContinue)
        if (-not $npm) { $npm = (Get-Command 'npm' -ErrorAction SilentlyContinue) }
        if (-not $npm) { Say 'WARN' 'npm not found - build skipped' }
        elseif (-not (Test-Path (Join-Path $Repo 'node_modules'))) {
            Say 'STEP' 'npm ci (node_modules is missing)'
            $r = Run -Exe $npm.Source -Arguments @('ci', '--no-audit', '--no-fund') | Select-Object -First 1
            if ($r.Code -ne 0) { Say 'FAIL' ('npm ci: ' + (Format-Run $r)); exit 1 }
        }
        if ($npm -and $behind -gt 0) {
            Say 'STEP' 'npm run build'
            $r = Run -Exe $npm.Source -Arguments @('run', 'build') | Select-Object -First 1
            if ($r.Code -ne 0) { Say 'FAIL' ('npm run build: ' + (Format-Run $r)); exit 1 }
            Say 'OK' 'dist rebuilt'
        }
    }
}

Say 'STEP' 'start launcher.bat'
if ($DryRun) { Say 'INFO' 'DRY RUN: launcher.bat not started'; Say 'OK' 'dry run finished'; exit 0 }
Start-Process -FilePath (Join-Path $Repo 'launcher.bat') -WorkingDirectory $Repo
$watch = [System.Diagnostics.Stopwatch]::StartNew()
$ready = $false
while ($watch.Elapsed.TotalSeconds -lt $ReadyTimeoutSec) {
    $coreOk = $false
    $uiOk = $false
    try { $coreOk = (Invoke-WebRequest -Uri ($Core + '/api/version') -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200 } catch { }
    try { $uiOk = (Invoke-WebRequest -Uri $Ui -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200 } catch { }
    if ($coreOk -and $uiOk) { $ready = $true; break }
    Start-Sleep -Seconds 1
}
if (-not $ready) { Say 'FAIL' ('panel is not ready in ' + $ReadyTimeoutSec + 's - read the launcher window'); exit 1 }
Say 'OK' ('panel is ready in ' + [Math]::Round($watch.Elapsed.TotalSeconds, 1) + 's')
Start-Process $Ui

if ($NoIncoming) { Say 'OK' 'NoIncoming: press the orange button in the panel'; exit 0 }

Say 'STEP' 'POST /api/updates/incoming'
$incoming = Journal 'POST' '/api/updates/incoming' $null $UpdateTimeoutSec
if (-not $incoming.Ok) { Say 'FAIL' ('incoming: ' + $incoming.Body); exit 1 }
Say 'OK' 'incoming finished'
$behindNow = 0
try { $behindNow = [int]$incoming.Data.plan.behind } catch { }
if ($behindNow -le 0) { Say 'OK' 'code was already up to date - nothing to apply'; Say 'OK' ('done - log: ' + $Log); exit 0 }

$deadline = (Get-Date).AddSeconds($UpdateTimeoutSec)
$restartSent = $false
$completed = $false
while ((Get-Date) -lt $deadline) {
    $state = Journal 'GET' '/api/updates/state'
    if (-not $state.Ok) { Start-Sleep -Seconds 2; continue }
    $journal = $state.Data.journal
    if ($null -eq $journal) { Start-Sleep -Seconds 2; continue }
    $name = [string]$journal.state
    if ($name -eq 'COMPLETED') { Say 'OK' ('update completed, version ' + [string]$journal.running_version); $completed = $true; break }
    if ($name -eq 'FAILED' -or $name -eq 'RECOVERY_REQUIRED' -or $name -eq 'UPDATE_NEEDS_REPAIR') {
        Say 'FAIL' ($name + ' (' + [string]$journal.error_code + '): ' + [string]$journal.error); exit 1
    }
    if ($name -eq 'RESTART_REQUIRED' -and -not $restartSent) {
        Say 'STEP' ('POST /api/updates/restart (' + [string]$journal.id + ')')
        $restart = Journal 'POST' '/api/updates/restart' @{ operation_id = [string]$journal.id } 180
        if (-not $restart.Ok) { Say 'FAIL' ('restart: ' + $restart.Body); exit 1 }
        $restartSent = $true
        Say 'OK' 'restart requested'
    }
    Start-Sleep -Seconds 3
}
if (-not $completed -and -not $restartSent) { Say 'WARN' 'no restart was needed' }
if (-not $completed) { Say 'WARN' ('update did not reach COMPLETED in ' + $UpdateTimeoutSec + 's - check the panel (state via GET /api/updates/state)') }
Say 'OK' ('done - log: ' + $Log)
exit 0
