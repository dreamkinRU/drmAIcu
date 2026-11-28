# Storage Contract drmAIcu v1.0

**Статус:** нормативный контракт для новых и изменяемых persistence-компонентов. Наличие этого документа само по себе не означает, что все legacy-файлы уже мигрированы.

## 1. Цели

- Не превращать повреждённое или недоступное хранилище в пустое состояние.
- Не подтверждать успешную запись до завершения атомарной замены и flush данных.
- Сохранять совместимость с legacy-форматами через явные миграции.
- Делать сбой, деградацию и необходимость восстановления видимыми для UI и диагностики.
- Не смешивать секреты с журналами, экспортами и обычными диагностическими ответами.

## 2. Контракт JSON-хранилища

Каждый новый JSON-документ состояния обязан иметь schema_version и валидируемую корневую структуру. Для уже существующих файлов без версии применяется legacy reader; добавление версии выполняется миграцией, а не молчаливой перезаписью при чтении.

Запись выполняется по схеме: сериализация в соседний временный файл → flush → fsync → os.replace. Временный файл удаляется только после безопасного определения, что он не является частью незавершённой операции. Для важных данных ошибка записи должна возвращаться вызывающему коду и отражаться как persist_error.

## 3. Контракт транзакций

- Одна запись файла может быть атомарно заменена через os.replace на поддерживаемой файловой системе.
- Набор нескольких файлов не является атомарным для внешних читателей без дополнительного поколения/manifest pointer.
- Multi-file операции обязаны иметь durable journal до первой целевой записи, идентификатор операции, список целей, исходные контрольные суммы, сведения о восстановлении и явный commit marker.
- После аварии recovery выполняется до новых операций записи (recovery barrier).
- Повреждённый, неизвестный или недоступный journal означает RECOVERY_REQUIRED; автоматическое удаление и старт «с чистого листа» запрещены.
- Частичное восстановление остаётся заблокированным и требует диагностики; нельзя выдавать его за успех.

## 4. Конкурентный доступ

In-process lock защищает только потоки одного процесса. Для межпроцессной координации используется advisory lock с понятным scope и timeout. Внешние приложения не обязаны соблюдать advisory lock; поэтому критические операции дополнительно проверяют version/snapshot до и после commit. Для данных, которые должны быть изолированы от произвольных внешних writers, требуется отдельный storage protocol или OS-level locking.

Lock registry должен иметь ограниченный жизненный цикл и не удерживать бесконечно ключи завершённых ресурсов. Нельзя удалять активный lock без синхронизации с ожидающими потоками.

## 5. Ошибки и деградация

Persistence API различает как минимум состояния OK, UNAVAILABLE, CORRUPT, RECOVERY_REQUIRED и WRITE_FAILED. UNAVAILABLE и CORRUPT не трактуются как пустое хранилище. Деградированное состояние может продолжать обслуживать чтение из памяти только при явной диагностике и без заявления, что данные сохранены на диск.

## 6. Секреты и журналы

Секреты хранятся отдельно от обычных настроек и activity logs. В логах допустимы только имена ключей и факт операции; значения, bearer tokens, URL userinfo и credential query parameters должны редактироваться до записи и до выдачи наружу.

## 7. Миграции и обратная совместимость

Миграция обязана:
1. Проверить исходную схему и версию.
2. Создать резервную копию или recovery snapshot.
3. Преобразовать данные во временный файл.
4. Проверить результат новой схемой.
5. Заменить исходный файл атомарно.
6. Сохранить диагностический след и не удалять исходник при ошибке.

Неизвестная будущая schema_version означает отказ от записи, а не downgrade.

## 8. Текущая карта и миграционный долг

