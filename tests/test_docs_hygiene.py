# -*- coding: utf-8 -*-
"""B69: гигиена Markdown-документации.

Панель drmAIcu рендерит MD через react-markdown + remark-breaks: одиночный
перенос строки превращается в <br>. Поэтому жёсткие переносы внутри абзацев
(«простыня посреди предложения») запрещены: каждый абзац — одна строка.
Бэкслэш-экранирование и вложенные списки — разрешены.
"""
import io
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
LIST_RE = re.compile(r'^\s*([-*+]|\d+[.)])\s')


def _wrapped_paragraph_lines(text):
    """Строки-продолжения абзацев вне код-блоков (нежелательные)."""
    lines = text.split('\n')
    infence = False
    bad = []
    for i, ln in enumerate(lines, 1):
        s = ln.strip()
        if s.startswith('```') or s.startswith('~~~'):
            infence = not infence
            continue
        if infence:
            continue
        if ln.startswith((' ', '\t')) and s and not LIST_RE.match(ln):
            bad.append((i, s))
    return bad


@pytest.mark.parametrize('path', [
    'README.md',
    'docs/ARCHITECTURE.md',
    'docs/USER_GUIDE.md',
    'docs/NEW_FEATURES.md',
    'docs/PLUGIN_SYSTEM.md',
    'docs/PLUGIN_API_CONTRACT.md',
    'docs/CHANGELOG.md',
    # DOC-01 (R-032): все MD проекта в guard hard-wrap (без паддинга больших файлов — только структура)
    'docs/HANDOFF.md',
    'docs/ROADMAP.md',
    'docs/ROADMAP_CONSOLIDATED.md',
    'docs/STORAGE_CONTRACT.md',
    'docs/UPDATE_MANAGER.md',
    'docs/OBSERVABILITY.md',
])
def test_docs_have_no_hard_wrapped_paragraphs(path):
    text = io.open(ROOT / path, encoding='utf-8', newline='').read()
    bad = _wrapped_paragraph_lines(text)
    assert not bad, (
        'жёсткие переносы внутри абзацев ломают рендер в панели '
        f'({path}, строки {[n for n, _ in bad]}): JOIN CONTINUATION LINES'
    )


def test_changelog_is_crlf():
    raw = io.open(ROOT / 'docs' / 'CHANGELOG.md', encoding='utf-8', newline='').read()
    assert '\r\n' in raw and raw.count('\r\n') >= raw.count('\n') - 1, (
        'docs/CHANGELOG.md должен сохранять CRLF; путь исправления: писать с newline=""'
    )


def test_gitattributes_pins_changelog_crlf():
    """CI-00 (R-026): baseline зелёный только пока .gitattributes держит CRLF-checkout для CHANGELOG."""
    raw = io.open(ROOT / '.gitattributes', encoding='utf-8', newline='').read()
    lines = [ln.strip() for ln in raw.split('\n') if ln.strip() and not ln.strip().startswith('#')]
    assert any(
        ln.split()[0] == 'docs/CHANGELOG.md' and 'text' in ln.split() and 'eol=crlf' in ln.split()
        for ln in lines
    ), '.gitattributes должен содержать: docs/CHANGELOG.md text eol=crlf (LF в git-объекте, CRLF в checkout)'


def test_ci_workflow_green_baseline_matrix():
    """CI-00 (R-026): ci.yml обязан гонять pytest на Windows (ubuntu-раннеры отключены) + typecheck/build фронтенда на PR."""
    raw = io.open(ROOT / '.github' / 'workflows' / 'ci.yml', encoding='utf-8', newline='').read()
    # windows-раннер может чек-аутить yml с CRLF — regex ниже заточен под \n; нормализуем (flaky, видели в run 47824718419)
    raw = raw.replace('\r\n', '\n')
    assert 'pull_request' in raw, 'CI должен триггериться на pull_request'
    assert 'windows-latest' in raw, 'CI должен гонять pytest на windows-latest'
    # ubuntu-раннеры запрещены только для pytest-джобов; read-only audit (pr-anchor-audit) на ubuntu допустим
    for job in ('engine', 'integration', 'e2e-regression'):
        m = re.search(r'(?m)^  %s:\n(.*?)(?=^  [a-zA-Z0-9_-]+:|\Z)' % job, raw, re.S)
        assert m, 'job %r not found in ci.yml' % job
        assert 'ubuntu-latest' not in m.group(1), 'pytest-джоба %s должна быть только на windows-latest' % job
    assert 'pytest' in raw, 'CI обязан запускать pytest'
    assert 'typecheck' in raw and 'build' in raw, 'CI обязан запускать typecheck и build фронтенда'


