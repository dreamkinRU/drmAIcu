#Requires -Version 5.1
<#
.SYNOPSIS
    Unblocks the Update Manager when the journal is stuck (e.g. RESTART_REQUIRED with a dead PID)
    and ports :8080/:5173 are held by stale processes.
.DESCRIPTION
    Always runs diagnostics first: HEAD vs origin/main, ahead/behind, dirty file count,
    updater journal state, listeners on :8080 and :5173 (with PIDs). Logs to logs\unblock-<ts>.log.
    On confirmation (or -Yes) it stops the processes holding :8080/:5173 and moves
    data\updater\journal.json aside (journal.json.unblock-<ts>.bak) so the updater treats the
    install as IDLE. Afterwards restart launcher.bat and run the update from the UI.
    Rules: ASCII-only, no BOM; paths containing $ stay in single quotes; git only via "& git $args".
.PARAMETER RepoPath
    Installation path of the project. Default: 'G:\\Mega\\git\\drmAIcu'
.PARAMETER Yes
    Skip the confirmation prompt (for automation).
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$RepoPath = 'G:\\Mega\\git\\drmAIcu',
    [switch]$Yes
)

$ErrorActionPreference = 'Stop'
$script:LogPath = $null

function Write-Log {
    param([string]$Level, [string]$Msg)
    $line = '[{0}] {1} {2}' -f (Get-Date -Format 'HH:mm:ss'), $Level, $Msg
    Write-Host $line
    if ($script:LogPath) { Add-Content -LiteralPath $script:LogPath -Value $line -Encoding ASCII }
}

function Invoke-Git {
    # git is invoked ONLY via "& git $args".
    # Out is flattened to a plain string, so a result object can never contain itself
    # (the old version returned nested hashtables and stringifying them overflowed the call depth).
    param([string[]]$Args)
    $raw = & git $Args 2>&1
    $code = $LASTEXITCODE
    $out = if ($null -eq $raw) { '' } elseif ($raw -is [string]) { $raw } else { ($raw | Out-String).TrimEnd() }
    [pscustomobject]@{ Code = [int]$code; Out = [string]$out }
}

function Format-Git {
    # Render ONLY scalar fields of a result; never interpolate the result object itself.
    param($Result)
    $first = @($Result.Out -split "`r?`n" | Where-Object { $_ -ne '' } | Select-Object -First 1)
    if ($first.Count -eq 0) { $firstText = '' } else { $firstText = [string]$first[0] }
    if ($firstText.Length -gt 120) { $firstText = $firstText.Substring(0, 120) + '...' }
    return 'code={0} out=''{1}''' -f $Result.Code, $firstText
}

function Get-PortPid {
    param([int]$Port)
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -First 1
        if ($conn) { return [int]$conn.OwningProcess }
        return 0
    } catch { }
    $out = & netstat -ano 2>$null
    if ($out) {
        foreach ($line in @($out)) {
            if ($line -match 'LISTENING' -and $line -match (':{0}\s' -f $Port)) {
                $parts = $line.Trim() -split '\s+'
                $last = $parts[$parts.Count - 1]
                if ($last -match '^\d+$') { return [int]$last }
            }
        }
    }
    return 0
}

if (-not (Test-Path -LiteralPath $RepoPath)) {
    Write-Host "[ERROR] repo path not found: '$RepoPath'"
    exit 1
}
Set-Location -LiteralPath $RepoPath

$logsDir = Join-Path $RepoPath 'logs'
if (-not (Test-Path -LiteralPath $logsDir)) { New-Item -ItemType Directory -Path $logsDir | Out-Null }
$script:LogPath = Join-Path $logsDir ('unblock-{0}.log' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
Write-Log INFO "repo: $RepoPath  (log: $script:LogPath)"

Write-Log INFO 'STEP diagnostics'
try {
    $head = Invoke-Git @('rev-parse', 'HEAD')
    $origin = Invoke-Git @('rev-parse', 'refs/remotes/origin/main')
    $diff = Invoke-Git @('rev-list', '--left-right', '--count', 'HEAD...refs/remotes/origin/main')
    Write-Log INFO ("HEAD {0} | origin/main {1} | diff(ahead/behind) {2}" -f (Format-Git $head), (Format-Git $origin), (Format-Git $diff))
    $changes = Invoke-Git @('status', '--porcelain')
    $changeLines = @($changes.Out -split "`r?`n" | Where-Object { $_ -ne '' })
    Write-Log INFO ("git changes: {0}" -f $changeLines.Count)
} catch {
    Write-Log WARN "git diagnostics failed: $($_.Exception.Message)"
}

$journalPath = Join-Path $RepoPath 'data\updater\journal.json'
if (Test-Path -LiteralPath $journalPath) {
    try {
        $journal = Get-Content -LiteralPath $journalPath -Raw | ConvertFrom-Json
        Write-Log INFO ("journal: state={0} code={1} pid={2} rebuild={3}" -f $journal.state, $journal.code, $journal.process_pid, $journal.rebuild)
    } catch {
        Write-Log WARN "cannot parse updater journal: $($_.Exception.Message)"
    }
} else {
    Write-Log INFO 'journal: absent (IDLE)'
}

$portPids = @{}
foreach ($port in @(8080, 5173)) {
    $pid = Get-PortPid -Port $port
    $portPids[$port] = $pid
    if ($pid -gt 0) { Write-Log INFO "port :$port pid $pid" } else { Write-Log INFO "port :$port free" }
}

$answer = 'y'
if (-not $Yes) {
    $answer = Read-Host 'Stop drmAIcu, set the journal aside, restart the panel and run the update? [Y/n]'
    if ([string]::IsNullOrWhiteSpace($answer)) { $answer = 'y' }
}
if ($answer -notmatch '^(y|yes)$') {
    Write-Log INFO 'aborted - nothing changed'
    exit 0
}

foreach ($port in @(8080, 5173)) {
    $pid = $portPids[$port]
    if ($pid -gt 0 -and $PSCmdlet.ShouldProcess("pid $pid listening on :$port", 'Stop-Process')) {
        try {
            Stop-Process -Id $pid -Force -ErrorAction Stop
            Write-Log INFO "stopped pid $pid (port :$port)"
        } catch {
            Write-Log WARN "cannot stop pid $pid (port :$port): $($_.Exception.Message)"
        }
    }
}

if (Test-Path -LiteralPath $journalPath) {
    $aside = Join-Path (Split-Path -Parent $journalPath) ('journal.json.unblock-{0}.bak' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
    if ($PSCmdlet.ShouldProcess($journalPath, "Move-Item to $aside")) {
        Move-Item -LiteralPath $journalPath -Destination $aside
        Write-Log INFO "journal moved aside: $aside"
    }
} else {
    Write-Log INFO 'no journal to move aside'
}

Write-Log INFO 'next: run launcher.bat (keep its window open), then Update Manager: check -> incoming -> apply'
exit 0
