# -*- coding: utf-8 -*-
"""5.0.0 Stage 1: workflow/ruleset drift audit.

Сверяет имена джобов во всех .github/workflows/*.yml с ожидаемым списком
EXPECTED_JOBS (должен совпадать с required status checks в GitHub ruleset).
Выход 1 при дрейфе — PR не должен мержиться, пока имена не синхронизированы.

Запуск: python scripts/ci_ruleset_drift_audit.py [--check]
"""
import glob
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Имена джобов CI, которые обязаны существовать (required checks со стороны ruleset).
EXPECTED_JOBS = {
    'CI': [
        'Change scope (CI-03 path-filter)',
        'Version sync (sync_version --check)',
        'Sandbox runtime probe (platform status)',
        'Patch engine (pytest)',
        'Integration (pytest)',
        'E2E regression pack (R-174)',
        'Frontend',
        'Main health',
    ],
}

_JOB_RE = re.compile(r'^  ([a-zA-Z0-9_-]+):\s*$')
_NAME_RE = re.compile(r'^    name:\s*(.+?)\s*$')


def workflow_jobs(path):
    """Возвращает {job_key: job_name} для одного workflow-файла."""
    jobs = {}
    current = None
    in_jobs = False
    with open(path, encoding='utf-8') as fh:
        for line in fh:
            if line.startswith('jobs:'):
                in_jobs = True
                continue
            if in_jobs and line.strip() and not line.startswith(' '):
                in_jobs = False
                continue
            if not in_jobs:
                continue
            m = _JOB_RE.match(line)
            if m:
                current = m.group(1)
                jobs[current] = current
                continue
            if current:
                n = _NAME_RE.match(line)
                if n:
                    jobs[current] = n.group(1)
    return jobs


def audit(root=ROOT):
    """-> (ok: bool, missing: list[str], report: list[str])"""
    report = []
    missing = []
    for wf in sorted(glob.glob(os.path.join(root, '.github', 'workflows', '*.yml'))):
        wf_name = os.path.splitext(os.path.basename(wf))[0].upper()
        if wf_name == 'CI':
            wf_name = 'CI'
        jobs = workflow_jobs(wf)
        names = list(jobs.values())
        report.append('%s: %d jobs' % (os.path.basename(wf), len(jobs)))
        for expected in EXPECTED_JOBS.get(wf_name, []):
            # matrix-джобы содержат ${{ matrix... }} в name
            found = any(expected in n or n.split('—')[0].strip().startswith(expected.split('—')[0].strip())
                        for n in names)
            if not found:
                missing.append('%s: %s' % (wf_name, expected))
                report.append('  MISSING: %s' % expected)
            else:
                report.append('  ok: %s' % expected)
    return (not missing), missing, report


def main():
    check = '--check' in sys.argv
    ok, missing, report = audit()
    for line in report:
        print(line)
    if missing:
        print('DRIFT: %d missing required jobs' % len(missing))
        return 1
    print('OK: all required CI jobs present')
    return 0 if check else 0


if __name__ == '__main__':
    sys.exit(main())
