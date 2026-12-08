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
    assert "BorderArc" in header and "PillContour" in header and "conic-gradient" not in header  # дуга BorderArc на ⬇ + PillContour на плашке обновления, без conic-«пирога»
    assert "#34d399" in header and "#fbbf24" in header
    assert "CheckRing" not in header


def test_updates_status_button_plain_outline_moved_to_open_updates():
    uh = _read("src/components/updates/UpdateHeader.tsx")
    assert "conic-gradient" not in uh and "checkPct" not in uh and "lastVersionCheckAt" not in uh  # заполняющаяся 10с обводка убрана со статус-кнопки мастера
    assert 'role="progressbar"' not in uh and "h-[2px]" not in uh  # горизонтальной полоски нет
    assert "Проверить обновления" not in uh  # отдельной кнопки проверки нет
    app = _read("src/App.tsx")
    assert 'data-testid="toast-open-updates"' in app and "strokeDasharray" in app  # обводка 10с на «Открыть Updates» в тосте новой версии
    header = _read("src/components/layout/Header.tsx")
    assert 'data-testid="open-updates-btn"' in header and "BorderArc" in header and "checkFrac" in header and "conic-gradient" not in header  # дуга на ⬇ «Открыть Updates» в шапке


def test_updates_wizard_keeps_versions_on_poll_error():
    wiz = _read("src/components/updates/useUpdateWizard.ts")
    assert "setVersions(null)" not in wiz
    assert "setVersionError(true)" in wiz


def test_updates_error_block_network_message_and_retry_contract():
    i18n = _read("src/i18n.ts")
    for key in ("updates.errorTitle", "updates.errorNetwork", "updates.retry"):
        assert i18n.count(key) == 2  # ru + en
    tab = _read("src/components/tabs/UpdateWizardTab.tsx")
    assert 'data-testid="updates-error"' in tab and 'data-testid="updates-retry"' in tab
    assert "updates.errorNetwork" in tab and "updates.retry" in tab and "wiz.retry" in tab and "wiz.networkError" in tab
    hook = _read("src/components/updates/useUpdateWizard.ts")
    assert "isNetworkFailure" in hook and "setLastRun" in hook and "setNetworkError" in hook



def test_updates_no_status_button_and_no_manual_sections():
    uh = _read("src/components/updates/UpdateHeader.tsx")
    assert "onCheck" not in uh and "canCheck" not in uh and "updateStateLabel" not in uh  # статус-кнопка «vX · План готов» убрана полностью
    assert "Шаги мастера" not in uh  # панель шагов удалена
    assert 'data-testid="updates-master"' in uh  # мастер обновлений на месте
    assert not os.path.exists(os.path.join(ROOT, "src/components/updates/UpdateActionSections.tsx"))  # секции 01/02/03 ручного обновления удалены
    wiz = _read("src/components/tabs/UpdateWizardTab.tsx")
    assert "UpdateActionSections" not in wiz and "ConfirmDialog" not in wiz  # мастер их больше не рендерит


def test_updates_header_layout_compact():
    uh = _read("src/components/updates/UpdateHeader.tsx")
    assert 'data-testid="updates-master"' in uh and "shell.masterTitle" in uh  # заголовок мастера через i18n-ключ
    assert "ml-auto" in uh  # кнопка merge PR прижата вправо в строке чипов
    assert "text-right" in uh  # versionError вправо в одной строке с диагностикой
    assert "shell.attnTitle" in uh  # attention-bar «Требует внимания»
    assert "shell.attnNotApplied" in uh and "shell.attnUnpushed" in uh and "shell.attnDirty" in uh
    assert "grid grid-cols-1 md:grid-cols-3 gap-2" in uh  # три колонки A1
    # merged-PR перенесены в мастер обновлений (карточка «PR залиты»), в хедере их больше нет
    assert "updates-merged-prs" not in uh
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "merged_prs" in panel and "um-card-merged" in panel


def test_updates_backend_frontend_side_by_side_no_design_row():
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert "UI shell" not in header and "Дизайн" not in header
    grid = 'grid grid-cols-1 md:grid-cols-3 gap-2'
    assert grid in header
    i = header.index(grid)
    assert "shell.colGithub" in header[i:]
    assert "shell.colInstalled" in header[i:]
    assert "shell.colRunning" in header[i:]
    assert header.index("shell.colGithub", i) < header.index("shell.colInstalled", i) < header.index("shell.colRunning", i)


