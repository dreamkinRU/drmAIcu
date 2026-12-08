#Requires -Version 5.1
<#
    drmAIcu: one-shot unblock of a stuck update. Run manually, once.
    ASCII-only on purpose: Windows PowerShell 5.1 reads BOM-less files as ANSI (cp1251).

    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1 -DryRun
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1 -NoFetch   # skip network fetch, use cached origin/main
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\unblock_updater.ps1 -DiagOnly # read-only: collect a compact diag bundle into logs\diag-*.txt and exit

    Safety rules that prevent the old "call depth overflow" crash:
    1) never define a function named like an external exe (e.g. 'Git' shadows native
       'git' - PowerShell names are case-insensitive and functions win over native
       commands, so '& git' would recurse into the function forever); Run resolves the
       exe via Get-Command -CommandType Application and calls the full path;
    2) a Run/Run-Git result object is NEVER interpolated into a string - Out is flattened
       to a plain string at creation and logging goes through Format-Run (code= + first
       line of out= only).
#>
[CmdletBinding()]
param(
    [string]$RepoPath = '',
    [switch]$DryRun,
    [switch]$DiagOnly,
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
$script:DiagArgs = ($PSBoundParameters.Keys -join ',')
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
    # resolve to the native .exe: a script function named like $Exe (e.g. 'Git' vs 'git' -
    # PowerShell names are case-insensitive and functions shadow native commands) would
    # otherwise call itself recursively until call-depth overflow
    $exePath = $Exe
    try { $exePath = (Get-Command -Name $Exe -CommandType Application -ErrorAction Stop).Source } catch { }
    try {
        Set-Location -LiteralPath $WorkDir
        # PS 5.1: with global $ErrorActionPreference='Stop', stderr of a native command
        # merged via 2>&1 becomes a terminating error (code lost, message empty).
        # Run the native call with EAP=Continue so $LASTEXITCODE stays the real exit code.
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = 'Continue'
        try { $out = & $exePath @Arguments 2>&1 }
        finally { $ErrorActionPreference = $prevEap }
        $flat = ((@($out) | ForEach-Object { [string]$_ }) -join "`n")
        # hard guard: if the captured output somehow contains a nested result object
        # (@{Code=...; Out=...}), never let it reach a log line - suppress and report.
        # NB: match '@{Code=' exactly - a bare '@{' also matches git output like 'stash@{0}'
        if ($flat -match '@\{Code\s*=') {
            Say 'WARN' ('Run ' + $exePath + ' ' + ($Arguments -join ' ') + ': output contained a nested object (raw length ' + $flat.Length + '), suppressed. first 200 chars: ' + (Short $flat 200))
            $flat = '<nested-object output suppressed, raw length ' + $flat.Length + '>'
        }
        if ($flat.Length -gt 4000) { $flat = $flat.Substring(0, 4000) + '...<truncated>' }
        $res = @([pscustomobject]@{ Code = [int]$LASTEXITCODE; Out = [string]$flat })
    }
    catch {
        $msg = [string]$_.Exception.Message
        if (-not $msg) { $msg = $_.Exception.GetType().FullName }
        $res = @([pscustomobject]@{ Code = -1; Out = $msg })
    }
    finally {
        Set-Location -LiteralPath $saved
        $t0.Stop()
        if ($t0.Elapsed.TotalSeconds -ge 1) {
            Say 'SLOW' ($exePath + ' ' + ($Arguments -join ' ') + ' took ' + [Math]::Round($t0.Elapsed.TotalSeconds, 1) + 's code=' + $res[0].Code)
        }
    }
    return $res
}
# NB: deliberately NOT named 'Git' - a function named like the exe would shadow the native git and recurse
function Run-Git { param([string[]]$Arguments) Run -Exe 'git' -Arguments (@('-C', $Repo) + $Arguments) | Select-Object -First 1 }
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
function Test-Admin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $pr = New-Object Security.Principal.WindowsPrincipal($id)
        return $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}