| Хранилище | Текущий владелец | Требование контракта / статус |
|---|---|---|
| patch_manifest.json | patch_engine.py | Валидация структуры и блокировка повреждённого манифеста уже реализованы; schema version — отдельная миграция |
| patch_journal.json | patch_engine.py | Durable journal, recovery barrier и fail-closed поведение при повреждении реализуются в hardening PR |
| data/plugins/registry.json | core/plugins/registry.py | Atomic persistence и memory degradation; schema version / миграции — долг |
| data/plugins/permissions.json | core/plugins/permissions.py | Legacy JSON persistence; требуется отдельная миграция |
| data/plugins/confirmations.json | core/plugins/confirmations.py | TTL/single-use semantics; schema version / recovery contract — долг |
| data/plugins/state/ | Settings / plugin state | Отдельные файлы; единая схема миграций — долг |
| data/plugins/secrets/ | core/plugins/secrets.py | Изолированное хранение; schema version и backup policy не должны раскрывать значения |
| data/plugins/activity/*.jsonl | core/plugins/events.py | Append-only журнал; ротация/повреждённая последняя запись требуют отдельной политики |
| settings.json, provider config, project history | main.py и сервисы | Legacy persistence; постепенно перевести на общий контракт без массового переписывания |

### 8.1 Инвентаризация всех хранилищ проекта (Lane C, R-012/R-013 — DONE)

Полный реестр persistence-целей drmAIcu: владелец, формат, защита записи. Новые/проектные файлы — envelope `{owner, schema_version, data}` (см. `guards.storage_envelope`), запись только через `guards.atomic_write_json` (tmp O_EXCL|O_NOFOLLOW → fsync → os.replace → fsync dir), чтение fail-closed через `guards.load_json_storage` (unknown schema_version → UNKNOWN_SCHEMA, файл не тронут, no downgrade; `guards.storage_write_guard` блокирует перезапись такого файла).

| Хранилище | Владелец (owner) | Формат / защита | Статус |
|---|---|---|---|
| .project-important.json | api/routes_project.py (`owner: "project"`) | envelope schema_version=1, atomic replace, fail closed on unknown schema | DONE (Lane C) |
| .project-history.json | api/routes_project.py (`owner: "project"`) | envelope schema_version=1, atomic replace, MAX_HISTORY=50, fail closed | DONE (Lane C) |
| project_archive/ | api/routes_project.py | каталог архивов; restore при конфликте — backup существующего target (`restore_conflict` в history), symlink/reparse отклоняются | DONE (Lane C) |
| backups/ | patch_engine.py (`backup()`) | O_EXCL backup .bak, sha в journal | DONE (hardening PR) |
| patch/ + patch_manifest.json | patch_engine.py | multi-file snapshot, durable journal, fail closed | DONE (hardening PR) |
| patch_journal.json | patch_engine.py | recovery barrier, RECOVERY_REQUIRED | DONE (hardening PR) |
| settings.json | api/shared.py (`load_cfg`) | legacy JSON, без schema_version — принимается legacy-reader, запись при миграции добавляет версию | legacy, миграция при записи |
| agents.json | agent_engine.py | legacy JSON | legacy |
| restart.flag | main.py / api/routes_system.py | флаг-файл перезапуска | legacy |
| data/plugins/registry.json | core/plugins/registry.py | atomic + persist_error в health/data_warnings | DONE (v3.17.0) |
| data/plugins/permissions.json, confirmations.json | core/plugins/ | legacy + TTL/single-use | в работе по PLUG-01 |
| data/plugins/state/ (incl. repos last_sync) | core/plugins/ | per-plugin state, atomic | DONE (v3.17.0) |
| data/plugins/secrets/ | core/plugins/secrets.py | только OS credential store (Windows Credential Manager / keyring); значения не попадают в логи/ответы (redaction) | DONE (v3.17.0) |
| data/plugins/activity/*.jsonl | core/plugins/events.py | append-only journal, ротация | DONE (v3.17.0) |

FILE-01 (безопасность файлов): symlink/reparse point никогда не auto-delete (категория `link`, action `keep`), не архивируются/не удаляются через API, не используются как target atomic-записи; restore при конфликте создаёт backup вместо перезаписи «в лоб».

## 9. Тестовые требования

Каждый изменяемый storage-компонент получает fault-injection tests для: обрыва до temp write, обрыва после fsync, ошибки replace, повреждённого JSON, неизвестной версии, недоступного файла, параллельной записи и восстановления после незавершённой транзакции.

Проверка должна подтверждать не только итоговый файл, но и статус/диагностику, отсутствие ложного успеха и сохранность исходных данных.
