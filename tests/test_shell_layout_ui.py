import io
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(rel):
    return io.open(os.path.join(ROOT, rel), encoding="utf-8").read()


def test_footer_height_dynamic_per_blocks():
    footer = _read("src/components/layout/Footer.tsx")
    layout = _read("src/utils/layout.ts")
    assert "FOOTER_ROW_H" in layout and "footerMetrics" in layout and "footerStatus" in layout
    assert "prefs.blocks.footerMetrics" in footer and "prefs.blocks.footerStatus" in footer
    assert "rows * FOOTER_ROW_H" in footer
    assert "height: 72" not in footer


def test_footer_metric_segments_highlighted():
    footer = _read("src/components/layout/Footer.tsx")
    assert "bg-gray-800/40" in footer


def test_header_mic_badge_wide_dark_block():
    mic = _read("src/components/layout/MicBadge.tsx")
    header = _read("src/components/layout/Header.tsx")
    assert "w-[120px]" in mic and "bg-[#0b0f19]" in mic
    assert "#ffffff" in mic and "#ef4444" in mic
    assert "tr.stop()" in mic
    assert "MicBadge" in header and header.index("<MicBadge />") < header.index("<PrivacyBadge />")


def test_header_update_button_own_border_progress():
    header = _read("src/components/layout/Header.tsx")
    assert "BorderArc" in header and "PillContour" in header
    assert "#34d399" in header
    assert "CheckRing" not in header


def test_updates_progress_bar_thinner():
    uh = _read("src/components/updates/UpdateHeader.tsx")
    assert "h-[2px]" in uh and "h-[3px]" not in uh


def test_updates_wizard_keeps_versions_on_poll_error():
    wiz = _read("src/components/updates/useUpdateWizard.ts")
    assert "setVersions(null)" not in wiz
    assert "setVersionError(true)" in wiz


def test_updates_wizard_has_no_horizontal_progress_strip():
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert "ProgressBar" not in header
    assert "h-[2px]" in header


def test_design_row_chip_green_when_configured():
    header = _read("src/components/updates/UpdateHeader.tsx")
    i = header.index("UI shell")
    assert "tone: 'ok'" in header[i:i + 600]
