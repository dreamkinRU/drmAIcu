# -*- coding: utf-8 -*-
"""5.1 Stage 6: единый источник плана волн/этапов (UI + API + docs сверяются с ним).

Статусы: done / doing / pending. Обновляется по мере прохождения этапов.
"""

WAVES = [
    {
        'wave': '5.0.0',
        'branch': 'vibe/5.0.0-architecture-9ab65e',
        'pr': 411,
        'stages': [
            {'id': 0, 'name': 'baseline', 'status': 'done'},
            {'id': 1, 'name': 'ci-governance', 'status': 'done'},
            {'id': 3, 'name': 'kernel', 'status': 'done'},
            {'id': 4, 'name': 'contracts', 'status': 'done'},
            {'id': 2, 'name': 'security', 'status': 'done'},   # в волне 5.1
            {'id': 5, 'name': 'platform-tests', 'status': 'done'},  # в волне 5.1
            {'id': 6, 'name': 'ui-phases', 'status': 'done'},   # WaveStatus (5.1) + RunMetrics header badge (5.2)
            {'id': 7, 'name': 'cutover-5.0.0', 'status': 'done'},  # RELEASE-5.0.0: version.py → 5.0.0, PR #411/#412/#413 merged
        ],
    },
    {
        'wave': '5.1',
        'branch': 'vibe/wave11-5ab65e',
        'pr': None,
        'stages': [
            {'id': 1, 'name': 'closeout-r181-r183', 'status': 'done'},   # R-184: код/тесты уже в main, journal DONE
            {'id': 2, 'name': 'agent-cancel-api', 'status': 'done'},      # R-185: POST /api/agents/cancel
            {'id': 3, 'name': 'cancel-run-ui', 'status': 'done'},         # R-186: GET /api/agents/run/active + кнопка ✕ в RunMetrics (шапка)
            {'id': 4, 'name': 'run-history-popover', 'status': 'done'},  # R-187: popover истории запусков в RunMetrics
            {'id': 5, 'name': 'waves-popover', 'status': 'done'},          # R-188: popover этапов в WaveStatus
            {'id': 6, 'name': 'write-audit-gate', 'status': 'done'},     # R-189: scripts/api_write_audit.py + allowlist ratchet + CI gate
            {'id': 7, 'name': 'write-audit-api', 'status': 'done'},        # R-190: GET /api/security/write-audit (read-only)
            {'id': 8, 'name': 'write-audit-ui', 'status': 'done'},         # R-191: панель аудита в SandboxTab (data-testid=write-audit-panel)
            {'id': 9, 'name': 'audit-detector-v2', 'status': 'done'},      # R-192: review_token/OTP/gateway в детекторе, allowlist 121→116
            {'id': 10, 'name': 'audit-missing-filter', 'status': 'done'},  # R-193: чекбокс «только без token» в write-audit-panel
            {'id': 11, 'name': 'patches-token-r194', 'status': 'done'},     # R-194: /api/patches/apply|delete|apply-all|rollback → single-use token + UI confirm
            {'id': 12, 'name': 'project-token-r195', 'status': 'done'},       # R-195: /api/project/delete|rollback|cleanup-v2/apply → token + UI confirm
            {'id': 13, 'name': 'system-restart-token-r196', 'status': 'done'}, # R-196: /api/system/restart → token + UI confirm
            {'id': 14, 'name': 'models-token-r197', 'status': 'done'},         # R-197: registry/remove + manager/cancel|delete → token + UI confirm
            {'id': 15, 'name': 'mcp-restart-token-r198', 'status': 'done'},    # R-198: /api/mcp/servers/{sid}/restart → token + UI confirm
            {'id': 16, 'name': 'skills-rollback-token-r199', 'status': 'done'}, # R-199: /api/skills/{name}/rollback → token + UI
            {'id': 17, 'name': 'voice-token-r200', 'status': 'done'},            # R-200: voice channel/reset + cloud-consent → token + UI
            {'id': 18, 'name': 'vibe-token-r201', 'status': 'done'},             # R-201: vibe runs/cancel + auto/kill → token + UI
            {'id': 19, 'name': 'updates-token-r202', 'status': 'done'},           # R-202: 12 деструктивных /api/updates/* → token + UI confirm (useUpdateWizard)
        ],
    },
]


def waves_status() -> dict:
    out = []
    for w in WAVES:
        stages = [dict(s) for s in w['stages']]
        done = sum(1 for s in stages if s['status'] == 'done')
        out.append({
            'wave': w['wave'],
            'branch': w['branch'],
            'pr': w['pr'],
            'stages': stages,
            'progress': {'done': done, 'total': len(stages)},
        })
    return {'waves': out}
