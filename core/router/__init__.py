# -*- coding: utf-8 -*-
"""core.router — роутер моделей drmAIcu (Phase C, lane4, §5.2 ROADMAP_CONSOLIDATED).

Lane4 ROUTER (issue #108, R-050/R-051) владеет `matrix.py` (capability matrix,
`lookup(task) -> {"model", "provider", "reason", "latency_ms"}` +
`record_result(task, model, ok, latency_ms, tokens)`) и `quota.py`
(`remaining(provider) -> {...}`, `consume(provider, tokens, cost_usd)`), а также
валидациями в этом `__init__.py`. Эта lane (FAILOVER, issue #109, R-052/R-053)
пишет ПОВЕРХ их контрактов: `failover.py` / `triggers.py` импортируют matrix/quota
лениво и опционально (try/except), чтобы ветка работала и до мерджа параллельной lane.

Здесь только пути runtime-хранилища (data/router/**), как в core/voice/__init__.py.
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ROUTER_DIR = os.path.join(BASE, 'data', 'router')
CONFIG_PATH = os.path.join(ROUTER_DIR, 'config.json')
CONSENT_PATH = os.path.join(ROUTER_DIR, 'consent.json')
JOURNAL_PATH = os.path.join(ROUTER_DIR, 'journal.jsonl')
CATALOG_PATH = os.path.join(ROUTER_DIR, 'providers.json')
KEYS_DIR = os.path.join(ROUTER_DIR, 'keys')