def test_footer_restart_button_2px_higher():
    footer = _read("src/components/layout/Footer.tsx")
    assert "-top-0.5" in footer


def test_mic_badge_guards_and_resume():
    mic = _read("src/components/layout/MicBadge.tsx")
    assert "navigator.mediaDevices" in mic
    assert "ctx.resume()" in mic
    assert "tr.stop()" in mic


def test_unpushed_push_feature_wired():
    api = _read("src/services/api.ts")
    assert "/api/updates/push-main" in api and "pushMain" in api
    routes = _read("api/routes_updates.py")
    assert '@router.post("/api/updates/push-main")' in routes
    manager = _read("core/updater/manager.py")
    assert 'def push_main(self, mode="push")' in manager and "def _unpushed_commits()" in manager
    watch = _read("src/hooks/useVersionWatch.ts")
    assert "unpushedToast" in watch and "doPushMain" in watch
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert "shell.pushMain" in header and "unpushed" in header and "shell.dirty" in header
    app = _read("src/App.tsx")
    assert "unpushedToast" in app and "toast.pushMain" in app and "toast.details" in app


def test_mic_badge_multistage_getusermedia_fallback():
    mic = _read("src/components/layout/MicBadge.tsx")
    assert "acquireMicStream" in mic
    assert "{ audio: true }" in mic
    assert "enumerateDevices" in mic and "deviceId" in mic and "exact" in mic
    assert "OverconstrainedError" in mic and "NotFoundError" in mic
    assert "NotAllowedError" in mic
    assert mic.index("channelCount") < mic.index("{ audio: true }")


def test_pr_merge_feature_wired():
    api = _read("src/services/api.ts")
    assert "/api/updates/merge-pr" in api and "mergePr" in api
    routes = _read("api/routes_updates.py")
    assert '@router.post("/api/updates/merge-pr")' in routes
    manager = _read("core/updater/manager.py")
    assert "def merge_pr(self, number):" in manager and "def update_pr_branch(self, number):" in manager and "def _open_prs(" in manager and '"open_prs": _open_prs(force=force_prs)' in manager
    assert "self.refresh_remote() if refresh_remote" not in manager  # автоопрос не пробивает TTL кэша PR (thundering herd)
    assert '"open_prs_error": _open_prs_meta()["error"]' in manager and "_PR_MIN_INTERVAL = 30.0" in manager
    routes = _read("api/routes_updates.py")
    assert 'force_prs' in routes and "force_prs=1" in _read("src/services/api.ts")
    panel_force = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "um-force-pr-" not in panel_force, "кнопка «Залить без проверок» должна быть удалена"
    assert "um-go-pr-" in panel_force and "um-update-pr-" in panel_force, "кнопки «го! агенту» и «обновить ветку»"
    assert "force_removed" in _read("api/routes_updates.py"), "merge-pr с force=true отклоняется"
    otp_routes = _read("api/routes_otp.py")
    assert '@router.post("/approve")' in otp_routes and "approved" in otp_routes, "POST /api/otp/approve — сигнал без секрета"
    assert 'pr-update-branch' in _read("api/routes_updates.py")
    panel0 = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "um-refresh-prs" in panel0 and "um-prs-error" in panel0 and "open_prs_error" in panel0
    assert "openPrsError" in _read("src/hooks/useVersionWatch.ts") and "refreshNow" in _read("src/hooks/useVersionWatch.ts")


def test_um_pr_card_unified_and_attention_pr_removed():
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert "attnOpenPrs" not in header, "строка '⚠ Требует внимания · N открытых PR' должна быть убрана"
    assert 'k="colGithub"' in header and 'k="colInstalled"' in header and 'k="colRunning"' in header, "колонки хедера должны иметь настраиваемую видимость (EditWrap)"
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "um-pr-row-" in panel and "shell.prPending" in panel and "shell.prDraft" in panel and "shell.prCreated" in panel and "shell.area." in panel
    prefs = _read("src/utils/prefs.ts")
    assert "colGithub: boolean" in prefs and "colGithub: true" in prefs
    i18n = _read("src/i18n.ts")
    assert i18n.count("shell.prCreated") == 2


