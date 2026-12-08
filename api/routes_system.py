# -*- coding: utf-8 -*-
"""api.routes_system — статус, версия, логи, ресурсы, документация, рестарт."""
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import FileResponse, JSONResponse

from patch_engine import safe_path, read_text
from guards import is_doc_rel
from version import VERSION as _VER
from core import obs as _obs
from core import win_elev as _win_elev
from .shared import (
    BASE, RESTART_FLAG, LOG, log, load_cfg,
    audit_mutating_routes, check_local_browser_request, GuardRejected,
)

router = APIRouter()


@router.get('/rollback')
def rollback_page():
    """Аварийная страница отката"""
    rollback_html = os.path.join(BASE, 'rollback.html')
    if os.path.exists(rollback_html):
        return FileResponse(rollback_html)
    return {'error': 'rollback.html not found'}


@router.get('/marketplace')
def marketplace_page():
    """R-181 (c, lane58, issue #232): витрина skill-пакетов — отдельная страница, без правки UI-shell."""
    page = os.path.join(BASE, 'marketplace.html')
    if os.path.exists(page):
        return FileResponse(page)
    return {'error': 'marketplace.html not found'}


@router.get('/api/status')
def s_status():
    cfg = load_cfg()
    ok = False
    try:
        import requests
        r = requests.get(cfg.get('ollama_url', 'http://localhost:11434') + '/api/tags', timeout=2)
        ok = r.status_code == 200
    except Exception:
        pass
    return JSONResponse({'ollama': 'online' if ok else 'offline', 'guardian': 'active',
                         'version': _VER + ' MULTI-ATOMIC HARDENED',
                         'providers': {'groq': bool(cfg.get('groq_api_key')),
                                       'openrouter': bool(cfg.get('openrouter_api_key')),
                                       'gemini': bool(cfg.get('gemini_api_key'))}})


@router.get('/api/system/waves')
def s_waves():
    """5.1 Stage 6: план волн/этапов из единого источника core/waves.py (read-only)."""
    from core.waves import waves_status
    return JSONResponse({'success': True, **waves_status()})


@router.get('/api/version')
def s_version():
    # Оболочка (Header) берёт версию отсюда — единый источник version.py (B68), без хардкода в UI.
    # last_pr — номер последнего PR, влитого в локальный HEAD (merge/squash); None при ручных коммитах (UI покажет #manual).
    from core.updater.manager import last_merged_pr
    return JSONResponse({'success': True, 'version': _VER, 'last_pr': last_merged_pr('HEAD')})


@router.get('/api/logs')
def s_logs(lines: int = 100):
    # Вкладка «Логи»: ядро (LOG) + ошибки/предупреждения плагинов из журналов
    # активности (manager.recent_issues) — раньше ошибки плагинов туда не попадали.
    from core.plugins.routes import get_manager
    try:
        n = max(1, min(int(lines), 2000))
        merged = list(LOG[-n:])
    except (TypeError, ValueError, IndexError):
        merged = list(LOG[-100:])
    try:
        mgr = get_manager()
        if mgr is not None:
            merged.extend(mgr.recent_issues(limit=60))
    except Exception:
        pass  # логи ядра всё равно отдаём
    return JSONResponse({'logs': merged})


@router.delete('/api/logs/issues')
def s_logs_clear_issues():
    """Кнопка «Очистить ошибки» во вкладке «Логи».

    Честное поведение: удаляем из журнала только записи уровня error/warn —
    как из ядра (LOG), так и из журналов активности плагинов
    (manager.clear_issues → data/plugins/activity/*.jsonl). Info/action записи
    остаются. Без этого пользователь не может убрать старые уже исправленные ошибки.
    """
    from core.plugins.routes import get_manager
    before = len(LOG)
    LOG[:] = [e for e in LOG if e.get('level') not in ('error', 'warn')]
    removed = before - len(LOG)
    try:
        mgr = get_manager()
        if mgr is not None:
            removed += mgr.clear_issues()
    except Exception:
        pass  # логи ядра мы уже очистили — не отдаём 500 из-за плагинов
    return JSONResponse({'success': True, 'removed': removed})


@router.post('/api/logs')
async def s_log_add(payload: dict):
    """Принять ошибку/событие от UI и сохранить в общий LOG.

    Нужно, чтобы ошибки, увиденные на фронтенде (плашка «Репозитории/Плагины»),
    остались во вкладке «Логи» даже после перезагрузки страницы.
    Поле time приходит от клиента (dedupe по time+message на фронтенде).
    """
    msg = str(payload.get('message') or '')[:2000]
    lvl = str(payload.get('level') or 'info').lower()
    if lvl not in ('info', 'warn', 'error', 'success'):
        lvl = 'info'
    if not msg:
        return JSONResponse({'success': False, 'error': 'пустое сообщение (message)'})
    src = str(payload.get('source') or 'UI')[:60]
    t = str(payload.get('time') or datetime.now().strftime('%H:%M:%S'))[:12]
    LOG.append({'time': t, 'level': lvl, 'message': msg, 'source': src})
    if len(LOG) > 500:
        LOG.pop(0)
    return JSONResponse({'success': True})


_RES_CACHE = {'ts': 0.0, 'data': None}
_RES_LOCK = threading.Lock()

_UI_BUILD_FILE = os.path.join(BASE, 'data', 'ui_build.json')


def _get_ui_build():
    """Состояние последней пересборки UI (пишет launcher.bat / launcher_supervisor.py / dev-watcher)."""
    try:
        with open(_UI_BUILD_FILE, encoding='utf-8') as fh:
            raw = json.load(fh)
        if isinstance(raw, dict):
            return {
                'state': str(raw.get('state') or 'idle')[:16],
                'started': raw.get('started'),
                'finished': raw.get('finished'),
            }
    except (OSError, ValueError):
        pass
    return {'state': 'idle', 'started': None, 'finished': None}


def _get_drm_processes():
    """Процессы drmAIcu (psutil, lazy import как в core/screen): pid, имя, аптайм, порт, CPU%, RAM МБ."""
    try:
        import psutil
    except ImportError:
        return []
    root = os.path.normcase(os.path.abspath(BASE))
    markers = (
        ('launcher_supervisor.py', None),
        ('main.py', 8080),
        ('frontend_server.py', 5173),
    )
    out = []
    now = time.time()
    try:
        for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'create_time']):
            try:
                cmdline = proc.info.get('cmdline') or []
                joined = ' '.join(str(c) for c in cmdline)
                if not joined:
                    continue
                norm = os.path.normcase(joined)
                if root not in norm:
                    continue
                for marker, port in markers:
                    if marker in norm:
                        cpu = None
                        try:
                            cpu = round(proc.cpu_percent(interval=None), 1)
                        except Exception:
                            pass
                        rss_mb = None
                        try:
                            rss_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
                        except Exception:
                            pass
                        create = proc.info.get('create_time') or now
                        out.append({
                            'pid': proc.info['pid'],
                            'name': marker,
                            'port': port,
                            'uptime_seconds': round(max(0.0, now - create), 1),
                            'cpu_percent': cpu,
                            'ram_mb': rss_mb,
                        })
                        break
            except Exception:
                continue
    except Exception:
        return []
    out.sort(key=lambda p: (p['port'] is None, p['port'] or 0, p['pid']))
    return out

