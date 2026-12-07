#!/usr/bin/env python3
"""PR anchor audit: ловит «потерянные детали» при мерже (#337).

Сканирует diff PR (base...head) и проверяет: удалённые строки с data-testid="..."
или t('...')/i18n-ключами не должны исчезать из файла совсем — если якорь удалён
и больше нигде в новом файле не встречается, это регрессия (exit 1).

Запуск: python scripts/check_pr_anchors.py [base_ref] (по умолчанию origin/main).
В CI — отдельная джоба, падение = упавший чек.
"""
import re
import subprocess
import sys

_i18n = ""

# Intentional removals: якоря, которые осознанно переехали (с комментарием в PR).
ALLOWED_REMOVALS = {
    'data-testid="updates-merged-prs"',  # перенесено в мастер обновлений (um-card-merged), PR #358
}

TESTID_RE = re.compile(r'data-testid="([^"]+)"')
TKEY_RE = re.compile(r"\bt\('([^']+)'\)")


def _git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, timeout=60).stdout


def main():
    base = sys.argv[1] if len(sys.argv) > 1 else "origin/main"
    global _i18n
    try:
        with open("src/i18n.ts", encoding="utf-8") as fh:
            _i18n = fh.read()
    except OSError:
        _i18n = ""
    diff = _git("diff", "--unified=0", f"{base}...HEAD")
    removed_by_file = {}
    current = None
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            current = line[6:]
        elif line.startswith("--- a/"):
            current = line[6:]
        elif line.startswith("-") and not line.startswith("---"):
            removed_by_file.setdefault(current, []).append(line[1:])
    problems = []
    for path, lines in removed_by_file.items():
        if not path or not (path.endswith(".tsx") or path.endswith(".ts")):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                new_content = fh.read()
        except OSError:
            new_content = ""
        for ln in lines:
            for m in TESTID_RE.finditer(ln):
                anchor = m.group(1)
                # якорь может переехать в переменную: data-testid={testId} со строковым литералом id
                if f'data-testid="{anchor}"' not in new_content and f"'{anchor}'" not in new_content and f'"{anchor}"' not in new_content:
                    problems.append(f"{path}: удалён data-testid=\"{anchor}\"")
            for m in TKEY_RE.finditer(ln):
                key = m.group(1)
                # i18n-ключ должен оставаться объявленным в i18n.ts (переименование допустимо)
                if f"'{key}'" not in new_content and f'"{key}"' not in new_content and f"'{key}'" not in _i18n:
                    problems.append(f"{path}: удалён i18n-ключ '{key}'")
    problems = [p for p in problems if not any(a in p for a in ALLOWED_REMOVALS)]
    if problems:
        print("PR anchor audit: потерянные якоря:")
        for p in sorted(set(problems)):
            print(" -", p)
        return 1
    print("PR anchor audit: OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