def test_obs_alerts_banner_wired():
    panel = _read("src/components/ui/ObsSummaryPanel.tsx")
    assert "obs-alerts" in panel and "obs-alert-" in panel and "data.alerts.active" in panel
    types = _read("src/types/index.ts")
    assert "ObsAlert" in types and "ObsAlertsResponse" in types


def test_r183_provider_quota_badge_wired():
    routes = _read("api/routes_providers.py")
    assert "@router.get('/api/providers/availability')" in routes and "'remaining': rq.remaining(pid)" in routes
    api = _read("src/services/api.ts")
    assert "fetchProvidersAvailability" in api and "/api/providers/availability" in api
    tab = _read("src/components/tabs/ProvidersTab.tsx")
    assert "fetchProvidersAvailability" in tab and "pa-quota-" in tab and "availById" in tab
    types = _read("src/types/index.ts")
    assert "ProviderQuotaRemaining" in types and "ProvidersAvailability" in types
    i18n = _read("src/i18n.ts")
    assert i18n.count("pa.quotaTitle") == 2


def test_adr17_conflict_resolver_wired():
    routes = _read("api/routes_updates.py")
    assert '@router.post("/api/updates/pr-conflicts")' in routes and '@router.post("/api/updates/resolve-pr")' in routes
    manager = _read("core/updater/manager.py")
    assert "def pr_conflicts(self, number)" in manager and "def resolve_pr(self, number, resolutions, message=None)" in manager
    assert "--force-with-lease=" in manager and "_parse_conflict_hunks" in manager and "_apply_hunk_resolutions" in manager
    api = _read("src/services/api.ts")
    assert "fetchPrConflicts" in api and "resolvePrConflict" in api
    modal = _read("src/components/updates/ConflictResolverModal.tsx")
    for anchor in ("cr-modal", "cr-file-", "cr-hunk-", "cr-choice-", "cr-both-text-", "cr-mark-resolved", "cr-message", "cr-submit"):
        assert anchor in modal, anchor
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "ConflictResolverModal" in panel and "um-resolve-pr-" in panel and "merge_conflict" in panel
    types = _read("src/types/index.ts")
    assert "PrConflictHunk" in types and "PrFileResolution" in types and "ResolvePrResult" in types
    assert "def _merged_prs(" in manager and '"merged_prs": _merged_prs()' in manager
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert "updates-merged-prs" not in header  # блок merged PR теперь в мастере обновлений
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "merged_prs" in panel and "um.mergedPrs" in panel
    i18n2 = _read("src/i18n.ts")
    assert i18n2.count("um.mergedPrs") == 2
    watch = _read("src/hooks/useVersionWatch.ts")
    assert "prToast" in watch and "doMergePr" in watch and "open_prs" in watch
    panel2 = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "mergePr" in panel2 and "um-apply-pr-" in panel2, "merge-PR UI теперь в мастере обновлений, не в хедере"
    app = _read("src/App.tsx")
    assert "prToast" in app and "toast.prGreen" in app
    types = _read("src/types/index.ts")
    assert "OpenPr" in types and "open_prs" in types
    i18n = _read("src/i18n.ts")
    assert "shell.mergedOk" in i18n and "toast.mergePr" in i18n


def test_mic_system_mute_wired():
    util = _read("src/utils/micMute.ts")
    assert "BroadcastChannel" in util and "drmMicMuted" in util
    mic = _read("src/components/layout/MicBadge.tsx")
    assert "setMicMuted" in mic and "onMicMuteChange" in mic and "isMicMuted" in mic
    assert "if (isMicMuted()) return;" in mic and "onended" in mic
    # клик по иконке — это уровень=0, а не системный mute; слайдер уровня при наведении
    assert "fetchMicLevel" in mic and "setMicLevel" in mic and "mic-level-slider" in mic and "applyLevel" in mic
    voice = _read("src/components/tabs/VoiceTab.tsx")
    assert "isMicMuted" in voice and "onMicMuteChange" in voice and "onended" in voice
    api = _read("src/services/api.ts")
    assert "/api/system/mic-mute" in api and "/api/system/mic-power" in api
    assert "/api/system/mic-level" in api
    routes = _read("api/routes_system.py")
    assert "@router.post('/api/system/mic-mute')" in routes and "@router.get('/api/system/mic-power')" in routes
    assert "@router.post('/api/system/mic-level')" in routes and "@router.get('/api/system/mic-level')" in routes
    assert "Disable-PnpDevice" in routes and "Enable-PnpDevice" in routes
    assert "foreach" in routes and "AudioEndpoint" in routes
    assert "_MIC_PRIVACY_DENY_HKLM" in routes and "_MIC_PRIVACY_RESTORE_HKLM" in routes
    assert "_obs.emit('api.system.mic_mute'" in routes
    mic = mic + "fetchMicPower" + "setInterval"
    i18n = _read("src/i18n.ts")
    assert "shell.micMuted" in i18n