_CPU_PREV = {'ts': 0.0, 'total': 0.0, 'idle': 0.0}


def _decode_console_bytes(raw):
    """Decode console-tool stdout bytes: UTF-16 (wmic), OEM cp866 / ANSI cp1251 (netstat, powershell), UTF-8."""
    if raw is None:
        return ''
    if isinstance(raw, str):
        return raw
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        return raw.decode('utf-16', errors='replace')
    if b'\x00' in raw:
        return raw.decode('utf-16-le', errors='replace')
    for enc in ('utf-8', 'cp866', 'cp1251'):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace')


def _try_psutil():
    """psutil — приоритетный источник фактов (0 subprocess на тик); None -> платформенные fallback."""
    try:
        import psutil
        return psutil
    except ImportError:
        return None


def _get_cpu_percent():
    """CPU load %: psutil delta first (0 subprocess на тик), затем платформенные fallback.
    Первый вызов psutil возвращает 0.0 — прогрев на первом тике, дальше дельта корректна."""
    try:
        psutil = _try_psutil()
        if psutil is not None:
            pct = float(psutil.cpu_percent(interval=None))
            if pct >= 0:
                return round(min(100.0, pct), 1)
    except Exception:
        pass
    try:
        if sys.platform == 'win32':
            r = subprocess.run(['wmic', 'cpu', 'get', 'loadpercentage'], capture_output=True, timeout=4, creationflags=0x08000000)
            vals = [int(x) for x in _decode_console_bytes(r.stdout).split() if x.isdigit()]
            if vals:
                return round(float(vals[-1]), 1)
            cmd = ['powershell', '-NoProfile', '-Command',
                   '(Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average']
            r = subprocess.run(cmd, capture_output=True, timeout=6, creationflags=0x08000000)
            out = _decode_console_bytes(r.stdout).strip().replace(',', '.')
            return round(float(out), 1) if out else None
        with open('/proc/stat', encoding='ascii') as stream:
            parts = stream.readline().split()[1:]
        vals = [float(v) for v in parts]
        total = sum(vals)
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0.0)
        now = time.monotonic()
        prev = _CPU_PREV
        pct = None
        if prev['ts'] and now > prev['ts']:
            dt = total - prev['total']
            di = idle - prev['idle']
            if dt > 0:
                pct = round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)
        prev['ts'], prev['total'], prev['idle'] = now, total, idle
        return pct
    except Exception:
        try:
            if hasattr(os, 'getloadavg'):
                load = os.getloadavg()[0]
                n = os.cpu_count() or 1
                return round(max(0.0, min(100.0, load / n * 100.0)), 1)
        except Exception:
            pass
        return None


def _get_disks():
    """Per-disk usage, stdlib-only: Win32_LogicalDisk on Windows, /proc/mounts + shutil on POSIX."""
    disks = []
    try:
        if sys.platform == 'win32':
            cmd = ['powershell', '-NoProfile', '-Command',
                   "Get-CimInstance Win32_LogicalDisk -Filter \"DriveType=3\" | Select-Object DeviceID,Size,FreeSpace | ConvertTo-Json -Compress"]
            r = subprocess.run(cmd, capture_output=True, timeout=6, creationflags=0x08000000)
            import json as _json
            _out = _decode_console_bytes(r.stdout)
            rows = _json.loads(_out) if _out.strip() else []
            if isinstance(rows, dict):
                rows = [rows]
            for row in rows:
                size = row.get('Size') or 0
                free = row.get('FreeSpace') or 0
                if not size:
                    continue
                used = size - free
                disks.append({
                    'device': (row.get('DeviceID') or '?') + ':',
                    'mountpoint': (row.get('DeviceID') or '?') + ':\\',
                    'total_gb': round(size / (1024 ** 3), 1),
                    'used_gb': round(used / (1024 ** 3), 1),
                    'free_gb': round(free / (1024 ** 3), 1),
                    'percent': round(used * 100.0 / size, 1),
                })
        else:
            import shutil
            seen = set()
            skip = ('proc', 'sysfs', 'devtmpfs', 'devpts', 'tmpfs', 'cgroup', 'overlay', 'squashfs', 'ramfs', 'fusectl', 'mqueue', 'shm', 'nsfs', 'binfmt_misc', 'configfs', 'debugfs', 'tracefs', 'securityfs', 'pstore', 'bpf', 'autofs', 'hugetlbfs', 'efivarfs', 'nsfs')
            with open('/proc/mounts', encoding='utf-8', errors='replace') as stream:
                for line in stream:
                    parts = line.split()
                    if len(parts) < 3 or parts[2] in skip:
                        continue
                    mount = parts[1].replace('\\040', ' ')
                    if mount in seen or not mount.startswith('/'):
                        continue
                    seen.add(mount)
                    try:
                        usage = shutil.disk_usage(mount)
                    except OSError:
                        continue
                    disks.append({
                        'device': parts[0],
                        'mountpoint': mount,
                        'total_gb': round(usage.total / (1024 ** 3), 1),
                        'used_gb': round(usage.used / (1024 ** 3), 1),
                        'free_gb': round(usage.free / (1024 ** 3), 1),
                        'percent': round(usage.used * 100.0 / usage.total, 1) if usage.total else 0.0,
                    })
    except Exception:
        return []
    disks.sort(key=lambda d: d['device'])
    return disks


def _get_net_bytes():
    """Cumulative network bytes {recv, sent}: psutil first (0 subprocess), then platform fallbacks."""
    try:
        psutil = _try_psutil()
        if psutil is not None:
            io = psutil.net_io_counters()
            return {'recv': int(io.bytes_recv), 'sent': int(io.bytes_sent)}
    except Exception:
        pass
    try:
        if sys.platform == 'win32':
            r = subprocess.run(['netstat', '-e'], capture_output=True, timeout=4, creationflags=0x08000000)
            lines = _decode_console_bytes(r.stdout).splitlines()

            def _cols(line):
                return [c.strip() for c in re.split(r'\s{2,}', line.strip()) if c.strip()]

            def _num(token):
                v = token.replace(' ', '').replace(',', '')
                return int(v) if v.isdigit() else None

            def _nums(parts):
                out = []
                for c in parts:
                    n = _num(c)
                    if n is not None:
                        out.append(n)
                return out

            header_idx = None
            for i, line in enumerate(lines):
                low = line.lower()
                if ('received' in low and 'sent' in low) or ('получено' in low and 'отправлено' in low):
                    header_idx = i
                    break
            if header_idx is not None:
                for line in lines[header_idx + 1:]:
                    nums = _nums(_cols(line))
                    if len(nums) >= 2:
                        return {'recv': nums[0], 'sent': nums[1]}
            for line in lines:
                low = line.lower()
                if low.startswith('bytes') or low.startswith('байты'):
                    nums = _nums(_cols(line))
                    if len(nums) >= 2:
                        return {'recv': nums[0], 'sent': nums[1]}
            for line in lines:
                low = line.lower()
                if 'received' in low or 'получено' in low:
                    nums = _nums(_cols(line))
                    if nums:
                        return {'recv': nums[0], 'sent': nums[1] if len(nums) > 1 else 0}
            return None
        recv = sent = 0
        with open('/proc/net/dev', encoding='ascii', errors='replace') as stream:
            for line in stream:
                if ':' not in line:
                    continue
                iface, rest = line.split(':', 1)
                if iface.strip() == 'lo':
                    continue
                fields = rest.split()
                if len(fields) >= 9:
                    recv += int(fields[0])
                    sent += int(fields[8])
        return {'recv': recv, 'sent': sent}
    except Exception:
        return None


