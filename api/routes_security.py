# -*- coding: utf-8 -*-
"""Wave 14 (R-190): read-only аудит mutating API — результат scripts/api_write_audit.py.

GET /api/security/write-audit — read-only (без origin-guard, как все GET): {total, ok, allowlisted, missing, rows[]}.
"""
import os
import sys

from fastapi import APIRouter
from fastapi.responses import JSONResponse

router = APIRouter()

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(BASE, 'scripts') not in sys.path:
    sys.path.insert(0, os.path.join(BASE, 'scripts'))


@router.get('/api/security/write-audit')
def s_write_audit():
    """Read-only: аудит покрытия mutating роутов confirmation token (R-189 gate)."""
    try:
        import api_write_audit as a
        rows = a.audit()
        summary = {
            'total': len(rows),
            'ok': sum(1 for r in rows if r['status'] == 'ok'),
            'allowlisted': sum(1 for r in rows if r['status'] == 'allowlisted'),
            'missing': sum(1 for r in rows if r['status'] == 'missing'),
        }
        return JSONResponse({'success': True, 'audit': 'api_write_audit', **summary, 'rows': rows})
    except Exception as ex:
        return JSONResponse({'success': False, 'error': str(ex)}, status_code=503)
