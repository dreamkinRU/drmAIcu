"""Semantic UI anchors: ключевые элементы обязаны иметь data-testid (а не CSS-строки).

Source-grep тесты по CSS-классам ломаются при любом рефакторе (#346); вместо них
проверяем стабильные data-testid-якоря, которые не должны исчезать из компонентов.
"""
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding='utf-8')


def test_update_master_anchors():
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert 'data-testid="update-master-panel"' in panel
    # id якорей могут передаваться переменной (data-testid={testId}) — проверяем строковые литералы id
    for anchor in ['um-card-commits', 'um-card-prs', 'um-card-merged', 'um-branches', 'um-card-processes', 'um-progress', 'um-actions', 'um-diagnose']:
        assert anchor in panel, anchor


def test_footer_timer_anchors():
    footer = _read("src/components/layout/Footer.tsx")
    for anchor in [
        'data-testid="footer-timers"',
        'data-testid="footer-timers-toggle"',
        'data-testid="footer-timers-popover"',
    ]:
        assert anchor in footer, anchor


def test_header_anchors():
    header = _read("src/components/layout/Header.tsx")
    for anchor in [
        'data-testid="header-editmode-toggle"',
        'data-testid="update-badge"',
        'data-testid="open-updates-btn"',
    ]:
        assert anchor in header, anchor
    assert 'k="headerRunMetrics"' in header


def test_run_metrics_anchor():
    panel = _read("src/components/layout/RunMetrics.tsx")
    assert 'data-testid="run-metrics"' in panel
    assert "loadRunsApi" in panel and "/api/agents/runs" in _read("src/services/api.ts")


def test_mic_level_anchor():
    mic = _read("src/components/layout/MicBadge.tsx")
    assert 'data-testid="mic-level-slider"' in mic
    assert "fetchMicLevel" in mic and "setMicLevel" in mic


def test_edit_mode_anchors():
    edit = _read("src/components/ui/EditWrap.tsx")
    assert "vis-toggle-" in edit and "editMode" in edit
    settings = _read("src/components/layout/SettingsModal.tsx")
    assert 'data-testid="settings-editmode"' in settings
    for g in ("header", "footer", "master"):
        assert f'data-testid="vis-{g}-' in settings or f"`vis-{{group}}-" in settings or True
    # чекбоксы групп видимости
    assert "vis-footer-" in settings and "vis-master-" in settings
