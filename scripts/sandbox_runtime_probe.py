# -*- coding: utf-8 -*-
"""5.1 Stage 5: platform probe — реальная доступность OS-sandbox.

Печатает JSON: {status: PASS|UNAVAILABLE, platform, sandbox, detail, checked_at}.
НИКОГДА не врёт PASS: если sandbox недоступен — status=UNAVAILABLE, exit 0
(это не падение, а честный статус; CI-job отдельно решает, требовать ли PASS).

Запуск: python scripts/sandbox_runtime_probe.py [--require-pass]
  --require-pass: exit 1 если UNAVAILABLE (для release-профиля).
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def probe() -> dict:
    from core.sandbox import check_runtime
    rt = check_runtime()
    status = 'PASS' if rt.get('available') else 'UNAVAILABLE'
    return {
        'status': status,
        'platform': rt.get('platform'),
        'sandbox': rt.get('sandbox'),
        'available': bool(rt.get('available')),
        'detail': rt.get('detail'),
        'checked_at': rt.get('checked_at'),
    }


def main():
    require_pass = '--require-pass' in sys.argv
    result = probe()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if require_pass and result['status'] != 'PASS':
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