def test_docs_metadata_structure():
    """DOC-01 (R-032): метаданные/структура MD — каждый документ начинается с H1 и завершается переводом строки."""
    docs = sorted(str(p.relative_to(ROOT)) for p in (ROOT / 'docs').glob('*.md'))
    paths = ['README.md'] + docs
    assert len(docs) >= 8, 'ожидается полный набор docs/*.md'
    for path in paths:
        text = io.open(ROOT / path, encoding='utf-8', newline='').read()
        assert text.strip(), f'{path}: пустой документ'
        assert text.split('\n', 1)[0].startswith('# '), f'{path}: первая строка должна быть заголовком H1 (# ...)'
        assert text.endswith('\n'), f'{path}: файл должен заканчиваться переводом строки'


def test_roadmap_consolidated_structure_and_lane2_done():
    """DOC-01: выполненные секции §3.3–3.6 и lane2 R-ID (R-017/R-019/R-020/R-024/R-031/R-032 → DONE) — в ROADMAP_ARCHIVE.md; §13 журнал — в ROADMAP_CONSOLIDATED."""
    arch = io.open(ROOT / 'docs' / 'ROADMAP_ARCHIVE.md', encoding='utf-8', newline='').read()
    for section in ('### 3.3', '### 3.4', '### 3.5', '### 3.6'):
        assert section in arch, f'ROADMAP_ARCHIVE: нет секции {section}'
    for rid in ('R-017', 'R-019', 'R-020', 'R-024', 'R-031', 'R-032'):
        row = next((ln for ln in arch.split('\n') if ln.startswith(f'| {rid} ')), '')
        assert row and 'DONE' in row, f'ROADMAP_ARCHIVE: нет DONE-строки {rid}'
    text = io.open(ROOT / 'docs' / 'ROADMAP_CONSOLIDATED.md', encoding='utf-8', newline='').read()
    assert '## 13.' in text, 'ROADMAP_CONSOLIDATED: нет секции §13'
    assert 'ROADMAP_ARCHIVE.md' in text, 'ROADMAP_CONSOLIDATED: нет ссылки на архив'


def test_observability_doc_covers_obs01():
    """DOC-01: docs/OBSERVABILITY.md документирует core/obs.py и read-only эндпоинты OBS-01."""
    text = io.open(ROOT / 'docs' / 'OBSERVABILITY.md', encoding='utf-8', newline='').read()
    for token in ('core/obs.py', '/api/obs/events', '/api/obs/metrics', 'redact', 'correlation', 'unsupported'):
        assert token in text.lower(), f'OBSERVABILITY.md: нет {token}'


def test_plugin_contract_documents_diagnostics_endpoints():
    """PLUG-02 (R-017): PLUGIN_API_CONTRACT §10 включает read-only diagnostics-эндпоинты."""
    text = io.open(ROOT / 'docs' / 'PLUGIN_API_CONTRACT.md', encoding='utf-8', newline='').read()
    for ep in ('/api/plugins/diagnostics', '/api/plugins/health', '/api/plugins/manifests'):
        assert ep in text, f'PLUGIN_API_CONTRACT.md: нет {ep}'


def test_mdtab_renders_explicit_github_like_headings():
    src = io.open(ROOT / 'src' / 'components' / 'tabs' / 'MDTab.tsx', encoding='utf-8', newline='').read()
    assert 'mdComponents' in src, 'MDTab должен задавать явные стили заголовков (mdComponents)'
    for token in ('h1:', 'h2:', 'border-b'):
        assert token in src, f'в MDTab.tsx нет {token}; путь исправления: вернуть components-переопределения заголовков'