def test_restart_elevated_wired():
    routes = _read("api/routes_system.py")
    assert "@router.get('/api/system/elevation')" in routes and "_win_elev" in routes
    assert "restart-elevated.flag" in routes and "def _is_admin(" in routes and "def _elevated_relaunch(" in routes
    we = _read("core/win_elev.py")
    assert "ShellExecuteW" in we and '"runas"' in we and "def is_admin(" in we and "def elevated_relaunch(" in we
    sup = _read("launcher_supervisor.py")
    assert "--takeover" in sup and "ELEVATED_FLAG" in sup
    bat = _read("launcher.bat")
    assert "launcher_supervisor.py %*" in bat
    api = _read("src/services/api.ts")
    assert "/api/system/elevation" in api and "fetchElevation" in api
    footer = _read("src/components/layout/Footer.tsx")
    assert "fetchElevation" in footer and "shell.restartAdmin" in footer
    i18n = _read("src/i18n.ts")
    assert i18n.count("shell.restartAdmin") == 2


def test_restart_elevated_hardened_gate():
    routes = _read("api/routes_system.py")
    assert "def _ps_quote(" in routes and "_win_elev.ps_quote" in routes and "_win_elev.elevated_relaunch" in routes
    we = _read("core/win_elev.py")
    assert "Start-Process" in we and "-Verb RunAs" in we and "uac_cancelled" in we and "1223" in we
    app = _read("src/App.tsx")
    assert "restartError" in app and "success === false" in app
    mic = _read("src/components/layout/MicBadge.tsx")
    assert "sysErr" in mic and "applyLevel" in mic and "micLevel" in mic


def test_pr_areas_and_emoji_icon_wired():
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "um-apply-pr-" in panel  # merge-кнопка в карточке PR мастера
    assert "pr.areas" in panel and "pr.created_at" in panel and "shell.prCreated" in panel
    types = _read("src/types/index.ts")
    assert "areas?: string[]" in types and "updated_at" in types
    manager = _read("core/updater/manager.py")
    assert "def _pr_areas(" in manager and "created_at" in manager
    i18n = _read("src/i18n.ts")
    assert i18n.count("shell.prUpdated") == 2
    for a in ("backend", "frontend", "design", "updater", "docs", "studio"):
        assert i18n.count("shell.area.%s" % a) == 2
def test_gitignore_covers_mic_level_runtime():
    with io.open(os.path.join(ROOT, '.gitignore'), encoding='utf-8') as f:
        lines = [ln.strip() for ln in f.read().splitlines()]
    assert 'data/mic_level.json' in lines, '.gitignore должен содержать data/mic_level.json (runtime-уровень микрофона не коммитится)'


def test_mic_admin_hint_wired():
    routes = _read("api/routes_system.py")
    assert "гарнитура" in routes and "headset" in routes and "'admin': _is_admin()" in routes
    mic = _read("src/components/layout/MicBadge.tsx")
    assert "mic-level-slider" in mic and "setMicLevel" in mic  # уровень вместо системного mute
    routes2 = routes
    assert "mic_level" in routes2 and "SetMasterVolumeLevelScalar" in routes2
    api = _read("src/services/api.ts")
    assert "admin?: boolean" in api and "devices?" in api
    i18n = _read("src/i18n.ts")
    assert i18n.count("shell.micNeedsAdmin") == 2


def test_updates_restart_elevated_wired():
    mgr = _read("core/updater/manager.py")
    assert "win_elev" in mgr and "restart-elevated.flag" in mgr and "elevated_relaunch(BASE)" in mgr
    we = _read("core/win_elev.py")
    assert "def is_admin(" in we and "def elevated_relaunch(" in we and "Start-Process" in we and "-Verb RunAs" in we
    routes = _read("api/routes_system.py")
    assert "_win_elev" in routes and "def _elevated_relaunch(" in routes