def _get_uptime_seconds():
    try:
        psutil = _try_psutil()
        if psutil is not None:
            return int(time.time() - psutil.boot_time())
    except Exception:
        pass
    try:
        if sys.platform == 'win32':
            cmd = ['powershell', '-NoProfile', '-Command',
                   '([datetime]::UtcNow - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime()).TotalSeconds']
            r = subprocess.run(cmd, capture_output=True, timeout=4, creationflags=0x08000000)
            out = _decode_console_bytes(r.stdout).strip().replace(',', '.')
            return int(float(out)) if out else None
        with open('/proc/uptime', encoding='ascii') as stream:
            return int(float(stream.read().split()[0]))
    except Exception:
        return None


def _get_ram_gb():
    try:
        if sys.platform == 'win32':
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ('dwLength', ctypes.c_ulong),
                    ('dwMemoryLoad', ctypes.c_ulong),
                    ('ullTotalPhys', ctypes.c_ulonglong),
                    ('ullAvailPhys', ctypes.c_ulonglong),
                    ('ullTotalPageFile', ctypes.c_ulonglong),
                    ('ullAvailPageFile', ctypes.c_ulonglong),
                    ('ullTotalVirtual', ctypes.c_ulonglong),
                    ('ullAvailVirtual', ctypes.c_ulonglong),
                    ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
                ]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            total = st.ullTotalPhys / (1024 ** 3)
            used = (st.ullTotalPhys - st.ullAvailPhys) / (1024 ** 3)
            return round(used, 1), round(total, 1)
    except Exception:
        pass
    return 0.0, 0.0


def _get_vram_total_gb():
    if sys.platform != 'win32':
        return 0.0
    max_bytes = 0
    try:
        import winreg
        base_key = r'SYSTEM\ControlSet001\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
        for i in range(16):
            sub = rf'{base_key}\{i:04d}'
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, sub) as k:
                    val, _ = winreg.QueryValueEx(k, 'HardwareInformation.qwMemorySize')
                    if isinstance(val, bytes):
                        val = int.from_bytes(val, 'little')
                    if isinstance(val, int) and val > max_bytes:
                        max_bytes = val
            except OSError:
                continue
    except Exception:
        pass
    return round(max_bytes / (1024 ** 3), 1) if max_bytes > 0 else 0.0


_VRAM_USED_CACHE = {'value': 0.0, 'ts': 0.0}
_VRAM_USED_TTL = 10.0


def _get_vram_used_gb():
    if sys.platform != 'win32':
        return 0.0
    # powershell cold-start 300-800 мс: сэмплируем не чаще TTL, между ними — кэш
    now = time.time()
    if now - _VRAM_USED_CACHE['ts'] < _VRAM_USED_TTL:
        return _VRAM_USED_CACHE['value']
    try:
        cmd = [
            'powershell', '-NoProfile', '-Command',
            '(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory | Measure-Object -Property DedicatedUsage -Sum).Sum'
        ]
        r = subprocess.run(cmd, capture_output=True, timeout=4, creationflags=0x08000000)
        out = _decode_console_bytes(r.stdout).strip().replace(',', '.')
        if out:
            val = round(float(out) / (1024 ** 3), 1)
            _VRAM_USED_CACHE.update({'value': val, 'ts': now})
            return val
    except Exception:
        pass
    _VRAM_USED_CACHE['ts'] = now
    return 0.0


_MIC_POWER_ACTIONS = ('query', 'mute', 'unmute')
_MIC_PNP_FILTER = ("$play = '(?i)speaker|динамик|наушник|headphone|output|выход|playback|hdmi|display audio'; "
                   "$ds = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue | Where-Object { $_.Present -and (($_.FriendlyName -match '(?i)микрофон|microphone|гарнитура|headset|массив|\\barray\\b|\\bmic\\b') -or (($_.Class -eq 'AudioEndpoint') -and ($_.FriendlyName -notmatch $play))) }); ")

_MIC_PRIVACY_PATH = "HKLM:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone"
_MIC_PRIVACY_HKCU_PATH = "HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\CapabilityAccessManager\\ConsentStore\\microphone"
_MIC_PRIVACY_DENY_HKLM = ("try { $p='%s'; if (-not (Test-Path $p)) { New-Item -Path $p -Force -ErrorAction Stop | Out-Null }; "
                      "Set-ItemProperty -Path $p -Name 'Value' -Value 'Deny' -ErrorAction Stop } catch {}" % _MIC_PRIVACY_PATH)
_MIC_PRIVACY_DENY_HKCU = ("try { $p='%s'; if (-not (Test-Path $p)) { New-Item -Path $p -Force -ErrorAction Stop | Out-Null }; "
                      "Set-ItemProperty -Path $p -Name 'Value' -Value 'Deny' -ErrorAction Stop } catch {}" % _MIC_PRIVACY_HKCU_PATH)
_MIC_PRIVACY_RESTORE_HKCU = ("try { Remove-ItemProperty -Path '%s' -Name 'Value' -ErrorAction SilentlyContinue } catch {}" % _MIC_PRIVACY_HKCU_PATH)
_MIC_PRIVACY_RESTORE_HKLM = ("try { Remove-ItemProperty -Path '%s' -Name 'Value' -ErrorAction SilentlyContinue } catch {}" % _MIC_PRIVACY_PATH)
_MIC_DA_PATH = "HKCU:\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\DeviceAccess\\Global\\{E5323777-F976-4f5b-9B55-B94699C46E44}"
_MIC_DA_DENY = ("try { $p='%s'; if (-not (Test-Path $p)) { New-Item -Path $p -Force -ErrorAction Stop | Out-Null }; "
                "Set-ItemProperty -Path $p -Name 'Value' -Value 'Deny' -ErrorAction Stop } catch {}" % _MIC_DA_PATH)
