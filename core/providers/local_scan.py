# -*- coding: utf-8 -*-
"""Local models disk scanner + provider diagnostics.

Why: the panel lists models ONLY by asking RUNNING servers (ollama /api/tags,
lmstudio /models, ...). If a server is down or points at another models dir
(e.g. OLLAMA_MODELS env), a 100 GB models folder looks "invisible".

This module scans well-known on-disk locations (read-only, bounded) and probes
the local provider endpoints, then builds human/agent-readable hints.
"""
import os
import socket
from pathlib import Path

GB = 1073741824
_MAX_MODELS_PER_DIR = 200
_SCAN_TIMEOUT_S = 8.0


def _dir_size_gb(path: Path, max_files: int = 20000) -> tuple[float, int]:
    total = 0
    files = 0
    try:
        for root, _dirs, fnames in os.walk(path):
            for fn in fnames:
                files += 1
                if files > max_files:
                    return round(total / GB, 2), files
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return round(total / GB, 2), files


def _ollama_model_names(models_dir: Path) -> list[str]:
    """Ollama stores manifests in <models>/manifests/<registry>/<repo>/<tag>."""
    names: list[str] = []
    manifests = models_dir / 'manifests'
    try:
        for reg in sorted(manifests.iterdir()):
            if not reg.is_dir():
                continue
            for repo in sorted(reg.iterdir()):
                if not repo.is_dir():
                    continue
                for tag in sorted(repo.iterdir()):
                    if tag.is_file():
                        names.append(f'{reg.name}/{repo.name}:{tag.name}')
    except OSError:
        pass
    return names[:_MAX_MODELS_PER_DIR]


def _hf_model_names(hub_dir: Path) -> list[str]:
    """HF cache: models--org--name dirs."""
    names: list[str] = []
    try:
        for d in sorted(hub_dir.iterdir()):
            if d.is_dir() and d.name.startswith('models--'):
                names.append(d.name[len('models--'):].replace('--', '/'))
    except OSError:
        pass
    return names[:_MAX_MODELS_PER_DIR]


def _gguf_model_names(models_dir: Path) -> list[str]:
    names: list[str] = []
    try:
        for p in sorted(models_dir.rglob('*.gguf')):
            names.append(str(p.relative_to(models_dir)))
            if len(names) >= _MAX_MODELS_PER_DIR:
                break
    except OSError:
        pass
    return names


def candidate_dirs(home: Path | None = None, env: dict | None = None) -> list[dict]:
    """Well-known model directories with their kind. `env`/`home` injectable for tests."""
    env = env if env is not None else dict(os.environ)
    home = home or Path.home()
    out: list[dict] = []
    ollama_models = env.get('OLLAMA_MODELS') or str(home / '.ollama' / 'models')
    out.append({'kind': 'ollama', 'path': ollama_models, 'env': 'OLLAMA_MODELS' if env.get('OLLAMA_MODELS') else None})
    out.append({'kind': 'ollama-win', 'path': str(home / '.ollama' / 'models'), 'env': None})
    out.append({'kind': 'lmstudio', 'path': env.get('LM_STUDIO_MODELS') or str(home / '.lmstudio' / 'models'), 'env': 'LM_STUDIO_MODELS' if env.get('LM_STUDIO_MODELS') else None})
    out.append({'kind': 'lmstudio-cache', 'path': str(home / '.cache' / 'lm-studio' / 'models'), 'env': None})
    hf_home = env.get('HF_HOME') or str(home / '.cache' / 'huggingface')
    out.append({'kind': 'huggingface', 'path': str(Path(hf_home) / 'hub'), 'env': 'HF_HOME' if env.get('HF_HOME') else None})
    seen: set[str] = set()
    uniq = []
    for d in out:
        rp = os.path.realpath(d['path'])
        if rp in seen:
            continue
        seen.add(rp)
        uniq.append(d)
    return uniq


def scan_local_models(home: Path | None = None, env: dict | None = None) -> dict:
    """Read-only scan of local model dirs. Returns dirs with size + model names."""
    env = env if env is not None else dict(os.environ)
    dirs_out = []
    total_gb = 0.0
    total_models = 0
    for d in candidate_dirs(home=home, env=env):
        p = Path(d['path'])
        entry = {'kind': d['kind'], 'path': d['path'], 'env': d['env'], 'exists': p.is_dir(), 'size_gb': 0.0, 'models': []}
        if entry['exists']:
            size_gb, _files = _dir_size_gb(p)
            entry['size_gb'] = size_gb
            total_gb += size_gb
            if d['kind'].startswith('ollama'):
                entry['models'] = _ollama_model_names(p)
            elif d['kind'] == 'huggingface':
                entry['models'] = _hf_model_names(p)
            else:
                entry['models'] = _gguf_model_names(p)
            total_models += len(entry['models'])
        dirs_out.append(entry)
    return {
        'dirs': dirs_out,
        'total_size_gb': round(total_gb, 2),
        'total_models': total_models,
        'env': {k: env.get(k) for k in ('OLLAMA_MODELS', 'LM_STUDIO_MODELS', 'HF_HOME') if env.get(k)},
    }


def _probe_port(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def probe_local_servers() -> list[dict]:
    """Quick TCP probe of the standard local provider ports (no HTTP payloads)."""
    servers = [
        {'id': 'ollama', 'url': 'http://localhost:11434', 'host': '127.0.0.1', 'port': 11434},
        {'id': 'lmstudio', 'url': 'http://localhost:1234/v1', 'host': '127.0.0.1', 'port': 1234},
        {'id': 'bionic', 'url': 'http://localhost:1235/v1', 'host': '127.0.0.1', 'port': 1235},
        {'id': 'strata', 'url': 'http://127.0.0.1:47831/v1', 'host': '127.0.0.1', 'port': 47831},
    ]
    for s in servers:
        s['online'] = _probe_port(s['host'], s['port'])
    return servers


def build_hints(scan: dict, servers: list[dict]) -> list[str]:
    """Human-readable diagnosis: why models on disk may be invisible."""
    hints: list[str] = []
    n = scan['total_models']
    gb = scan['total_size_gb']
    if n == 0 and gb == 0:
        hints.append('На диске в известных каталогах моделей не найдено (проверьте OLLAMA_MODELS/HF_HOME/LM_STUDIO_MODELS).')
        return hints
    hints.append(f'На диске найдено моделей: {n}, суммарно ~{gb} ГБ.')
    for s in servers:
        if not s['online']:
            hints.append(f"Сервер {s['id']} ({s['url']}) не отвечает — его модели сейчас невидимы в панели. Запустите сервер или проверьте порт.")
    ollama_env = scan['env'].get('OLLAMA_MODELS')
    if ollama_env:
        hints.append(f'OLLAMA_MODELS={ollama_env} — если запущенный ollama использует дефолтный ~/.ollama/models, модели из этой папки он не увидит: задайте ту же переменную окружения серверу.')
    if not any(s['online'] for s in servers):
        hints.append('Ни один локальный сервер не онлайн: список моделей в панели пуст, хотя файлы на диске есть. Запустите `ollama serve` / LM Studio local server.')
    return hints


def diagnose(home: Path | None = None, env: dict | None = None) -> dict:
    scan = scan_local_models(home=home, env=env)
    servers = probe_local_servers()
    return {
        'success': True,
        'scan': scan,
        'servers': servers,
        'hints': build_hints(scan, servers),
    }