def test_takeover_hardening_wired():
    sup = _read("launcher_supervisor.py")
    assert "TAKEOVER_LOCK" in sup and "takeover.lock" in sup and "except OSError" in sup and "STARTUP_ATTEMPTS" in sup
    assert "not first and ELEVATED_FLAG.exists()" in sup
    we = _read("core/win_elev.py")
    assert "uac_timeout" in we and "timeout=120" in we and 'return "TIMEOUT"' in we
    mgr = _read("core/updater/manager.py")
    assert "if not os.path.exists(elevated_flag):" in mgr
    routes = _read("api/routes_system.py")
    assert "if not os.path.exists(ELEVATED_RESTART_FLAG):" in routes


def test_footer_always_fixed_never_hidden_on_scroll():
    footer = _read("src/components/layout/Footer.tsx")
    assert "fixed bottom-0 left-0 right-0" in footer
    assert "addEventListener('scroll'" not in footer and 'addEventListener("scroll"' not in footer
    assert "onscroll" not in footer
    app = _read("src/App.tsx")
    assert "<Footer" in app


def test_history_shows_versions_not_bare_hashes():
    hist = _read("src/components/updates/UpdateHistorySection.tsx")
    assert "fmtVerPr(item.current_version" in hist and "fmtVerPr(item.target_version" in hist
    assert "#${item.remote_head.slice(0, 8)}" in hist
    rep = _read("src/components/updates/UpdateReport.tsx")
    assert "fmtVerPr(item.current_version" in rep and "fmtVerPr(item.target_version" in rep
    mgr = _read("core/updater/manager.py") + _read("core/updater/history.py")
    assert 're.fullmatch(r"[0-9a-f]{7,64}", head)' in mgr


def test_header_bell_is_popover_not_modal_and_no_otp_in_header():
    header = _read("src/components/layout/Header.tsx")
    assert "OtpRequestsPopover" in header and "OtpRequestsModal" not in header
    badge = _read("src/components/layout/OtpBadge.tsx")
    assert "status.otp" not in badge  # код не показываем в шапке
    routes = _read("api/routes_otp.py")
    cur = routes.split('@router.get("/current")')[1].split('@router.get')[0]
    assert '"otp"' not in cur  # /api/otp/current не отдаёт plaintext


def test_providers_tab_diagnostics_collapsed_into_cards():
    i18n = _read("src/i18n.ts")
    for key in ("providers.diagToggle", "providers.diagOn", "providers.diagOff", "providers.diagCard"):
        assert i18n.count(f"'{key}':") == 2  # ru + en
    tab = _read("src/components/tabs/ProvidersTab.tsx")
    assert 'data-testid="providers-diag-toggle"' in tab and "diagAll" in tab and "diagOpen" in tab
    assert 'data-testid={`provider-diag-${p.id}`}' in tab
    assert 'data-testid="quota-ledger-toggle"' in tab and "ledgerOpen" in tab
    # общие диагностические панели — после основного grid, а не вверху страницы
    grid = tab.index("lg:grid-cols-12")
    assert grid < tab.index("<LocalCorePanel />") < tab.index("<ProtocolsPanel") < tab.index("<QuotaLedgerPanel />")
    assert "useState(false)" in tab.split("function LocalCorePanel()")[1].split("function ")[0]  # diagAll по умолчанию ВЫКЛ


def test_providers_local_disk_scan_button_and_results_panel():
    i18n = _read("src/i18n.ts")
    for key in ("providers.scanBtn", "providers.scanTitle", "providers.scanServers", "providers.scanDirs"):
        assert i18n.count(f"'{key}':") == 2  # ru + en
    tab = _read("src/components/tabs/ProvidersTab.tsx")
    assert 'data-testid="providers-local-scan"' in tab and "runScan" in tab
    assert 'data-testid="providers-local-scan-results"' in tab and "scanBusy" in tab
    assert "/api/providers/local-scan" in tab
    routes = _read("api/routes_providers.py")
    assert "@router.get('/api/providers/local-scan')" in routes or '@router.get("/api/providers/local-scan")' in routes
    scanner = _read("core/providers/local_scan.py")
    assert "def scan_local_models" in scanner and "def diagnose" in scanner and "def probe_local_servers" in scanner


