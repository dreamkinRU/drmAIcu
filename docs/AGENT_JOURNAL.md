# AGENT_JOURNAL — журнал кейсов агента (append-only)

Новые записи — только вниз, ничего не затирать и не редактировать задним числом (как `docs/ROADMAP_JOURNAL.md`).
Краткие правила из кейсов попадают также в `docs/AGENT_NOTES.md` (always-on, профиль `minimal`).

## Формат записи

```
| дата | кейс | симптом | реальная причина | фикс | файлы |
```

---

| 2026-12-07 | Аудит `POST /api/updates/merge-pr (404)` | AUDIT-лог guard пройден + `API request failed: POST updates/merge-pr (404)` в прокси; казалось, что роута нет | Роут зарегистрирован (`api/routes_updates.py:129` → `ALL_ROUTERS` → `main.py:38`); 404 — семантический ответ хендлера `UpdateError(..., "pr_not_open", 404)` в `core/updater/manager.py:1454`: PR нет в `_open_prs(force=True)` (закрыт/недоступен gh → пустой список, т.к. `_open_prs` never raises) | В UI показывать `code` из тела ответа и отдельный текст для сетевой ошибки (`mergePr` → `null`): PR #363, `src/components/updates/UpdateMasterPanel.tsx`, `UpdateHeader.tsx`, `src/App.tsx`, `src/i18n.ts` (`shell.mergeNoResponse`) | `api/routes_updates.py`, `core/updater/manager.py`, `frontend_server.py:122`, `src/services/api.ts` |
| 2026-12-07 | Процесс-ловушки при работе с файлами | search_replace «old_str not found» на «очевидной» строке; `gh pr create` дважды падал с «no such file» | В tsx лежат literal-эскейпы (`\u2717`), а не литералы; `/tmp` не персистит между вызовами bash | Перед правкой смотреть байты (`cat -A`); все файловые заготовки + команда — в одном вызове; grep-инструменту задавать `max_matches` явно | `src/components/updates/UpdateMasterPanel.tsx` |
