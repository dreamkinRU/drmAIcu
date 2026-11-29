# -*- coding: utf-8 -*-
"""core.rag — lane31 RAG-DOCS (§9.1, R-115/ECOS-02, issue #161): локальный RAG по документации проекта.

- embed.py   — локальные embeddings (Ollama /api/embed, модель из model registry по purpose/имени 'embed',
               ленивая загрузка, без внешних вызовов — local-first ADR-09);
- index.py   — индексация всех *.md корня + docs/ (состав как у GET /api/docs/list, R-168), чанкинг,
               индекс в data/rag/index.json (gitignored, STORAGE_CONTRACT envelope, reindex идемпотентен по sha256);
- search.py  — read-only top-k по косинусной близости.

REST — api/routes_rag.py (GET /api/rag/status, POST /api/rag/search, POST /api/rag/reindex).
Документация — docs/RAG.md. Только runtime-хранилище в data/rag/** (см. data/rag в .gitignore).
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RAG_DIR = os.path.join(BASE, 'data', 'rag')
INDEX_PATH = os.path.join(RAG_DIR, 'index.json')

from .embed import (DEFAULT_EMBED_MODEL, Embedder, EmbedUnavailable, get_embedder,
                    reset_embedder, resolve_embed_model, set_embedder)
from .index import (INDEX_OWNER, INDEX_SCHEMA_VERSION, RagIndex, chunk_text, configure_index,
                    doc_sha, get_index, iter_doc_names, read_doc, reset_index, set_index)
from .search import DEFAULT_K, MAX_K, search_index