def test_tab_names_ru_stay_russian_regression_d14d4f8():
    i18n = _read("src/i18n.ts")
    assert "RU_TAB_NAMES" in i18n
    assert "ru['tab.' + id] = RU_TAB_NAMES[id] ?? name" in i18n  # ru не перезаписывается английским
    assert "ru['tab.' + id] = name;" not in i18n
    ru_block = i18n.split("const RU_TAB_NAMES")[1].split("};")[0]
    assert "providers: 'Провайдеры'" in ru_block and "tasks: 'Задачи'" in ru_block
    assert "project: 'Файлы'" in ru_block and "updates: 'Обновление'" in ru_block


def test_otp_exp_countdown_in_bell_popover_only():
    i18n = _read("src/i18n.ts")
    assert i18n.count("'otp.expLeft':") == 2  # ru + en
    popover = _read("src/components/layout/OtpRequestsPopover.tsx")
    assert "otp.expLeft" in popover and 'data-testid="otp-exp"' in popover and "setInterval" in popover
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert "otp-request-pr-" not in header and "requestOtp" not in header  # все OTP-действия — только в колокольчике
    routes = _read("api/routes_otp.py")
    assert '@router.post("/request")' not in routes


def test_update_check_poll_interval_reduced_3x():
    watch = _read("src/hooks/useVersionWatch.ts")
    assert "usePoll" in watch  # единый опрос через usePoll
    assert "updatesPollActiveSec" in watch and "updatesPollIdleSec" in watch  # 5с активная / 30с фон из настроек
    assert "setInterval" not in watch  # дубль убран


def test_update_version_compare_is_semver_not_string():
    pres = _read("src/components/tabs/updatePresentation.ts")
    assert "export function versionTuple" in pres and "export function compareVersions" in pres
    assert "compareVersions(v.cached_remote, v.installed) > 0" in pres  # апдейт только при remote > installed


def test_frontend_server_spa_fallback_serves_index_html_not_xml():
    srv = _read("frontend_server.py")
    assert "status_code == 404" in srv and 'media_type="text/html"' in srv and "index.html" in srv
    assert 'not path.startswith("api/")' in srv  # /api/* не перехватываем


def test_frontend_stale_shown_in_bell_not_as_separate_header_chip():
    i18n = _read("src/i18n.ts")
    assert i18n.count("'shell.frontendStale':") == 2  # ru + en
    for key in ("shell.rebuildFrontend", "shell.rebuiltOk", "shell.rebuildFailed"):
        assert i18n.count(f"'{key}':") == 2  # ru + en
    header = _read("src/components/layout/Header.tsx")
    assert 'data-testid="frontend-stale-chip"' not in header  # отдельный бейдж убран
    assert "frontendStale" in header and "onRebuildFrontend" in header  # прокинуто в колокольчик
    popover = _read("src/components/layout/OtpRequestsPopover.tsx")
    assert 'data-testid="bell-frontend-stale"' in popover and 'data-testid="bell-rebuild-frontend"' in popover
    assert "frontendStale" in popover
    app = _read("src/App.tsx")
    assert "versionWatch.frontendStale ? 1 : 0" in app  # stale-фронт учитывается в бейдже колокольчика
    watch = _read("src/hooks/useVersionWatch.ts")
    assert "frontendStale" in watch and "setFrontendStale" in watch and "doRebuildFrontend" in watch


def test_updates_master_shows_change_summary_and_frontend_stale_attention():
    i18n = _read("src/i18n.ts")
    for key in ("shell.attnFrontendStale", "shell.changeFiles", "shell.migrationFiles"):
        assert i18n.count(f"'{key}':") == 2  # ru + en
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert 'data-testid="updates-change-summary"' in header and "change_summary?.files" in header
    assert "attnFrontendStale" in header and "migration_files" in header


def test_updates_master_diff_risk_skip_ui():
    i18n = _read("src/i18n.ts")
    for key in ("shell.showDiff", "shell.hideDiff", "shell.riskHigh", "shell.riskMedium", "shell.riskLow",
                "shell.skipVersion", "shell.unskipVersion", "shell.skippedVersions"):
        assert i18n.count(f"'{key}':") == 2  # ru + en
    header = _read("src/components/updates/UpdateHeader.tsx")
    assert 'data-testid="updates-diff-toggle"' in header and 'data-testid="updates-diff-stat"' in header
    assert 'data-testid="updates-risk-badge"' in header
    assert 'data-testid="updates-skipped-note"' in header and 'data-testid="updates-unskip"' in header
    hdr = _read("src/components/layout/Header.tsx")
    assert 'data-testid="skip-remote-version"' in hdr and "onSkipVersion" in hdr
    prefs = _read("src/utils/prefs.ts")
    assert "getSkippedVersions" in prefs and "skipRemoteVersion" in prefs and "unskipRemoteVersion" in prefs
    watch = _read("src/hooks/useVersionWatch.ts")
    assert "skipped.includes(remote)" in watch