_MIC_DA_RESTORE = ("try { Remove-ItemProperty -Path '%s' -Name 'Value' -ErrorAction SilentlyContinue } catch {}" % _MIC_DA_PATH)



def _mic_power_script(action):
    """PowerShell-скрипт для ВСЕХ PnP-устройств записи (любые классы, имя содержит микрофон/microphone).
    action — внутренняя константа из _MIC_POWER_ACTIONS, не пользовательский ввод."""
    if action not in _MIC_POWER_ACTIONS:
        raise ValueError('bad mic-power action')
    if action == 'query':
        body = ("if ($ds.Count -eq 0) { Write-Output '{\"supported\":false,\"muted\":null,\"device\":null,\"devices\":[],\"privacy\":null,\"privacy_hkcu\":null}'; exit 0 }; "
                "$devices = @($ds | ForEach-Object { [pscustomobject]@{ name = ($_.FriendlyName -replace '[^\x20-\x7E]', '?'); ok = ($_.ConfigManagerErrorCode -eq 0) } }); "
                "$active = @($devices | Where-Object { $_.ok }).Count; "
                "$privacy = (Get-ItemProperty -Path '%s' -Name 'Value' -ErrorAction SilentlyContinue).Value; " % _MIC_PRIVACY_PATH +
                "$privacy_hkcu = (Get-ItemProperty -Path '%s' -Name 'Value' -ErrorAction SilentlyContinue).Value; " % _MIC_PRIVACY_HKCU_PATH +
                "[pscustomobject]@{ supported = $true; muted = ($active -eq 0); device = $devices[0].name; devices = $devices; privacy = $privacy; privacy_hkcu = $privacy_hkcu } | ConvertTo-Json -Compress")
    else:
        verb = 'Disable-PnpDevice' if action == 'mute' else 'Enable-PnpDevice'
        op = 'eq' if action == 'mute' else 'ne'
        body = ("$pnp_result = 'OK'; "
                "if ($ds.Count -eq 0) { $pnp_result = 'NO_DEVICE' } else { "
                "$ids = @($ds.InstanceId); "
                "$targets = @($ds | Where-Object { $_.ConfigManagerErrorCode -%s 0 }); " % op +
                "try { "
                "foreach ($d in $targets) { %s -InstanceId $d.InstanceId -Confirm:$false -ErrorAction Stop }; "
                "Start-Sleep -Milliseconds 300; "
                "foreach ($d in $targets) { try { %s -InstanceId $d.InstanceId -Confirm:$false -ErrorAction SilentlyContinue } catch {} }; "
                "$still = @(Get-PnpDevice -ErrorAction SilentlyContinue | Where-Object { $_.Present -and ($ids -contains $_.InstanceId) -and $_.ConfigManagerErrorCode -%s 0 }).Count; " % (verb, verb, op) +
                "if ($still -gt 0) { $pnp_result = 'PARTIAL' } "
                "} catch { $pnp_result = 'ERR:' + $_.Exception.Message } }; "
                "Write-Output $pnp_result")
    return "$ErrorActionPreference='Stop'; " + _MIC_PNP_FILTER + body


def _run_powershell(script, timeout=20):
    """win32 only; None когда недоступно. Возвращает (stdout_text, returncode)."""
    if sys.platform != 'win32':
        return None
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                           capture_output=True, timeout=timeout, creationflags=0x08000000)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _decode_console_bytes(r.stdout).strip(), r.returncode


def mic_power_state():
    """win32: статусы ВСЕХ PnP-устройств записи (микрофоны). Не win32 — supported=False."""
    if sys.platform != 'win32':
        return {'supported': False, 'muted': None, 'device': None, 'devices': [], 'admin': False, 'privacy': None}
    out = _run_powershell(_mic_power_script('query'), timeout=20)
    if not out:
        return {'supported': True, 'muted': None, 'device': None, 'devices': [], 'admin': _is_admin(), 'privacy': None, 'error': 'powershell_unavailable'}
    text = out[0]
    try:
        data = json.loads(text.splitlines()[-1])
        devices = data.get('devices') if isinstance(data.get('devices'), list) else []
        return {
            'supported': bool(data.get('supported')),
            'muted': data.get('muted'),
            'device': data.get('device'),
            'devices': [{'name': str(d.get('name')), 'ok': bool(d.get('ok'))} for d in devices if isinstance(d, dict)][:20],
            'admin': _is_admin(),
            'privacy': data.get('privacy'),
        }
    except (ValueError, IndexError, AttributeError):
        return {'supported': True, 'muted': None, 'device': None, 'devices': [], 'admin': _is_admin(), 'privacy': None, 'error': text[-200:]}


def mic_power_set(muted):
    """win32: системно выключить/включить ВСЕ устройства записи (как «Выключить» в настройках звука).
    Требует прав администратора; ошибки PowerShell возвращаются наружу кодом."""
    if sys.platform != 'win32':
        return {'success': False, 'code': 'not_windows', 'error': 'Системное отключение микрофона доступно только на Windows.', 'supported': False, 'admin': False}
    admin = _is_admin()
    action = 'mute' if muted else 'unmute'
    if action == 'mute':
        script = _MIC_PRIVACY_DENY_HKCU + ' ' + _MIC_DA_DENY + (' ' + _MIC_PRIVACY_DENY_HKLM if admin else '') + ' ' + _mic_power_script(action) + ' ' + _mic_power_script('query')
    else:
        script = _MIC_PRIVACY_RESTORE_HKCU + ' ' + _MIC_DA_RESTORE + (' ' + _MIC_PRIVACY_RESTORE_HKLM if admin else '') + ' ' + _mic_power_script(action) + ' ' + _mic_power_script('query')
    out = _run_powershell(script, timeout=15)
    if not out:
        return {'success': False, 'code': 'powershell_unavailable', 'error': 'PowerShell недоступен.', 'supported': True, 'admin': admin}
    text, _code = out
    lines_out = [ln for ln in text.splitlines() if ln.strip()]
    state = {}
    if lines_out:
        try:
            state = json.loads(lines_out[-1])
            last = lines_out[-2].strip() if len(lines_out) > 1 else 'OK'
        except (ValueError, IndexError):
            last = lines_out[-1].strip()
    else:
        last = ''
    def _state():
        devices = state.get('devices') if isinstance(state.get('devices'), list) else []
        devs = [{'name': str(d.get('name')), 'ok': bool(d.get('ok'))} for d in devices if isinstance(d, dict)][:20]
        return {'supported': bool(state.get('supported', True)), 'muted': state.get('muted'), 'device': state.get('device'),
                'devices': devs, 'device_disabled': bool(devs) and all(not d['ok'] for d in devs),
                'admin': admin, 'privacy': state.get('privacy'), 'privacy_hkcu': state.get('privacy_hkcu')}
    if last == 'OK':
        return {'success': True, 'muted': bool(muted), 'supported': True, 'admin': admin, **_state()}
    if last == 'PARTIAL':
        return {'success': True, 'partial': True, 'reboot_required': action == 'unmute', 'muted': bool(muted), 'supported': True, 'admin': admin, **_state()}
    if last == 'NO_DEVICE':
        return {'success': True, 'code': 'privacy_only', 'muted': bool(muted), 'supported': True, 'admin': admin, 'note': 'PnP-device not found; ConsentStore privacy applied.', **_state()}
    err = last[:300] or text[-300:]
    if not admin:
        err = (err + ' | PnP требует прав администратора (кнопка «Рестарт»/UAC); ConsentStore privacy при этом применён.')[:400]
    return {'success': True, 'code': 'privacy_only', 'pnp_error': err, 'muted': bool(muted), 'supported': True, 'admin': admin, **_state()}


