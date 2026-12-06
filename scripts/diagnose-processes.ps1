# diagnose-processes.ps1 - one-shot diagnostics for drmAIcu processes (Windows 10 native, ASCII-only, no BOM).
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\diagnose-processes.ps1
#         (optional) -SampleSec 3 -OutFile diagnose.txt
param(
    [int]$SampleSec = 3,
    [string]$OutFile = ""
)

$ErrorActionPreference = 'Continue'
$repo = Split-Path -Parent $PSScriptRoot
if ($OutFile -eq "") { $OutFile = Join-Path $repo ("diagnose-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + ".txt") }

function Write-Out([string]$line) {
    Write-Host $line
    Add-Content -Path $OutFile -Value $line -Encoding ASCII
}

Write-Out ("=== drmAIcu process diagnostics " + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss') + " ===")
Write-Out ("repo: " + $repo)

# 1) python/node processes (CIM gives CommandLine/Parent/Executable)
$procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python|node|npm|cmd|powershell' -and $_.CommandLine -match 'drmAIcu|main\.py|frontend_server|launcher' }
if (-not $procs) { $procs = Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python|node' } }

# CPU% sample over $SampleSec using ProcessorTime delta
$cpu0 = @{}
foreach ($p in $procs) { $cpu0[$p.ProcessId] = [double]$p.ProcessorTime.TotalSeconds }
Start-Sleep -Seconds $SampleSec
$cpu1 = @{}
foreach ($p in (Get-CimInstance Win32_Process | Where-Object { $cpu0.ContainsKey($_.ProcessId) })) { $cpu1[$p.ProcessId] = [double]$p.ProcessorTime.TotalSeconds }

# TCP connections per pid
$conns = @{}
foreach ($c in Get-NetTCPConnection -ErrorAction SilentlyContinue) {
    if (-not $conns.ContainsKey($c.OwningProcess)) { $conns[$c.OwningProcess] = "" }
    $conns[$c.OwningProcess] += "$($c.LocalAddress):$($c.LocalPort)->$($c.RemoteAddress):$($c.RemotePort)($($c.State));"
}

Write-Out ""
Write-Out ("--- drmAIcu-related processes (" + $procs.Count + ") ---")
Write-Out ("PID`tPPID`tCPU%({0}s)`tWS_MB`tPeakWS_MB`tThr`tHdl`tStart`tPorts`tExe`tCmd" -f $SampleSec)
foreach ($p in ($procs | Sort-Object WorkingSet -Descending)) {
    $cpuPct = 0.0
    if ($cpu1.ContainsKey($p.ProcessId) -and $cpu0.ContainsKey($p.ProcessId)) { $cpuPct = ($cpu1[$p.ProcessId] - $cpu0[$p.ProcessId]) / $SampleSec * 100.0 }
    $ports = if ($conns.ContainsKey($p.ProcessId)) { $conns[$p.ProcessId] } else { "-" }
    $start = try { ([datetime]$p.CreationDate).ToString('HH:mm:ss') } catch { '-' }
    $cmd = ($p.CommandLine -replace "`t", ' ')
    if ($cmd.Length -gt 160) { $cmd = $cmd.Substring(0, 157) + '...' }
    Write-Out ("{0}`t{1}`t{2:N1}`t{3:N0}`t{4:N0}`t{5}`t{6}`t{7}`t{8}`t{9}`t{10}" -f `
        $p.ProcessId, $p.ParentProcessId, $cpuPct, ($p.WorkingSet/1MB), ($p.PeakWorkingSet/1MB), $p.ThreadCount, $p.HandleCount, $start, $ports, $p.ExecutablePath, $cmd)
}

# 2) process tree (parent -> child)
Write-Out ""
Write-Out "--- process tree for drmAIcu ---"
$byPid = @{}
foreach ($p in Get-CimInstance Win32_Process) { $byPid[$p.ProcessId] = $p }
foreach ($p in $procs) {
    $parent = if ($byPid.ContainsKey($p.ParentProcessId)) { $byPid[$p.ParentProcessId] } else { $null }
    $pname = if ($parent) { $parent.Name + " (" + $parent.ProcessId + ")" } else { "-" }
    Write-Out ("{0} {1} <- parent {2}" -f $p.ProcessId, $p.Name, $pname)
}

# 3) port owners for 8080/5173
Write-Out ""
Write-Out "--- port owners 8080/5173 ---"
foreach ($port in 8080, 5173) {
    $owners = Get-NetTCPConnection -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique
    foreach ($pid in $owners) {
        $p = $byPid[$pid]
        if ($p) { Write-Out ("port {0}: PID {1} {2} {3}" -f $port, $pid, $p.Name, $p.CommandLine) }
    }
}

# 4) top 10 system-wide by CPU sample and by memory
Write-Out ""
Write-Out ("--- top 10 by CPU (sample " + $SampleSec + "s) ---")
$all = Get-CimInstance Win32_Process
$c0 = @{}; foreach ($p in $all) { $c0[$p.ProcessId] = [double]$p.ProcessorTime.TotalSeconds }
Start-Sleep -Seconds $SampleSec
$c1 = @{}; foreach ($p in Get-CimInstance Win32_Process) { if ($c0.ContainsKey($p.ProcessId)) { $c1[$p.ProcessId] = [double]$p.ProcessorTime.TotalSeconds } }
$top = $all | ForEach-Object {
    $d = if ($c1.ContainsKey($_.ProcessId)) { $c1[$_.ProcessId] - $c0[$_.ProcessId] } else { 0.0 }
    [PSCustomObject]@{ Pid=$_.ProcessId; Name=$_.Name; Cpu=($d/$SampleSec*100.0); WS=[math]::Round($_.WorkingSet/1MB,0); Cmd=($_.CommandLine -replace "`t",' ') }
} | Sort-Object Cpu -Descending | Select-Object -First 10
foreach ($t in $top) {
    $c = $t.Cmd; if ($c.Length -gt 120) { $c = $c.Substring(0, 117) + '...' }
    Write-Out ("{0,6} {1,-20} CPU {2,5:N1}%  WS {3,6} MB  {4}" -f $t.Pid, $t.Name, $t.Cpu, $t.WS, $c)
}

Write-Out ""
Write-Out "--- top 10 by memory (WS) ---"
Get-CimInstance Win32_Process | Sort-Object WorkingSet -Descending | Select-Object -First 10 | ForEach-Object {
    $c = $_.CommandLine; if ($c -and $c.Length -gt 120) { $c = $c.Substring(0, 117) + '...' }
    Write-Out ("{0,6} {1,-20} WS {2,6} MB  {3}" -f $_.ProcessId, $_.Name, [math]::Round($_.WorkingSet/1MB,0), $c)
}

Write-Out ""
Write-Out ("saved: " + $OutFile)