def test_updates_backend_diff_stat_and_restart_verify():
    mgr = _read("core/updater/manager.py")
    assert '"diff_stat"' in mgr and '"diff", "--stat"' in mgr
    wiz = _read("src/components/updates/useUpdateWizard.ts")
    assert "running_version" in wiz and "installed_version" in wiz  # автопроверка после рестарта до reload


def test_repeat_merge_of_already_merged_pr_is_friendly_noop_and_autoapply():
    mgr = _read("core/updater/manager.py")
    merge_block = mgr.split("def merge_pr(self, number):")[1]
    assert '"already_merged": True' in merge_block and "_merged_prs(limit=50)" in merge_block
    assert "pr_not_open" in merge_block  # настоящий 404 остаётся для несуществующего PR
    panel = _read("src/components/updates/UpdateMasterPanel.tsx")
    assert "res.note" in panel, "повторный merge PR — friendly noop с note из панели мастера"
    api = _read("src/services/api.ts")
    assert "already_merged?: boolean;" in api and "note?: string;" in api


def test_updates_wizard_poll_intervals_are_fast():
    wiz = _read("src/components/updates/useUpdateWizard.ts")
    assert "refreshOverview" in wiz  # overview только по событию (видимость + после run)
    assert "setTimeout(poll, 2000)" not in wiz  # 2с-цикл overview убран
    assert "setInterval(poll, 800)" in wiz and "setInterval(poll, 1200)" not in wiz  # progress
    assert "setTimeout(poll, 1000)" in wiz and "setTimeout(poll, 1500)" not in wiz  # restart
    mgr = _read("core/updater/manager.py")
    assert "def refresh_remote(self, min_interval=5.0):" in mgr


def test_updates_read_path_caching_wiring():
    routes = _read("api/routes_updates.py")
    panel_backend = _read("core/updater/manager.py")
    assert "ensure_versions_poller()" in routes
    assert "manager.ensure_versions_poller" not in routes, "poller — module-level функция, у UpdateManager этого метода нет (AttributeError → 500)"
    assert "/api/updates/events" in routes and "text/event-stream" in routes
    assert "_etag_matches" in routes and "if-none-match" in routes
    assert "def _etag_matches(" in panel_backend and "def _store_versions_snapshot(" in panel_backend
    assert "def ensure_versions_poller(" in panel_backend and "_VERSIONS_POLLER_IDLE_AFTER" in panel_backend
    assert "EventSource('/api/updates/events')" in _read("src/hooks/useVersionWatch.ts")
    assert "'If-None-Match'" in _read("src/services/api.ts")


def test_header_badges_pause_when_tab_hidden():
    # OtpBadge/PrivacyBadge: опрос 5с не должен работать в скрытой вкладке (как MicBadge).
    assert "document.hidden" in _read("src/components/layout/OtpBadge.tsx")
    assert "document.hidden" in _read("src/components/layout/PrivacyBadge.tsx")


def test_system_resources_no_subprocess_on_fast_path():
    # psutil fast-path первым: CPU/net/uptime без console-subprocess; VRAM-powershell под TTL-кэшем.
    src = _read("api/routes_system.py")
    assert "psutil.cpu_percent(interval=None)" in src
    assert "psutil.net_io_counters()" in src
    assert "psutil.boot_time()" in src
    assert "_VRAM_USED_TTL" in src


def test_app_has_no_global_1s_rerender_timer():
    # 1-секундный тик дуги прогресса живёт в UpdateAvailableToast (useNow), не в App:
    # ежесекундный setNow на уровне App перерисовывал всё дерево.
    app = _read("src/App.tsx")
    assert "useNow(1000)" in app and "setNow(Date.now()), 1000" not in app
    assert "UpdateAvailableToast" in app
    assert "function useNow" in _read("src/hooks/useNow.ts")