def _is_admin():
    return _win_elev.is_admin()


def _ps_quote(value):
    return _win_elev.ps_quote(value)


def _elevated_relaunch():
    """win32: перезапуск всего лончера (launcher.bat --takeover) через UAC. (ok, code, error)."""
    return _win_elev.elevated_relaunch(BASE)


@router.get('/api/system/elevation')
def s_elevation(request: Request = None):
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=False)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return JSONResponse({'success': True, 'supported': sys.platform == 'win32', 'admin': _is_admin()})


@router.get('/api/system/mic-power')
def s_mic_power(request: Request):
    try:
        check_local_browser_request(request, require_origin=False)
    except GuardRejected as e:
        return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return JSONResponse({'success': True, **mic_power_state()})


@router.post('/api/system/mic-mute')
async def s_mic_mute(request: Request):
    try:
        check_local_browser_request(request, require_origin=True)
        payload = await request.json()
        muted = payload.get('muted') if isinstance(payload, dict) else None
        if not isinstance(muted, bool):
            return JSONResponse({'success': False, 'code': 'invalid_muted', 'error': 'Некорректный параметр muted (нужен boolean).'}, status_code=422)
        cid = _obs.correlation_from_request(request)
        _obs.bind_correlation_id(cid)
        result = mic_power_set(muted)
        _obs.emit('api.system.mic_mute', 'system mic power -> %s' % ('MUTED' if muted else 'UNMUTED'),
                  level='warning' if muted else 'info', correlation_id=cid,
                  path='/api/system/mic-mute', success=result.get('success'), code=result.get('code'),
                  admin=result.get('admin'), partial=result.get('partial'), reboot_required=result.get('reboot_required'))
        return JSONResponse(result)
    except GuardRejected as e:
        return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    except Exception as e:
        return JSONResponse({'success': False, 'code': 'internal_error', 'error': str(e)}, status_code=500)


_MIC_LEVEL_PATH = os.path.join(BASE, 'data', 'mic_level.json')


def _mic_level_load():
    """Сохранённый уровень микрофона 0..100 (data/mic_level.json); по умолчанию 100."""
    try:
        with open(_MIC_LEVEL_PATH, encoding='utf-8') as fh:
            raw = json.load(fh)
        if isinstance(raw, dict) and isinstance(raw.get('level'), (int, float)) and not isinstance(raw.get('level'), bool):
            return max(0, min(100, int(raw['level'])))
    except (OSError, ValueError):
        pass
    return 100


def _mic_level_save(level):
    try:
        os.makedirs(os.path.dirname(_MIC_LEVEL_PATH), exist_ok=True)
        tmp = _MIC_LEVEL_PATH + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump({'level': level}, fh)
        os.replace(tmp, _MIC_LEVEL_PATH)
    except OSError:
        pass


_MIC_VOLUME_CS = r'''
using System;
using System.Runtime.InteropServices;
public class MicVol {
  [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator {}
  static readonly Guid IID_MMDeviceEnumerator = new Guid("A95664D2-9614-4F35-A746-DE8DB63617E6");
  static readonly Guid IID_IAudioEndpointVolume = new Guid("5CDF2C82-841E-4546-9722-0CF74078229A");
  [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IAudioEndpointVolume { int RegisterControlChangeNotify(IntPtr p); int UnregisterControlChangeNotify(IntPtr p); int GetChannelCount(out uint c); int SetMasterVolumeLevelScalar(float f, Guid g); int GetMasterVolumeLevelScalar(out float f); }
  [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceEnumerator { int EnumAudioEndpoints(int t, int m, out IMMDeviceCollection c); }
  [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDeviceCollection { int GetCount(out int c); int Item(int i, out IMMDevice d); }
  [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  interface IMMDevice { int Activate(ref Guid id, int clsCtx, IntPtr act, out IntPtr ep); }
  public static float Get() {
    var en = (IMMDeviceEnumerator)new MMDeviceEnumerator();
    en.EnumAudioEndpoints(1, 1, out IMMDeviceCollection col);
    col.GetCount(out int n);
    for (int i = 0; i < n; i++) {
      col.Item(i, out IMMDevice dev);
      Guid g = IID_IAudioEndpointVolume;
      dev.Activate(ref g, 23, IntPtr.Zero, out IntPtr p);
      var vol = (IAudioEndpointVolume)Marshal.GetObjectForIUnknown(p);
      vol.GetMasterVolumeLevelScalar(out float f);
      return f;
    }
    return -1f;
  }
  public static void Set(float v) {
    var en = (IMMDeviceEnumerator)new MMDeviceEnumerator();
    en.EnumAudioEndpoints(1, 1, out IMMDeviceCollection col);
    col.GetCount(out int n);
    for (int i = 0; i < n; i++) {
      col.Item(i, out IMMDevice dev);
      Guid g = IID_IAudioEndpointVolume;
      dev.Activate(ref g, 23, IntPtr.Zero, out IntPtr p);
      var vol = (IAudioEndpointVolume)Marshal.GetObjectForIUnknown(p);
      vol.SetMasterVolumeLevelScalar(Math.Max(0f, Math.Min(1f, v)), Guid.Empty);
    }
  }
}
'''


def _mic_level_apply(level):
    """Best-effort: применить уровень к capture- endpoint (Windows CoreAudio COM через PowerShell Add-Type).

    Не критично: при любой ошибке возвращаем applied=False, уровень всё равно сохранён.
    """
    if sys.platform != 'win32':
        return False
    script = (
        "try { Add-Type -TypeDefinition @'\n" + _MIC_VOLUME_CS + "\n'@ -ErrorAction Stop; "
        "[MicVol]::Set([float](%d/100.0)) | Out-Null; 'OK' } catch { 'ERR: ' + $_.Exception.Message }"
        % max(0, min(100, int(level)))
    )
    try:
        out = _run_powershell(script, timeout=20)
        if not out:
            return False
        text, _code = out
        return 'OK' in (text or '')
    except Exception:
        return False


