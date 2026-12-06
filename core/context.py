# -*- coding: utf-8 -*-
"""core.context — R-113 · CTX-01 (lane30, issue #160, волна 6): кураторский контекст агента.

Слой НАД agent_engine (engine не трогаем): профили контекста определяют, какие
файлы/доки попадают в промпт, read-only preview показывает «что уйдёт в контекст»
(список файлов + оценка токенов) ДО применения, лимит — по max_tokens с усечением
по приоритету: продуктовые доки (ROADMAP/HANDOFF/...) → код → остальное.

Связка с R-115 (lane31 RAG): индекс используется ТОЛЬКО для подбора файлов
(ranker-хук set_ranker / lazy core.rag), содержимое RAG-чанков сюда не попадает.

Безопасность: только чтение внутри BASE (patch_engine.safe_path, fail closed),
никогда не читаются data/ (secrets), критичные конфиги (settings.json/config.json/
agents.json/pipelines.json/patch_manifest.json), symlink/reparse — пропускаются.
Сессионный профиль — in-memory (reset при рестарте), mutating смена — только через
POST /api/context/profile под origin-guard (api/routes_context.py, SEC-01).

Публичное read-only API для интеграции с engine: list_profiles, get_profile,
preview, build_context. Интеграция в agent_engine — только через них (если нужна).
"""
import fnmatch
import os
import re
import threading

import patch_engine
from patch_engine import safe_path, read_text
from guards import is_link_or_reparse

TIER_DOC = 0
TIER_CODE = 1
TIER_REST = 2

ALLOWED_EXTS = {'.md', '.py', '.ts', '.tsx', '.json'}
EXCLUDED_NAMES = {'settings.json', 'config.json', 'agents.json', 'pipelines.json', 'patch_manifest.json'}
EXCLUDED_PREFIXES = ('data/',)
EXCLUDED_SEGMENTS = {'secrets'}
SKIP_DIRS = {'.git', '.hg', '.svn', 'node_modules', '__pycache__', '.venv', 'venv', 'dist',
             '.vite', '.pytest_cache', 'project_archive', 'backups', '.idea', '.vscode'}

PRODUCT_DOCS = {
    'README.md',
    'docs/ROADMAP.md', 'docs/ROADMAP_CONSOLIDATED.md', 'docs/ROADMAP_ARCHIVE.md', 'docs/ROADMAP_JOURNAL.md',
    'docs/HANDOFF.md', 'docs/ARCHITECTURE.md', 'docs/USER_GUIDE.md',
    'docs/CHANGELOG.md', 'docs/NEW_FEATURES.md',
}
CODE_EXTS = {'.py', '.ts', '.tsx'}

MAX_CANDIDATES = 600
MAX_FILE_BYTES = 512 * 1024
HEAD_CHARS = 2000
MIN_TOKENS = 512
MAX_TOKENS = 32768
MIN_CHUNK_TOKENS = 128

TRUNC_MARKER = '\n... [обрезано по max_tokens]'

PROFILES = {
    'minimal': {
        'description': 'Минимум: README + HANDOFF + ARCHITECTURE (быстрые ответы на локальной модели).',
        'max_tokens': 2000,
        'patterns': ['README.md', 'docs/HANDOFF.md', 'docs/ARCHITECTURE.md'],
    },
    'roadmap-work': {
        'description': 'Работа по roadmap: продуктовые доки (ROADMAP/HANDOFF/ARCHITECTURE/CHANGELOG) — как AI-04 bootstrap, но кураторски.',
        'max_tokens': 8000,
        'patterns': ['README.md', 'docs/ROADMAP_CONSOLIDATED.md', 'docs/ROADMAP_ARCHIVE.md',
                     'docs/ROADMAP_JOURNAL.md', 'docs/HANDOFF.md', 'docs/ARCHITECTURE.md', 'docs/CHANGELOG.md', 'docs/NEW_FEATURES.md'],
    },
    'debug': {
        'description': 'Отладка: вся документация + код (core/, api/, tests/, корневые *.py).',
        'max_tokens': 16000,
        'patterns': ['docs/*', 'core/*', 'api/*', 'tests/*',
                     'agent_engine.py', 'patch_engine.py', 'guards.py', 'main.py'],
    },
    'voice': {
        'description': 'Голосовой контур: VOICE-доки + core/voice + voice-роуты + VoiceTab.',
        'max_tokens': 8000,
        'patterns': ['docs/VOICE.md', 'core/voice/*', 'api/routes_voice*', 'src/components/tabs/VoiceTab.tsx'],
    },
}

