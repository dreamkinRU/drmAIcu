# -*- coding: utf-8 -*-
"""CI shard matrix: взвешенное разбиение tests/test_*.py по 4 шардам.

Зачем: раньше каждый шард гонял `pytest tests --splits 4 --group N` и потому
платил за полный collection всего tests/ (~1900 тестов импортировались в каждой
из 4 джоб). Теперь change-scope один раз вычисляет списки файлов, а шард
запускает только свои: `python -m pytest <files> -v`.

Взвешивание — по числу `def test_` в файле, greedy bin-packing в SHARDS корзин.
Вывод: одна строка `engine_matrix={...json...}` для $GITHUB_OUTPUT.
"""
import glob
import json
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SHARDS = 4  # 162 файла / ~1947 тестов: 4 шарда (~490 тестов) — каждый шард платит setup+pip overhead, 10 шардов избыточны


def shard_files(root=ROOT, shards=SHARDS):
    files = sorted(glob.glob(os.path.join(root, "tests", "test_*.py")))
    rel = [os.path.relpath(f, root).replace(os.sep, "/") for f in files]
    weights = {}
    for f, r in zip(files, rel):
        with open(f, encoding="utf-8", errors="replace") as fh:
            weights[r] = len(re.findall(r"def test_", fh.read()))
    groups = [[] for _ in range(shards)]
    loads = [0] * shards
    for r in sorted(rel, key=lambda r: -weights[r]):
        i = loads.index(min(loads))
        groups[i].append(r)
        loads[i] += weights[r]
    return groups, loads


def main():
    groups, _loads = shard_files()
    matrix = {
        "os": ["windows-latest"],
        "shard": list(range(1, SHARDS + 1)),
        "files": [" ".join(g) for g in groups],
    }
    print("engine_matrix=" + json.dumps(matrix))
    print("shard_total=%d" % SHARDS)


if __name__ == "__main__":
    main()