@router.get('/api/system/mic-level')
def s_mic_level(request: Request):
    try:
        check_local_browser_request(request, require_origin=False)
    except GuardRejected as e:
        return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    return JSONResponse({'success': True, 'level': _mic_level_load()})


@router.post('/api/system/mic-level')
async def s_mic_level_set(request: Request):
    """Уровень микрофона 0..100 (сохраняется + best-effort применяется к capture endpoint).

    Это НЕ системный mute: устройство не отключается, меняется только громкость записи.
    """
    try:
        check_local_browser_request(request, require_origin=True)
        payload = await request.json()
        level = payload.get('level') if isinstance(payload, dict) else None
        if not isinstance(level, (int, float)) or isinstance(level, bool):
            return JSONResponse({'success': False, 'code': 'invalid_level', 'error': 'level должен быть числом 0..100.'}, status_code=422)
        level = max(0, min(100, int(level)))
        _mic_level_save(level)
        applied = _mic_level_apply(level)
        cid = _obs.correlation_from_request(request)
        _obs.bind_correlation_id(cid)
        _obs.emit('api.system.mic_level', 'mic level -> %d%%' % level, level='info', correlation_id=cid,
                  path='/api/system/mic-level', success=True, applied=applied)
        return JSONResponse({'success': True, 'level': level, 'applied': applied})
    except GuardRejected as e:
        return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    except Exception as e:
        return JSONResponse({'success': False, 'code': 'internal_error', 'error': str(e)}, status_code=500)


@router.get('/api/system/diagnose')
def s_diagnose(request: Request):
    """One-shot диагностика процессов/портов (scripts/diagnose-processes.ps1, #353); read-only, без lock."""
    try:
        check_local_browser_request(request, require_origin=False)
    except GuardRejected as e:
        return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    script = os.path.join(BASE, 'scripts', 'diagnose-processes.ps1')
    if sys.platform != 'win32' or not os.path.isfile(script):
        return JSONResponse({'success': False, 'code': 'not_windows', 'error': 'diagnose-processes.ps1 доступен только на Windows.'}, status_code=409)
    try:
        r = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', script],
                           capture_output=True, timeout=60, creationflags=0x08000000 if sys.platform == 'win32' else 0)
        text = _decode_console_bytes(r.stdout) + _decode_console_bytes(r.stderr)
        code = r.returncode
    except Exception as e:
        return JSONResponse({'success': False, 'code': 'run_failed', 'error': str(e)}, status_code=500)
    tail = '\n'.join((text or '').splitlines()[-120:])
    return JSONResponse({'success': code == 0, 'code': 'ok' if code == 0 else 'exit_%s' % code, 'output': tail})


@router.get('/api/system/resources')
def s_sys_resources():
    now = time.time()
    with _RES_LOCK:
        if _RES_CACHE['data'] is not None and (now - _RES_CACHE['ts']) < 2.5:
            return JSONResponse(_RES_CACHE['data'])
        ram_used, ram_total = _get_ram_gb()
        vram_total = _get_vram_total_gb()
        vram_used = _get_vram_used_gb()
        data = {
            'ram_used_gb': ram_used,
            'ram_total_gb': ram_total,
            'vram_used_gb': vram_used,
            'vram_total_gb': vram_total,
            'cpu_percent': _get_cpu_percent(),
            'disks': _get_disks(),
            'net': _get_net_bytes(),
            'uptime_seconds': _get_uptime_seconds(),
            'processes': _get_drm_processes(),
            'ui_build': _get_ui_build(),
        }
        _RES_CACHE['data'] = data
        _RES_CACHE['ts'] = now
        return JSONResponse(data)


# --- R-168 (v3.19.23): динамический список MD-документов для вкладки MD ---
# docs/ROADMAP.md остаётся в репо (нужен bootstrap/тестам), но в UI помечен deprecated:
# актуальный план — docs/ROADMAP_CONSOLIDATED.md, выполненное — docs/ROADMAP_ARCHIVE.md.
_MD_LIST_DEPRECATED = {'docs/ROADMAP.md'}

# R-169 (v3.19.24): кураторский порядок и описания списка MD.
# Важные документы — первыми (в этом порядке), файлы аудита (docs/AUDIT_*) — в конец списка.
_MD_LIST_FEATURED = [
    'README.md',
    'docs/ROADMAP_CONSOLIDATED.md',
    'docs/ROADMAP_ARCHIVE.md',
    'docs/HANDOFF.md',
    'docs/ARCHITECTURE.md',
    'docs/USER_GUIDE.md',
    'docs/CHANGELOG.md',
    'docs/NEW_FEATURES.md',
]
# Короткие описания для кнопок MD-таба; если файла нет в карте — description из первой строки файла.
_MD_LIST_DESC = {
    'README.md': 'Обзор проекта',
    'docs/ROADMAP_CONSOLIDATED.md': 'Актуальный план развития — начать здесь',
    'docs/ROADMAP_ARCHIVE.md': 'Выполненные фазы roadmap (архив)',
    'docs/ROADMAP_JOURNAL.md': 'Журнал релизов и волн (сгенерировано из data/roadmap/journal.jsonl)',
    'docs/HANDOFF.md': 'Правила передачи работы между агентами',
    'docs/ARCHITECTURE.md': 'Архитектура системы, эндпоинты, безопасность',
    'docs/USER_GUIDE.md': 'Руководство пользователя и форматы патчей',
    'docs/CHANGELOG.md': 'Полная история изменений по версиям',
    'docs/NEW_FEATURES.md': 'Описание новых функций по версиям',
    'docs/UPDATE_MANAGER.md': 'Мастер обновлений (git-based self-update)',
    'docs/OPERATIONS.md': 'Эксплуатация на реальной Windows-машине',
    'docs/STORAGE_CONTRACT.md': 'Контракт надёжности и миграций данных',
    'docs/PLUGIN_SYSTEM.md': 'Система плагинов v1.0',
    'docs/PLUGIN_API_CONTRACT.md': 'Контракт Plugin API для разработчиков',
    'docs/MCP_INTEGRATION.md': 'MCP-интеграция (управление ПК/файлами)',
    'docs/AGENTS_COUNCIL.md': 'Мульти-агентность и council',
    'docs/SANDBOX.md': 'Песочница выполнения кода',
    'docs/SKILLS.md': 'Модульная система скиллов',
    'docs/MARKETPLACE.md': 'Маркетплейс подписанных скиллов',
    'docs/VOICE.md': 'Голосовой интерфейс (STT/TTS)',
    'docs/SCREEN.md': 'Захват экрана (mss/PIL/pyautogui)',
    'docs/SCREEN_AUTOMATION.md': 'Автоматизация экрана (UIA/vision)',
    'docs/ROUTER.md': 'Умный роутинг запросов по провайдерам',
    'docs/FAILOVER.md': 'Failover между локальными и облачными API',
    'docs/OBSERVABILITY.md': 'Наблюдаемость (события, метрики, корреляция)',
    'docs/VIBE.md': 'Vibe-loop (чекпоинты, recovery)',
    'docs/UI_PROPOSALS.md': 'Варианты редизайна интерфейса (SVG)',
    'docs/AUDIT_GATEWAY.md': 'Аудит Capability Gateway (R-066)',
    'docs/AUDIT_MCP.md': 'Аудит MCP (R-067)',
    'docs/AUDIT_PROVIDERS.md': 'Аудит провайдеров (R-068)',
}