DEFAULT_PROFILE = 'roadmap-work'

_SESSION = {'profile': DEFAULT_PROFILE}
_SESSION_LOCK = threading.Lock()
_RANKER = None
_RANKER_LOCK = threading.Lock()


def estimate_tokens(text):
    """Оценка токенов как в agent_engine: max(1, chars // 4)."""
    return max(1, len(str(text or '')) // 4)


def _base():
    return patch_engine.BASE


def _tier(rel):
    if rel in PRODUCT_DOCS:
        return TIER_DOC
    ext = os.path.splitext(rel)[1].lower()
    if ext in CODE_EXTS:
        return TIER_CODE
    return TIER_REST


def _excluded(rel):
    norm = rel.replace('\\', '/')
    if norm.startswith(EXCLUDED_PREFIXES):
        return True
    parts = norm.split('/')
    if any(seg in EXCLUDED_SEGMENTS or seg in SKIP_DIRS for seg in parts[:-1]):
        return True
    if parts[-1].lower() in EXCLUDED_NAMES:
        return True
    if os.path.splitext(parts[-1])[1].lower() not in ALLOWED_EXTS:
        return True
    return False


def iter_candidates(base=None):
    """Детерминированный список rel-путей-кандидатов внутри base (walk, skip-dirs, allowlist ext, без data/secrets)."""
    root = base or _base()
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and d != 'data')
        for fn in sorted(filenames):
            rel = os.path.relpath(os.path.join(dirpath, fn), root).replace('\\', '/')
            if _excluded(rel):
                continue
            out.append(rel)
            if len(out) >= MAX_CANDIDATES:
                return sorted(out)
    return sorted(out)


def _read_head(rel, base=None):
    fp = safe_path(rel)
    if fp is None or not os.path.isfile(fp) or is_link_or_reparse(fp):
        return None
    try:
        if os.path.getsize(fp) > MAX_FILE_BYTES:
            return None
    except OSError:
        return None
    return read_text(fp)


def _query_terms(query):
    return [t for t in re.findall(r'[\w]+', str(query or '').lower()) if len(t) >= 3]


def _heuristic_score(rel, terms, head):
    score = 0.0
    base_name = os.path.basename(rel).lower()
    for t in terms:
        if t in base_name:
            score += 2.0
        elif t in rel.lower():
            score += 1.0
        if head and t in head.lower():
            score += 1.0
    return score


def set_ranker(fn):
    """R-115 hook: ranker(query, rels) -> {rel: float} — ТОЛЬКО для подбора файлов (не содержимое). None — отключить."""
    global _RANKER
    with _RANKER_LOCK:
        _RANKER = fn


def _rag_scores(query, rels):
    """Lazy-хук core.rag (lane31, R-115): если модуль появился — используем его скоринг; иначе None."""
    if not query:
        return None
    try:
        from core import rag as _rag  # noqa: F401 — появится в lane31
        if hasattr(_rag, 'score_files'):
            return _rag.score_files(query, rels)
    except Exception:
        return None
    return None


def _ranker_scores(query, rels):
    with _RANKER_LOCK:
        fn = _RANKER
    if fn is not None and query:
        try:
            out = fn(query, rels)
            if isinstance(out, dict):
                return out
        except Exception:
            return None
    return _rag_scores(query, rels)


def get_profile():
    """Текущий сессионный профиль (in-memory)."""
    with _SESSION_LOCK:
        return _SESSION['profile']


def set_profile(name):
    """Сменить сессионный профиль. -> имя профиля. ValueError на неизвестный."""
    key = str(name or '').strip().lower()
    if key not in PROFILES:
        raise ValueError('unknown context profile: %r (allowlist: %s)' % (name, ', '.join(sorted(PROFILES))))
    with _SESSION_LOCK:
        _SESSION['profile'] = key
    return key


def reset_session():
    """Сброс сессии к default (тесты)."""
    with _SESSION_LOCK:
        _SESSION['profile'] = DEFAULT_PROFILE


def list_profiles():
    current = get_profile()
    out = []
    for name in sorted(PROFILES):
        p = PROFILES[name]
        out.append({'name': name, 'description': p['description'],
                    'max_tokens': p['max_tokens'], 'patterns': list(p['patterns']),
                    'is_current': name == current})
    return out


