---
name: ui-contracts
version: 1.0.0
description: Контракты UI vs тесты: весь видимый текст — через i18n-ключи, ключевые элементы — со стабильным data-testid, UI-гейты assert'ят только контракты (ключи/testid/инварианты), а не prose. Версии — только через scripts/sync_version.py. Принято 03.12.2026 после серии ручных правок мастера обновлений.
author: drmAIcu
capabilities: [agent.context.read]
gate:
  - scope: [src/**/*.tsx]
    checks: [i18n-only, testid-on-interactive, version-sync]
    ci: frontend
---

# ui-contracts

Зафиксированные правила, чтобы правки интерфейса не ломали CI «100500 раз подряд».

## 1. Текст UI — только через i18n

- Весь user-facing текст в `.tsx` — только через `t('key')` из `src/i18n.ts`. Хардкод русских строк в JSX запрещён (был в ProvidersTab/UpdateHeader — вычищен).
- Смена формулировки = правка в `i18n.ts`, компоненты и тесты не трогаются.

## 2. Стабильные якоря для гейтов

- Ключевые интерактивные элементы (кнопки действий, панели, индикаторы) получают `data-testid=" kebab-name "`.
- UI-гейты (тесты, читающие `.tsx` как текст) assert'ят ТОЛЬКО: i18n-ключи (`t('shell.xxx')`), `data-testid`, структурные инварианты (нет дублей, нет progressbar-полоски, порядок колонок). Никогда — текст надписей.

## 3. Дисциплина PR

- Любая преднамеренная смена UI-поведения обновляет соответствующие гейты В ТОМ ЖЕ PR. Fail-closed гейты — это защита от регрессий, а не помеха: если гейт упал от вашей правки — вы изменили поведение намеренно, обновите гейт.
- Запрещено «чинить» упавший гейт ослаблением assert'а без обсуждения.

## 4. Версии — только скриптом

- Bump версии выполняется ТОЛЬКО через `scripts/sync_version.py <x.y.z>`: он обновляет `version.py`, `package.json`, `package-lock.json`, бейджи в шапках 5 доков (README, ARCHITECTURE, USER_GUIDE, NEW_FEATURES, HANDOFF) и добавляет append-only строку `RELEASE-<ver>` в `docs/ROADMAP_CONSOLIDATED.md` §13.
- Автоинкремент: `patch = BASE_PATCH + git rev-list --count BASE_SHA..HEAD` (релизные файлы исключены из счёта), логика в `core/updater/versioning.py`. Хук — в merge-pr пайплайне панели (bump-коммит между merge и push, fail-safe) + `python scripts/sync_version.py --auto` для ручного/CI запуска.
- Руками бейджи в доках не трогаем. Гейт R-175 (`test_docs_version_sync.py`) и R-180 (`test_dod_audit.py`) только валидируют результат.

## 5. Патчи ≠ тесты

- Система патчей (patch engine / merge-pr) — механизм доставки и отката изменений. Тесты — механизм отличия намеренного изменения от регрессии.
- Автогенерация тестов из патчей запрещена: даёт иллюзию покрытия.

## 6. Отложено (решения приняты, реализация позже)

- Server-driven UI для мастера обновлений (бэкенд описывает панель, фронт — тонкий рендерер): уберёт UI-гейты мастера совсем. Статус: отложено, one-button flow (⬇ → incoming → merge-pr → rebuild → restart) текущий устраивает.
- Компонентные тесты (vitest/testing-library): требуют новый dev-dependency — не добавляем без явного разрешения. Сейчас — stdlib (`node --test`, python string-gates по контрактам).
