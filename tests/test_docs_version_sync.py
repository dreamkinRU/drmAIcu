# -*- coding: utf-8 -*-
"""R-175 DOC-DRIFT-GATE (Wave 9 v4.1+, lane50, issue #199): CI-gate дрейфа версий в шапках docs vs version.py.

`version.py` — единственный источник версии (B68 FIX P2-21). Шапка каждого файла из DOC_PATHS
(строки до первого заголовка `## `, не более HEADER_MAX_LINES) обязана содержать version-бейдж
с актуальным `VERSION` из version.py:
- README.md / docs/ARCHITECTURE.md / docs/USER_GUIDE.md / docs/NEW_FEATURES.md — `**Версия {VERSION} ...**`;
- docs/HANDOFF.md — `**Актуально для:** v{VERSION} ...`.

Дрейф любого из 5 файлов → fail с понятным diff (R-141); отсутствующий файл → fail, не skip (R-144).
Негативный кейс: version.py подменён во временной копии → гейт обязан упасть (R-142).
"""
import io
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

DOC_PATHS = (
    'README.md',
    'docs/ARCHITECTURE.md',
    'docs/USER_GUIDE.md',
    'docs/NEW_FEATURES.md',
    'docs/HANDOFF.md',
)
HEADER_MAX_LINES = 30
VERSION_ASSIGN_RE = re.compile(r"^VERSION\s*=\s*['\"]([^'\"]+)['\"]\s*$", re.MULTILINE)


def _read_version(root):
    path = root / 'version.py'
    assert path.is_file(), f'R-175: version.py не найден: {path}'
    text = io.open(path, encoding='utf-8', newline='').read()
    m = VERSION_ASSIGN_RE.search(text)
    assert m, "R-175: version.py: не найдена строка VERSION = '...'"
    return m.group(1).strip()


def _badge_re(version):
    return re.compile(r'(?:Версия|Актуально\s+для)\s*:?\s*\**\s*v?' + re.escape(version) + r'\b')


def _header_lines(text):
    lines = text.split('\n')
    cut = len(lines)
    for i, ln in enumerate(lines):
        if ln.startswith('## '):
            cut = i
            break
    return lines[:min(cut, HEADER_MAX_LINES)]


def _find_drift(root):
    """Список дрейфов шапок относительно version.py; пустой список = docs синхронизированы (fail-closed)."""
    version = _read_version(root)
    badge = _badge_re(version)
    drift = []
    for rel in DOC_PATHS:
        path = root / rel
        if not path.is_file():
            drift.append(
                f'{rel}: файл отсутствует (fail-closed, не skip); '
                f'в шапке ожидается бейдж версии {version} из version.py'
            )
            continue
        header = _header_lines(io.open(path, encoding='utf-8', newline='').read())
        if not badge.search('\n'.join(header)):
            drift.append(
                f'{rel}: в шапке нет бейджа версии {version} из version.py '
                f'(форматы: "Версия {version} ..." / "Актуально для: v{version} ..."); шапка файла:\n'
                + '\n'.join(header)
            )
    return drift


@pytest.mark.parametrize('path', DOC_PATHS)
def test_docs_header_has_version_badge_from_version_py(path):
    """R-141: каждый из 5 доков в шапке содержит `Версия {VERSION}` из version.py (отдельное падение на файл)."""
    version = _read_version(ROOT)
    header = _header_lines(io.open(ROOT / path, encoding='utf-8', newline='').read())
    assert _badge_re(version).search('\n'.join(header)), (
        f'{path}: шапка не содержит версию {version} из version.py '
        f'(ожидается "Версия {version} ..." или "Актуально для: v{version} ...")'
    )


def test_docs_version_sync_gate_green_on_repo():
    drift = _find_drift(ROOT)
    assert not drift, 'R-175 DOC-DRIFT-GATE: дрейф версий в шапках docs vs version.py:\n' + '\n'.join(drift)


def _make_tmp_repo(tmp_path):
    """Временная копия version.py + 5 доков для негативных кейсов."""
    (tmp_path / 'docs').mkdir()
    (tmp_path / 'version.py').write_text(io.open(ROOT / 'version.py', encoding='utf-8').read(), encoding='utf-8')
    for rel in DOC_PATHS:
        (tmp_path / rel).write_text(io.open(ROOT / rel, encoding='utf-8').read(), encoding='utf-8')
    return tmp_path


def test_tmp_copy_in_sync_passes(tmp_path):
    assert _find_drift(_make_tmp_repo(tmp_path)) == []


def test_negative_version_py_monkeypatched_in_tmp_copy_fails(tmp_path):
    """R-142: version.py во временной копии подменён (9.9.9) → гейт обязан упасть по всем 5 файлам."""
    root = _make_tmp_repo(tmp_path)
    (root / 'version.py').write_text("VERSION = '9.9.9'\n", encoding='utf-8')
    drift = _find_drift(root)
    assert drift, 'негативный кейс: при VERSION=9.9.9 гейт обязан вернуть дрейф'
    assert len(drift) == len(DOC_PATHS), f'ожидался дрейф всех {len(DOC_PATHS)} файлов: {drift}'
    for rel in DOC_PATHS:
        assert any(d.startswith(rel + ':') for d in drift), f'негативный кейс: нет дрейфа для {rel}'


def test_negative_single_doc_header_drift_fails(tmp_path):
    root = _make_tmp_repo(tmp_path)
    version = _read_version(root)
    readme = root / 'README.md'
    readme.write_text(
        io.open(readme, encoding='utf-8').read().replace(f'Версия {version}', 'Версия 0.0.0-drift', 1),
        encoding='utf-8',
    )
    drift = _find_drift(root)
    assert len(drift) == 1 and drift[0].startswith('README.md:'), f'ожидался дрейф только README.md: {drift}'


def test_negative_missing_doc_fails_not_skips(tmp_path):
    """R-144 fail-closed: удалённый файл попадает в дрейф (fail), а не в skip."""
    root = _make_tmp_repo(tmp_path)
    (root / 'docs' / 'HANDOFF.md').unlink()
    drift = _find_drift(root)
    assert len(drift) == 1 and drift[0].startswith('docs/HANDOFF.md:') and 'отсутствует' in drift[0], drift