def _clamp_tokens(value, profile_max):
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = profile_max
    return max(MIN_TOKENS, min(v, MAX_TOKENS, profile_max))


def select_files(profile=None, query=None, max_tokens=None, base=None):
    """Подбор файлов профиля: [(path, tier, score, chars, tokens, included, truncated, reason)].

    Порядок приоритета: tier (docs → code → rest), затем score desc, затем path.
    Бюджет max_tokens: файл целиком, если влезает; иначе усечение (если остаток >= MIN_CHUNK_TOKENS);
    иначе dropped (reason='budget'). read-only, сессию не меняет.
    """
    name = str(profile or '').strip().lower() or get_profile()
    if name not in PROFILES:
        raise ValueError('unknown context profile: %r (allowlist: %s)' % (profile, ', '.join(sorted(PROFILES))))
    prof = PROFILES[name]
    budget = _clamp_tokens(max_tokens, prof['max_tokens'])
    patterns = prof['patterns']
    candidates = [rel for rel in iter_candidates(base) if any(fnmatch.fnmatch(rel, pat) for pat in patterns)]
    terms = _query_terms(query)
    ranker = _ranker_scores(query, candidates) if (query and candidates) else None

    entries = []
    for rel in candidates:
        head = _read_head(rel, base)
        if head is None:
            entries.append({'path': rel, 'tier': _tier(rel), 'score': 0.0, 'chars': 0, 'tokens': 0,
                            'included': False, 'truncated': False, 'reason': 'unreadable'})
            continue
        score = _heuristic_score(rel, terms, head[:HEAD_CHARS])
        if ranker:
            try:
                score += float(ranker.get(rel, 0.0))
            except (TypeError, ValueError):
                pass
        entries.append({'path': rel, 'tier': _tier(rel), 'score': round(score, 4),
                        'chars': len(head), 'tokens': estimate_tokens(head),
                        'included': False, 'truncated': False, 'reason': ''})
    entries.sort(key=lambda e: (e['tier'], -e['score'], e['path']))

    remaining = budget
    for e in entries:
        if e['tokens'] <= remaining:
            e['included'] = True
            remaining -= e['tokens']
        elif remaining >= MIN_CHUNK_TOKENS:
            e['included'] = True
            e['truncated'] = True
            e['tokens'] = remaining
            e['reason'] = 'truncated'
            remaining = 0
        else:
            e['reason'] = 'budget'
    return entries, budget, name


def preview(profile=None, query=None, max_tokens=None, base=None):
    """Read-only preview «что уйдёт в контекст»: список файлов + оценка токенов. Сессию НЕ меняет."""
    entries, budget, name = select_files(profile=profile, query=query, max_tokens=max_tokens, base=base)
    included = [e for e in entries if e['included']]
    return {
        'read_only': True,
        'profile': name,
        'current': get_profile(),
        'max_tokens': budget,
        'total_tokens': sum(e['tokens'] for e in included),
        'files': entries,
        'dropped': sum(1 for e in entries if not e['included']),
    }


def build_context(profile=None, query=None, max_tokens=None, base=None):
    """Сборка контекстного блока (read-only) — публичная read-функция для интеграции с engine.

    -> {'read_only': True, 'profile', 'files', 'chars', 'tokens', 'context'} (формат как bootstrap_context).
    """
    entries, budget, name = select_files(profile=profile, query=query, max_tokens=max_tokens, base=base)
    blocks = []
    files_out = []
    for e in entries:
        if not e['included']:
            continue
        text = _read_head(e['path'], base)
        if text is None:
            continue
        if e['truncated']:
            keep = max(0, e['tokens'] * 4 - len(TRUNC_MARKER))
            text = text[:keep] + TRUNC_MARKER
        files_out.append({k: e[k] for k in ('path', 'tier', 'score', 'chars', 'tokens', 'truncated')})
        blocks.append('--- CONTEXT FILE: %s (tier %d) [read-only] ---\n%s' % (e['path'], e['tier'], text))
    context = '\n\n'.join(blocks)
    return {
        'read_only': True,
        'profile': name,
        'max_tokens': budget,
        'files': files_out,
        'chars': len(context),
        'tokens': estimate_tokens(context),
        'context': context,
    }
