# -*- coding: utf-8 -*-
"""Гейт синтаксиса src/types/index.ts: баланс скобок {} [] () после зачистки
строк/шаблонов/комментариев. Ловит регрессию вида «lane51/lane57 забыли }»
(interface не закрыт) до запуска tsc — дёшево и без node."""
import io
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / 'src' / 'types' / 'index.ts'


def _strip_noise(src: str) -> str:
    out = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ''
        if ch == '/' and nxt == '/':
            j = src.find('\n', i)
            i = n if j == -1 else j
        elif ch == '/' and nxt == '*':
            j = src.find('*/', i + 2)
            i = n if j == -1 else j + 2
        elif ch in ('"', "'", '`'):
            quote = ch
            i += 1
            while i < n:
                if src[i] == '\\':
                    i += 2
                    continue
                if src[i] == quote:
                    i += 1
                    break
                i += 1
        else:
            out.append(ch)
            i += 1
    return ''.join(out)


def _balance(src: str):
    stack = []
    pairs = {')': '(', ']': '[', '}': '{'}
    line = 1
    for ch in src:
        if ch == '\n':
            line += 1
        elif ch in '([{':
            stack.append((ch, line))
        elif ch in ')]}':
            if not stack or stack[-1][0] != pairs[ch]:
                return f'несоответствие {ch!r} на строке {line}'
            stack.pop()
    if stack:
        ch, ln = stack[-1]
        return f'не закрыта {ch!r} (открыта на строке {ln})'
    return None


def test_types_index_ts_braces_balanced():
    src = io.open(TARGET, encoding='utf-8', newline='').read()
    problem = _balance(_strip_noise(src))
    assert problem is None, f'types/index.ts: {problem}'


def test_gate_catches_unclosed_interface(tmp_path):
    broken = tmp_path / 'broken.ts'
    broken.write_text("export interface X {\n  a?: string;\n", encoding='utf-8')
    problem = _balance(_strip_noise(io.open(broken, encoding='utf-8').read()))
    assert problem is not None and 'не закрыта' in problem


def test_gate_strips_comments_and_strings(tmp_path):
    tricky = tmp_path / 'tricky.ts'
    tricky.write_text(
        "// } в комментарии\n"
        "/* } тоже */\n"
        "export interface Y {\n"
        "  s: string; // '{'\n"
        "  t: `шаблон } ${'{'}`;\n"
        "}\n",
        encoding='utf-8',
    )
    assert _balance(_strip_noise(io.open(tricky, encoding='utf-8').read())) is None