function Get-ProcInfo { param([int]$TargetId)
    $name = ''; $cl = ''
    try {
        $p = Get-CimInstance Win32_Process -Filter ('ProcessId = ' + $TargetId)
        $name = [string]$p.Name
        $cl = [string]$p.CommandLine
    } catch { }
    [pscustomobject]@{ Name = $name; Cl = $cl }
}
function Owned {
    param([int]$TargetId, [string]$CommandLine = '')
    if (-not $CommandLine) { $CommandLine = (Get-ProcInfo -TargetId $TargetId).Cl }
    $isOurs = ($CommandLine -like '*main.py*') -or ($CommandLine -like '*frontend_server.py*') -or ($CommandLine -like '*launcher_supervisor.py*') -or ($CommandLine -like '*launcher.bat*')
    if ($isOurs) {
        $inRepo = ($CommandLine.IndexOf($Repo, [System.StringComparison]::OrdinalIgnoreCase) -ge 0) -or
                  ($CommandLine.IndexOf($Repo.Replace('\', '/'), [System.StringComparison]::OrdinalIgnoreCase) -ge 0)
        if ($inRepo) { return $true }
        # entrypoint without repo path in cmdline (spawned with cwd=repo): confirm via executable name
        $name = (Get-ProcInfo -TargetId $TargetId).Name
        return ($name -match '^(python|pythonw|node|cmd)\.exe$')
    }
    # CommandLine unreadable (other user / elevated): a python/node listener on our own ports is ours
    if (-not $CommandLine) {
        $name = (Get-ProcInfo -TargetId $TargetId).Name
        return ($name -match '^(python|pythonw|node)\.exe$')
    }
    return $false
}
function Join-Lines { param([string]$Text, [int]$Max = 1500)
    # flatten multi-line command output into one compact ' | '-joined line
    if ($null -eq $Text) { return '' }
    $flat = ((@([string]$Text -split "`r?`n") | Where-Object { $_ -ne '' }) -join ' | ')
    return Short $flat $Max
}
function Collect-Diag {
    # Read-only snapshot of everything needed to diagnose a stuck update master.
    # One compact ASCII bundle: key=value lines + single-line JSON blobs. Returns the bundle path.
    $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
    $bundle = Join-Path $LogDir ('diag-' + $stamp + '.txt')
    function WL { param([string]$Line) Add-Content -LiteralPath $bundle -Value $Line -Encoding ASCII }
    WL ('diag-bundle v1 stamp=' + $stamp)
    WL ('repo=' + $Repo)
    WL ('script=' + $PSCommandPath + ' args=' + $script:DiagArgs)
    WL ('admin=' + (Test-Admin))
    WL '--- git ---'
    $gitDir = (Run-Git @('rev-parse', '--git-dir') | Select-Object -First 1)
    WL ('git_dir=' + (Join-Lines $gitDir.Out 200) + ' ' + (Format-Run $gitDir))
    $headR = Run-Git @('rev-parse', 'HEAD'); WL ('head=' + (Join-Lines $headR.Out 80) + ' ' + (Format-Run $headR))
    $originR = Run-Git @('rev-parse', '--verify', 'origin/main'); WL ('origin_main=' + (Join-Lines $originR.Out 80) + ' ' + (Format-Run $originR))
    $countsR = Run-Git @('rev-list', '--left-right', '--count', 'HEAD...origin/main'); WL ('ahead_behind=' + (Join-Lines $countsR.Out 40) + ' ' + (Format-Run $countsR))
    $stR = Run-Git @('status', '--porcelain'); WL ('status=' + (Join-Lines $stR.Out 1200))
    $diffCached = Run-Git @('diff', '--cached', '--stat'); WL ('diff_cached_stat=' + (Join-Lines $diffCached.Out 800))
    $diffCachedFull = Run-Git @('diff', '--cached'); WL ('diff_cached=' + (Join-Lines $diffCachedFull.Out 2000))
    $diffWt = Run-Git @('diff', '--stat'); WL ('diff_worktree_stat=' + (Join-Lines $diffWt.Out 800))
    $stashR = Run-Git @('stash', 'list', '--format=%gd %h %gs'); WL ('stash=' + (Join-Lines $stashR.Out 800))
    $refsR = Run-Git @('for-each-ref', 'refs/drmaicu/update-backups/', '--format=%(refname) %(objectname:short)'); WL ('backup_refs=' + (Join-Lines $refsR.Out 800))
    $logR = Run-Git @('reflog', '-n', '10', '--format=%h %gd %gs'); WL ('reflog=' + (Join-Lines $logR.Out 800))
    $unmR = Run-Git @('ls-files', '-u'); WL ('unmerged=' + (Join-Lines $unmR.Out 800) + ' ' + (Format-Run $unmR))
    $gitRoot = if ($gitDir.Code -eq 0) { (Join-Path $Repo ([string]$gitDir.Out).Trim()) } else { (Join-Path $Repo '.git') }
    $lockFlags = @()
    foreach ($f in @('MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD', 'index.lock', 'config.lock', 'shallow.lock')) {
        if (Test-Path (Join-Path $gitRoot $f)) { $lockFlags += $f }
    }
    WL ('git_in_progress_files=' + ($lockFlags -join ','))
    WL '--- updater data dir ---'
    $updDir = Join-Path $Repo 'data\updater'
    if (Test-Path $updDir) {
        foreach ($f in @(Get-ChildItem -LiteralPath $updDir -Force -ErrorAction SilentlyContinue)) {
            $sz = if ($f.PSIsContainer) { '<dir>' } else { [string]$f.Length }
            WL ('file=' + $f.Name + ' size=' + $sz)
        }
        $jPath = Join-Path $updDir 'journal.json'
        if (Test-Path $jPath) {
            try { WL ('journal.json=' + ((Get-Content -LiteralPath $jPath -Raw) -replace "`r?`n", ' ')) } catch { WL ('journal.json=<unreadable: ' + $_.Exception.Message + '>') }
        } else { WL 'journal.json=<absent>' }
        WL ('journal.tmp_present=' + [int](Test-Path ($jPath + '.tmp')))
        if (Test-Path ($jPath + '.tmp')) { try { WL ('journal.tmp=' + ((Get-Content -LiteralPath ($jPath + '.tmp') -Raw) -replace "`r?`n", ' ')) } catch { } }
        $holder = Join-Path $updDir 'operation.lock.holder'
        if (Test-Path $holder) { try { WL ('lock_holder=' + (Get-Content -LiteralPath $holder -Raw).Trim()) } catch { WL 'lock_holder=<unreadable>' } } else { WL 'lock_holder=<absent>' }
        $backups = Join-Path $updDir 'backups'
        if (Test-Path $backups) {
            $b = @(Get-ChildItem -LiteralPath $backups -Force -ErrorAction SilentlyContinue | ForEach-Object { $_.Name + ':' + $_.Length })
            WL ('backups=' + ($b -join ' '))
        } else { WL 'backups=<absent>' }
        $hist = Join-Path $updDir 'history'
        if (Test-Path $hist) { WL ('history_records=' + @(Get-ChildItem -LiteralPath $hist -Force -ErrorAction SilentlyContinue).Count) } else { WL 'history=<absent>' }
    } else { WL ('data/updater=<absent>') }
    foreach ($f in @('restart.flag', 'restart-elevated.flag')) { WL ($f + '_present=' + [int](Test-Path (Join-Path $Repo $f))) }
    WL '--- api (core :8080) ---'
    foreach ($ep in @('/api/updates/state', '/api/updates/progress', '/api/updates/diagnostics', '/api/updates/overview', '/api/updates/history', '/api/updates/versions')) {
        $r = Journal 'GET' $ep $null 15
        $tag = 'api' + ($ep -replace '/', '_')
        if ($r.Ok) {
            try { WL ($tag + '=' + ($r.Data | ConvertTo-Json -Compress -Depth 10)) } catch { WL ($tag + '=<json fail: ' + $_.Exception.Message + '>') }
        } else { WL ($tag + '=ERROR ' + (Short ($r.Body -replace "`r?`n", ' ') 300)) }
    }
    WL '--- ports/processes ---'
    $owners = PortOwners
    if ($owners.Count -eq 0) { WL 'ports=free' }
    foreach ($port in @($owners.Keys)) {
        foreach ($procId in @($owners[$port])) {
            $pi = Get-ProcInfo -TargetId $procId
            WL ('port=' + $port + ' pid=' + $procId + ' name=' + $pi.Name + ' cmd=' + (Short $pi.Cl 300))
        }
    }
    WL '--- logs dir ---'
    $logFiles = @(Get-ChildItem -LiteralPath $LogDir -Filter '*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
    foreach ($lf in @($logFiles | Select-Object -First 20)) { WL ('log=' + $lf.Name + ' size=' + $lf.Length + ' mtime=' + $lf.LastWriteTime.ToString('yyyy-MM-dd HH:mm:ss')) }
    $newest = @($logFiles | Where-Object { $_.FullName -ne $Log } | Select-Object -First 1)
    if ($newest) {
        WL ('--- tail ' + $newest.Name + ' (last 40 lines) ---')
        try { WL ((@($newest | Get-Content -Tail 40) -join "`n")) } catch { WL '<tail failed>' }
    }
    WL 'diag-bundle end'
    return $bundle
}

Say 'INFO' ('repo: ' + $Repo + '  (log: ' + $Log + ')')
if (-not (Test-Admin)) { Say 'WARN' 'not running elevated - processes of elevated/other-user sessions cannot be stopped here (access denied); consider Run as administrator' }
if ($DryRun) { Say 'INFO' 'DRY RUN: nothing is changed' }

# self-check: is the local script the same as the tracked remote copy?
Say 'INFO' 'diag: self-check scripts\unblock_updater.ps1 vs remote'
try {
    $localHash = ([string](Run-Git @('hash-object', 'scripts/unblock_updater.ps1')).Out).Trim()
    $remoteRef = $null; $remoteHash = ''
    foreach ($ref in @('origin/main', 'origin/vibe/unblock-updater-fix-a382d4')) {
        # NB: 'ref:path' in git always uses forward slashes, even on Windows
        $r = Run-Git @('rev-parse', '--verify', '--quiet', ($ref + ':scripts/unblock_updater.ps1'))
        if ($r.Code -eq 0 -and ([string]$r.Out).Trim()) { $remoteRef = $ref; $remoteHash = ([string]$r.Out).Trim(); break }
    }
    if ($remoteRef) {
        if ($localHash -eq $remoteHash) { Say 'OK' ('script matches ' + $remoteRef + ' (' + (Short $localHash 12) + ')') }
        else { Say 'WARN' ('local scripts\unblock_updater.ps1 differs from ' + $remoteRef + ' (local ' + (Short $localHash 12) + ' vs remote ' + (Short $remoteHash 12) + ') - update: git fetch origin; git checkout ' + $remoteRef + ' -- scripts\unblock_updater.ps1') }
    }
    else { Say 'INFO' 'remote copy of the script not found - self-check skipped' }
}
catch { Say 'INFO' ('self-check skipped: ' + $_.Exception.Message) }

Say 'STEP' 'diagnostics'
# local checks first: HEAD prints immediately, then tracked-only status (fast even on a Mega-synced drive)
Say 'INFO' 'diag: git rev-parse HEAD (local)'
$headR = Run-Git @('rev-parse', 'HEAD')
$head = ([string]$headR.Out).Trim()
Say 'INFO' ('HEAD ' + (Short $head 12) + '  [' + (Format-Run $headR) + ']')
Say 'INFO' 'diag: git status --porcelain --untracked-files=no (local, tracked changes only)'
$dirtyR = Run-Git @('status', '--porcelain', '--untracked-files=no')
$dirty = @(([string]$dirtyR.Out) -split "`n" | Where-Object { $_.Trim() })
Say 'INFO' ('git changes (tracked): ' + $dirty.Count)
if ($DryRun -or $NoFetch) {
    Say 'INFO' ('diag: fetch skipped (' + $(if ($DryRun) { 'DRY RUN' } else { 'NoFetch' }) + ') - using cached origin/main')
}
else {
    Say 'INFO' 'diag: git fetch --no-tags origin (network - the only slow step)...'
    $fetchR = Run-Git @('fetch', '--no-tags', 'origin')
    if ($fetchR.Code -ne 0) { Say 'WARN' ('fetch failed: ' + (Format-Run $fetchR) + ' - falling back to cached origin/main') }
}
Say 'INFO' 'diag: origin/main + ahead/behind (local)'
$originR = Run-Git @('rev-parse', '--verify', 'origin/main')
$origin = ([string]$originR.Out).Trim()
$countsR = Run-Git @('rev-list', '--left-right', '--count', 'HEAD...origin/main')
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

Say 'STEP' 'diag bundle (read-only snapshot -> logs\diag-*.txt)'
$bundlePath = Collect-Diag
Say 'OK' ('diag bundle written: ' + $bundlePath)
if ($DiagOnly) { Say 'OK' 'DiagOnly: nothing was changed; send this bundle for analysis'; exit 0 }

if (-not ($Yes -or $DryRun)) {
    $answer = Read-Host 'Stop drmAIcu, set the journal aside, restart the panel and run the update? [Y/n]'
    if ($answer -and -not $answer.Trim().ToLower().StartsWith('y')) { Say 'WARN' 'cancelled'; exit 1 }
}

Say 'STEP' 'stop Core/UI/watchdog of this repository only'
$targets = @()
foreach ($port in @($owners.Keys)) {
    foreach ($procId in @($owners[$port])) {
        $pi = Get-ProcInfo -TargetId $procId
        if (-not (Owned -TargetId $procId -CommandLine $pi.Cl)) { Say 'WARN' ('foreign process pid ' + $procId + ' on :' + $port + ' - left untouched; name=' + $pi.Name + ' cmd=' + (Short $pi.Cl 200)); continue }
        $targets += [pscustomobject]@{ Id = $procId; Kind = 'child' }
    }
}
try {
    foreach ($p in @(Get-CimInstance Win32_Process)) {
        $cl = [string]$p.CommandLine
        if (-not $cl) { continue }
        # entrypoints are unambiguous; they may run with a relative path (cwd=repo), so match before the repo-path filter
        if ($cl -like '*launcher_supervisor.py*' -or $cl -like '*launcher.bat*') {
            if ($cl.IndexOf($Repo, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -or $cl.IndexOf('launcher_supervisor.py') -ge 0) {
                $targets += [pscustomobject]@{ Id = [int]$p.ProcessId; Kind = 'supervisor' }
            }
            continue
        }
        if ($cl.IndexOf($Repo, [System.StringComparison]::OrdinalIgnoreCase) -lt 0) { continue }
    }
}
catch { Say 'WARN' 'cannot read process list (Get-CimInstance)' }
# distinct by PID (the old Sort-Object Kind -Unique kept at most one process per kind and left the rest alive)
$targets = @($targets | Sort-Object Id -Unique)
foreach ($t in @($targets)) {
    if ($t.Id -eq $PID) { continue }
    Say 'INFO' ('stop pid ' + $t.Id + ' (' + $t.Kind + ')')
    if (-not $DryRun) {
        $stopped = $false
        try { Stop-Process -Id $t.Id -Force -ErrorAction Stop; $stopped = $true }
        catch {
            $tk = Run -Exe 'taskkill' -Arguments @('/F', '/PID', [string]$t.Id) | Select-Object -First 1
            if ($tk.Code -eq 0) { $stopped = $true } else { Say 'WARN' ('pid ' + $t.Id + ': Stop-Process failed (' + $_.Exception.Message + '); taskkill: ' + (Format-Run $tk)) }
        }
        if ($stopped) { Say 'OK' ('stopped pid ' + $t.Id) }
        else { Say 'WARN' ('pid ' + $t.Id + ' still running - likely an elevated/other-user session; rerun this script from an elevated PowerShell (Run as administrator)' ) }
    }
}
if (-not $DryRun) {
    $deadline = (Get-Date).AddSeconds(30)
    while ((Get-Date) -lt $deadline -and (PortOwners).Count -gt 0) { Start-Sleep -Milliseconds 500 }
    if ((PortOwners).Count -gt 0) {
        $busy = PortOwners
        $desc = @($busy.Keys | ForEach-Object { (':' + $_ + ' pid ' + (@($busy[$_]) -join ',')) }) -join '; '
        Say 'FAIL' ('ports are still busy (' + $desc + ') - stop the owners manually (Task Manager / taskkill /F /PID) or rerun this script from an elevated PowerShell')
        exit 1
    }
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
        $merge = Run-Git @('merge', '--ff-only', 'origin/main')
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
