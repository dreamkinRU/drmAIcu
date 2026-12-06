# data/roadmap — машинный журнал roadmap (P0, план W1/W2)

В git лежат только этот README. Runtime-файлы — НЕ коммитятся (см. `.gitignore`):

- `journal.jsonl` — append-only JSONL-журнал (release/lane/decision/note), см. `core/roadmap_journal.py`;
- `config.json` — runtime-конфиг `{schema_version, journal_source: "md"|"jsonl", shadow}`, defaults в коде (`DEFAULT_CONFIG`).

P0: модуль существует, но runtime его не читает (journal_source="md" по умолчанию).
Dual-write подключается на P2, cutover на "jsonl" — на P4.
