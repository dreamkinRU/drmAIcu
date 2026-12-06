# ADR-17 — Разрешение content-конфликтов при merge PR (auto vs ручной выбор)

- **Статус:** PROPOSED
- **Дата:** 2026-12-06
- **Контекст-триггер:** PR #358 (`vibe/update-master-skins-299396`) vs main после влития PR #366 — content-конфликт в `src/components/updates/UpdateMasterPanel.tsx` (обе ветки переписали блок PR-rows); авто-ребейз (`auto-rebase.yml`, `_rebase_pr_onto_main`) не справился, потребовалось ручное слияние.
- **Связанные:** ADR-15 (append-only документов), ADR-03 (Update Manager, single-writer main), `core/updater/manager.py` (`merge_pr`, `_rebase_pr_onto_main`), `.github/workflows/auto-rebase.yml`.

## 1. Проблема

При push в main каждый открытый PR «отстаёт» от main. Большую часть таких случаев закрывает автоматика (ребейз ветки на свежий main). Но когда две ветки правят **одни и те же строки одной и той же сущности** (компонент, функция, эндпоинт, testid), git не может выбрать сторону — и merge падает с `merge_conflict`. Возникает вопрос: кто принимает решение и можно ли автоматизировать выбор варианта?

## 2. Классификация конфликтов и уровень автоматизации

| Класс | Признак | Уровень | Пример из проекта |
|---|---|---|---|
| C0. Дрейф ветки | PR создан от старого main, пересечений по содержимому нет | **Авто**: `auto-rebase.yml` (push в main / synchronize PR) + `_rebase_pr_onto_main` в бэкенде | любой PR после merge в main |
| C1. Независимые правки в одном файле | разные функции/поля/ключи; git merge/rebase объединяет сам | **Авто + валидация**: `tsc --noEmit`, pytest, CI «PR anchor audit» (`scripts/check_pr_anchors.py`, `tests/test_shell_layout_ui.py`) | union ключей в `src/i18n.ts`, union полей в `src/types/index.ts` |
| C2. Одна сущность, разная семантика | один и тот же компонент/эндпоинт/testid изменён обеими сторонами по-разному | **Ручное решение владельца** (см. §4), автоматика только готовит варианты и контекст | PR #358 vs #366: `pourPr` в #358 ходил в мёртвый `/api/updates/merge`, в #366 — в `/api/updates/merge-pr` с `force` |

## 3. Источники «решений из других чатов» (что подкладывать в контекст конфликта)

Автоматика/агент при C2 собирает контекст автоматически:

1. **ADR-реестр** — `docs/ROADMAP_CONSOLIDATED.md` §2 (ADR-01..17) и файлы `docs/ADR/*.md`.
2. **Журнал решений** — append-only `data/roadmap/journal.jsonl` (типы `release/lane/decision/note`, см. `core/roadmap_journal.py`), рендер `docs/ROADMAP_JOURNAL.md`.
3. **CHANGELOG.md** + commit messages + PR descriptions (`gh pr list --json`) — «что и зачем вливалось».
4. **История по конфликтным файлам** — `git log --oneline -- <file>` обеих сторон.
5. **Открытые PR с пересечением по файлам** — чтобы не плодить параллельные ветки на одну сущность.

## 4. Решение (decision)

1. **main — single-writer и source of truth.** При C2 за основу всегда берётся сторона main (текущий контракт), а изменения PR адаптируются под него. В кейсе #358/#366: структура PR #358 + force-логика из main (#366), потому что #366 изменил контракт API (`{number, force}` → `merge_pr(number, force)`).
2. **Автоматике — C0 и C1.** C0 закрывает авто-ребейз; C1 — merge + обязательные гейты (typecheck, тесты, anchor audit). Никакого ручного участия.
3. **Владельцу — только C2**, и обязательно вreich escalation входят: список конфликтных файлов/hunks, конфликтные символы (компоненты, testid, эндпоинты), извлечённый контекст по §3, и готовые варианты резолва: `ours` (main) / `theirs` (PR) / `adapted` (main + адаптация PR под контракт main).
4. **Эскалация обязательна**, если конфликт затрагивает: один testid/эндпоинт с разной семантикой, публичный контракт (`api/routes_*.py`, `src/types/`, `src/services/api.ts`), или gate/security-слой (merge_gate, OTP, origin-guard в `merge_pr`/`push_main`).
5. **Решение фиксируется** append-only записью `decision` в `data/roadmap/journal.jsonl` (+ при необходимости строка ADR), чтобы следующие агенты видели: этот конфликт уже решён, и как.

## 5. Ручное редактирование — окно в стиле GitHub (спецификация UI)

При C2 в «Мастере обновлений» открывается **модальное окно «Разрешение конфликта PR #N»**, повторяющее интерфейс GitHub Web Editor (вкладка Files changed → Resolve conflicts):

- **Левая панель — список файлов:** все конфликтные файлы PR, у каждого badge `N conflicts` и статус (resolved / unresolved, зелёная галочка после Mark as resolved).
- **Основная панель — diff файла:** построчный diff с подсветкой; конфликтные hunks показаны с маркерами `<<<<<<<` / `=======` / `>>>>>>>` (красный/зелёный фон как у GitHub), остальные hunks — свернуты.
- **Внутри каждого конфликтного hunk — выбор варианта (radio), как у GitHub:**
  - `Accept current change` (main / «ours») — оставить сторону main;
  - `Accept incoming change` (PR / «theirs») — взять сторону PR;
  - `Both changes` / ручное редактирование в inline-редакторе — объединить вручную (основной путь для C2, например «структура #358 + force-кнопка #366»).
- **Кнопка `Mark as resolved`** под diff — активна, когда в файле не осталось неразрешённых hunks; файл получает галочку в списке.
- **Нижняя панель — коммит резолюции (выбор варианта коммита), как у GitHub:**
  - поле commit message с дефолтом `Merge branch 'main' into vibe/<pr-branch>` / `Resolve conflict in <file> (ADR-17)`;
  - radio выбора коммита: `Commit directly to the PR branch` (force-push в ветку PR, как делает `auto-rebase.yml`) либо `Create a merge commit on main` (запрещено — main single-writer, ADR-03);
  - primary-кнопка `Commit resolution` / `Resolve conflicts`.
- **После коммита:** rebased PR-ветка уходит в GitHub, CI перезапускается, и в панели снова доступны «Залить» / «Залить без проверок».
- **Валидация перед Commit resolution:** typecheck + pytest + anchor audit должны пройти локально, иначе кнопка заблокирована с подсказкой (гейт как в C1).

## 6. Последствия

- + Закрывается класс C2 «ручной работы вслепую»: владелец видит diff, варианты и контекст решений, а не просто «conflict — manual».
- + Единый UI-паттерн с GitHub снижает когнитивную нагрузку.
- − Новый UI-компонент (модальное окно резолва) и бэкенд-ручка (приём резолюшна, rebase+force-push ветки PR) — отдельная задача; до реализации действует ручной флоу (worktree rebase + резолв + `push --force-with-lease`), как в кейсе PR #358.
