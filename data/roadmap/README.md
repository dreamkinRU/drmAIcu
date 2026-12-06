# data/roadmap — машинный журнал roadmap (P0, план W1/W2)

В git лежат только этот README. Runtime-файлы — НЕ коммитятся (см. `.gitignore`):

- `journal.jsonl` — append-only JSONL-журнал (release/lane/decision/note), см. `core/roadmap_journal.py`;
- `config.json` — runtime-конфиг `{schema_version, journal_source: "md"|"jsonl", shadow}`, defaults в коде (`DEFAULT_CONFIG`).

P0: модуль существует, но runtime его не читает (journal_source="md" по умолчанию).
P2: dual-write (релизы пишутся в оба источника при shadow=true). P4: cutover —
в этом runtime-конфиге `journal_source: "jsonl"`, `shadow: false`; §13 в
ROADMAP_CONSOLIDATED.md заморожена, рендер — `docs/ROADMAP_JOURNAL.md`
(`scripts/render_roadmap_journal.py`).