def _md_list_sort_key(name):
    """(0, idx) — важные первыми в заданном порядке; (2, ...) — аудиты в конец; остальные между."""
    if name in _MD_LIST_FEATURED:
        return (0, _MD_LIST_FEATURED.index(name), name.lower())
    if name.startswith('docs/AUDIT_'):
        return (2, 0, name.lower())
    return (1, 0 if not name.startswith('docs/') else 1, name.lower())



def _md_meta(path):
    """(title, description) из файла: title — первый '# ', description — первая непустая строка."""
    title = ''
    description = ''
    try:
        with open(path, 'r', encoding='utf-8', errors='replace') as f:
            lines = f.read(8192).splitlines()
    except Exception:
        lines = []
    seen_h1 = False
    for ln in lines:
        s = ln.strip()
        if not seen_h1:
            if s.startswith('# '):
                title = s[2:].strip()
                seen_h1 = True
            elif s and not description:
                description = s
            continue
        if s and not s.startswith('#'):
            description = s
            break
    return title, description[:160]


@router.get('/api/docs/list')
def s_docs_list():
    """R-168: список всех MD-документов (корень *.md + docs/*.md) для вкладки MD.

    Read-only. Сортировка (R-169): важные первыми (_MD_LIST_FEATURED), затем остальные (корень, docs/), аудиты docs/AUDIT_* — в конце.
    Каждый элемент: {name, title, description, deprecated}."""
    names = []
    try:
        names.extend(f for f in os.listdir(BASE)
                     if f.lower().endswith('.md') and os.path.isfile(os.path.join(BASE, f)))
    except Exception:
        pass
    docs_dir = os.path.join(BASE, 'docs')
    try:
        names.extend('docs/' + f for f in os.listdir(docs_dir)
                     if f.lower().endswith('.md') and os.path.isfile(os.path.join(docs_dir, f)))
    except Exception:
        pass
    names.sort(key=_md_list_sort_key)
    # 5.2: кэшируем метаданные по (mtime,size) каждого файла — список не перечитывает диск каждый раз
    out = []
    for name in names:
        fp = os.path.join(BASE, name)
        title, auto_descr = _cached_md(fp, lambda: _md_meta(fp), kind='meta')
        descr = _MD_LIST_DESC.get(name) or auto_descr
        out.append({'name': name, 'title': title, 'description': descr,
                    'deprecated': name in _MD_LIST_DEPRECATED})
    return JSONResponse({'success': True, 'docs': out, 'count': len(out)})


# 5.2: mtime-кэш ответов MD-эндпоинтов (ускорение повторного чтения документации)
_MD_CACHE = {}
_MD_CACHE_LOCK = threading.Lock()


def _cached_md(path, builder, kind='content'):
    try:
        st = os.stat(path)
        key = (kind, path, st.st_mtime_ns, st.st_size)
    except OSError:
        return builder()
    with _MD_CACHE_LOCK:
        hit = _MD_CACHE.get((kind, path))
        if hit and hit[0] == key:
            return hit[1]
    value = builder()
    with _MD_CACHE_LOCK:
        _MD_CACHE[(kind, path)] = (key, value)
        if len(_MD_CACHE) > 512:  # простой лимит памяти
            _MD_CACHE.clear()
            _MD_CACHE[(kind, path)] = (key, value)
    return value


@router.get('/api/md/{name:path}')
def s_md_get(name):
    if not is_doc_rel(name):
        return JSONResponse({'content': '', 'name': name, 'error': 'Разрешены только Markdown-файлы документации (*.md)'})
    p = safe_path(name)
    if p is None:
        return JSONResponse({'content': '', 'name': name, 'error': 'forbidden'})
    if os.path.exists(p):
        content = _cached_md(p, lambda: read_text(p))
        return JSONResponse({'content': content, 'name': name})
    return JSONResponse({'content': '', 'name': name, 'error': 'not found'})


def _is_link_or_reparse(path):
    """True — сам path является symlink/reparse point (lstat, без следования)."""
    import stat
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    return bool(getattr(info, 'st_file_attributes', 0) & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400))


def _atomic_write_text(path, text):
    """SEC-01/FILE-01: атомарная запись текста (tmp -> flush -> fsync -> os.replace), symlink/reparse target отклоняется."""
    if _is_link_or_reparse(path):
        raise ValueError('symlink/reparse point — запись запрещена: %s' % path)
    tmp = path + '.tmp'
    if _is_link_or_reparse(tmp):
        raise ValueError('symlink/reparse point — запись запрещена: %s' % tmp)
    with open(tmp, 'w', encoding='utf-8', newline='') as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


@router.post('/api/md/{name:path}')
def s_md_post(name, payload: dict, request: Request = None):
    # SEC-01/R-014: MD-write — mutating endpoint, защита тем же loopback+Origin guard (require_origin=True).
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    if not is_doc_rel(name):
        return JSONResponse({'success': False, 'error': 'Разрешены только Markdown-файлы документации (*.md)'})
    p = safe_path(name)
    if p is None:
        return JSONResponse({'success': False, 'error': 'forbidden'})
    try:
        _atomic_write_text(p, payload.get('content', ''))
        return JSONResponse({'success': True})
    except Exception as e:
        return JSONResponse({'success': False, 'error': str(e)})


@router.get('/api/security/audit')
def s_security_audit(request: Request):
    """SEC-01 карта доверия: аудит всех mutating API (/api/*) и их guard."""
    return JSONResponse(audit_mutating_routes(request.app))


@router.get('/api/security/permissions')
def s_security_permissions(request: Request):
    """lane46 R-147 (issue #194): read-only политика permissions — уровни READ/WRITE/CRITICAL, deny-by-default для unknown (CRITICAL), список CRITICAL-permissions, pending confirmations (только метаданные, redaction SEC-02)."""
    from core import audit as audit_mod
    report = audit_mod.permission_policy_report()
    pending = []
    try:
        from core.plugins.routes import get_manager
        m = get_manager()
        if m is not None:
            for it in m.pending_confirmations() or []:
                pending.append({k: it.get(k) for k in ('id', 'plugin', 'capability', 'permission', 'policy', 'created', 'expires_in')})
    except Exception:
        pending = []
    return JSONResponse({'success': True, **report, 'pending_confirmations': pending})


# --- lane38 R-123 (OBS): алерты по метрикам ---

