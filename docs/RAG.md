# RAG — локальный поиск по документации проекта (R-115)

**Lane31 RAG-DOCS (§9.1, R-115/ECOS-02, issue #161, волна 6).** Локальный RAG-индекс по всем `*.md` корня проекта и `docs/` — та же выборка, что `GET /api/docs/list` (R-168): поиск по смыслу запроса возвращает top-k фрагментов документов с путями и скором.

**Local-first (ADR-09):** embeddings считаются только локальной моделью на локальном сервере (Ollama `POST /api/embed`, legacy fallback `/api/embeddings`), внешних/cloud вызовов нет. Если локальный сервер offline — API отвечает `503 embeddings_unavailable`, без fallback в облако.

## Состав

- Источник документов: `*.md` в корне + `docs/*.md` (только `guards.is_doc_rel`; чтение с realpath-ограничением корнем, symlink наружу не читается) — `core/rag/index.py: iter_doc_names/read_doc`.
- Чанкинг: абзацы и заголовки склеиваются до `MAX_CHARS=1200` символов, длинные абзацы режутся с `OVERLAP=180` — `core/rag/index.py: chunk_text`.
- Embeddings: модель выбирается лениво (HTTP только внутри `embed()`): `rag_embed_model` из `settings.json` → model registry (`core/model_registry`, kind=local, purpose/capability или имя содержит `embed`, минимальный `size_gb`) → probe `GET {ollama_url}/api/tags` → default `nomic-embed-text`. Клиент — `core/rag/embed.py: Embedder` (векторы L2-нормированы, cosine = dot).
- Индекс: `data/rag/index.json` — **gitignored** (см. `.gitignore`: `data/rag/`), STORAGE_CONTRACT §8.1 envelope (`owner: core/rag`, `schema_version: 1`, `atomic_write_json`, fail closed на unknown schema). Формат: `meta` (model/dim/docs/chunks/updated_at) + `chunks: [{id, doc, idx, doc_sha, text, vector}]`.
- Reindex **идемпотентен**: документ с неизменным sha256 переиспользует старые векторы (`reused`), изменённый пересчитывается, удалённый выпадает (`removed_docs`); `force=true` пересчитывает всё.

## API (роутер `api/routes_rag.py`, append в `api/__init__.py: ALL_ROUTERS`)

- `GET /api/rag/status` — read-only: stats индекса + разрезолвенная embed-модель (без network probe).
- `POST /api/rag/search` — read-only по смыслу (state не меняет; POST под глобальным origin-guard): body `{query, k?}` (k по умолчанию 5, максимум 20) → `{success, query, k, results: [{doc, chunk, score, text}], index_ready, index, hint}`. Пустой индекс → `results: []`, `index_ready: false`, `hint: POST /api/rag/reindex`. Пустой query → `400 query_required`.
- `POST /api/rag/reindex` — mutating: перестроить индекс, origin-guard (глобальный `local_origin_guard` require_origin=True + явная `check_local_browser_request`, как `POST /api/md/{name}`), body `{force?}` → `{docs, chunks, embedded, reused, removed_docs, model, dim, duration_ms}`.

Все эндпоинты пишут OBS-01 события (`rag.status` / `rag.search` / `rag.reindex` + `.unavailable`/`.failed`) с correlation ID.

## Безопасность

- Читаются только `*.md` корня/`docs/` (`is_doc_rel` + realpath в корень); индекс лежит в `data/rag/` и не коммитится.
- Mutating reindex — только loopback+Origin (SEC-01/R-014); SSRF-gate `guards.validate_url` на URL локального сервера embeddings.
- Секреты не логируются (SEC-02); RAG-фрагменты — недоверенный текст, он не расширяет полноправия агента ( он только контекст для ответа).

## Тесты

`tests/test_rag_docs.py` — без сети и без скачивания моделей: `FakeEmbedder` (детерминированные bag-of-words векторы), индекс на временной docs-папке (tmp_path): состав/чанкинг, envelope индекса, идемпотентность reindex (sha-кэш, удаление), top-k порядок и k-clamp, REST через TestClient (origin-guard 403 без Origin, search/reindex со валидным Origin, 400 на пустой query), `.gitignore` покрывает `data/rag/`.

Запуск: `python -m pytest tests/test_rag_docs.py -q`.