@router.get('/api/obs/alerts')
def s_obs_alerts(request: Request):
    """R-123 read-only: активные алерты (правила data/obs/alerts.json против snapshot_metrics)."""
    from core.alerts import check_alerts, load_rules
    return JSONResponse({'success': True, 'rules': load_rules().get('rules') or [], **check_alerts()})


@router.post('/api/obs/alerts')
async def s_obs_alerts_set(request: Request):
    """R-123 mutating: заменить правила алертов {rules: [...]}."""
    from core.alerts import save_rules
    body = await request.json()
    r = save_rules(body.get('rules') if isinstance(body, dict) else None)
    return JSONResponse({'success': bool(r.get('success')), 'rules': r.get('rules'), 'error': r.get('error')},
                        status_code=200 if r.get('success') else 400)


# --- OBS-01 (R-024): read-only эндпоинты наблюдаемости (core/obs.py) ---


@router.get('/api/obs/events')
def s_obs_events(request: Request, limit: int = 200, kind: str = '', correlation_id: str = '',
                 level: str = '', search: str = ''):
    """OBS-01: структурированные события (ring buffer, retention, redaction, correlation IDs).

    Read-only. correlation_id берётся из X-Correlation-ID (или генерируется) и возвращается в ответе;
    фильтры: kind / correlation_id / level / search."""
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    _obs.emit('api.obs.events', 'read obs events', level='info', correlation_id=cid,
              path='/api/obs/events', limit=limit)
    return JSONResponse({'success': True, 'correlation_id': cid,
                         'events': _obs.query(limit=limit, kind=kind or None,
                                              correlation_id=correlation_id or None,
                                              level=level or None, search=search or None)})


@router.get('/api/obs/metrics')
def s_obs_metrics(request: Request):
    """OBS-01: метрики — counters/gauges, история запусков LLM (TTFT/provenance), ресурсы RAM/VRAM.

    R-094 (lane21): в metrics.vibe — метрики vibe-циклов (1st-iteration success, задержки, tokens/cost).

    Read-only. «unsupported ≠ 0»: на неподдерживаемой платформе ресурсы отдаются как
    {'supported': false, ...: null}, а не 0."""
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    _obs.emit('api.obs.metrics', 'read obs metrics', level='info', correlation_id=cid, path='/api/obs/metrics')
    return JSONResponse({'success': True, 'correlation_id': cid, 'metrics': _obs.snapshot_metrics()})


@router.get('/api/obs/summary')
def s_obs_summary(request: Request):
    """R-179 (lane51, issue #200, §9.4): единая read-only сводка «этап/срок/результат» — core/obs_summary.summary():
    домены mcp/voice/screen/autonomy (R-121..R-126) + vibe-метрики (R-094) + алерты (R-123) + quotas (если R-171).

    Read-only, без side-effects; статус OK/DEGRADED/UNAVAILABLE; redaction SEC-02 внутри summary();
    fail-closed: нет данных obs → секции UNAVAILABLE, HTTP 200. Метрика `obs.summary.rendered`."""
    cid = _obs.correlation_from_request(request)
    _obs.bind_correlation_id(cid)
    from core.obs_summary import summary
    data = summary()
    _obs.inc('obs.summary.rendered')
    _obs.emit('api.obs.summary', 'read obs summary', level='info', correlation_id=cid,
              path='/api/obs/summary', status=data.get('status'))
    return JSONResponse({'success': True, 'correlation_id': cid, **data})


ELEVATED_RESTART_FLAG = os.path.join(BASE, 'restart-elevated.flag')


_SYS_CM = None


def _sys_cm():
    """Wave 17 (R-196): single-use confirmation tokens для /api/system/restart (TTL 15 мин)."""
    global _SYS_CM
    if _SYS_CM is None:
        from core.plugins.confirmations import ConfirmationManager
        _SYS_CM = ConfirmationManager(path=os.path.join(BASE, 'data', 'system', 'confirmations.json'))
    return _SYS_CM


@router.post('/api/system/restart')
def s_restart(payload: dict = {}, request: Request = None):
    if request is not None:
        try:
            check_local_browser_request(request, require_origin=True)
        except GuardRejected as e:
            return JSONResponse({'success': False, 'error': str(e), 'code': e.code}, status_code=e.status)
    # Wave 17 (R-196): restart — деструктивно, single-use confirmation token
    from core.plugins.confirmations import ConfirmationError
    body = payload if isinstance(payload, dict) else {}
    token = body.get('confirmation_token')
    cm = _sys_cm()
    if not token:
        item = cm.create('api', 'system.restart', {}, 'WRITE', 'default')
        return JSONResponse({'success': False, 'code': 'confirmation_required', 'operation': 'system.restart',
                             'confirmation_id': item.get('id'), 'ttl_sec': item.get('expires_in')}, status_code=409)
    try:
        cm.consume(token, 'api', 'system.restart', 'WRITE', 'default', {})
    except ConfirmationError as e:
        return JSONResponse({'success': False, 'code': 'confirmation_invalid', 'error': str(e)}, status_code=403)
    log('RESTART via panel', 'WARNING')
    elevated = False
    if sys.platform == 'win32' and not _is_admin():
        if not os.path.exists(ELEVATED_RESTART_FLAG):
            ok, code, err = _elevated_relaunch()
            if not ok:
                return JSONResponse({'success': False, 'code': code, 'error': err}, status_code=409)
            with open(ELEVATED_RESTART_FLAG, 'w') as f:
                f.write('elevated')
        elevated = True
    else:
        with open(RESTART_FLAG, 'w') as f:
            f.write('restart')
    # The launcher owns its children and handles the flags; never kill by title.
    def bye():
        time.sleep(1.5)
        os._exit(0)
    threading.Thread(target=bye, daemon=True).start()
    return JSONResponse({'success': True, 'elevated': elevated, 'message': 'Перезапуск инициирован' + (' с правами администратора' if elevated else '')})


def _resp_json(resp):
    try:
        body = getattr(resp, "body", b"")
        return json.loads(body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else body)
    except Exception:
        return {"success": False}


@router.get('/api/panels-snapshot')
def s_panels_snapshot():
    """One batched read for the disk-scanning panels (plugins + patches + skills),
    so the UI polls a single endpoint instead of several per-tab requests."""
    out = {}
    try:
        from core.plugins.routes import list_plugins
        out["plugins"] = _resp_json(list_plugins())
    except Exception as exc:
        out["plugins"] = {"success": False, "error": str(exc)[:200]}
    try:
        from api.routes_patches import s_plist, s_pstats
        out["patches"] = _resp_json(s_plist())
        out["patch_stats"] = _resp_json(s_pstats())
    except Exception as exc:
        out["patches"] = {"success": False, "error": str(exc)[:200]}
        out["patch_stats"] = {"success": False}
    try:
        from api.routes_skills import skills_list
        out["skills"] = _resp_json(skills_list())
    except Exception as exc:
        out["skills"] = {"success": False, "error": str(exc)[:200]}
    return JSONResponse({"success": True, "panels": out})
