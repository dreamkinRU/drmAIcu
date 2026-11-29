# LLAMACPP — llama.cpp провайдер (R-073, LOC-01b/LOC-06)

Отдельный локальный движок **рядом с Ollama**: GGUF-модели напрямую через `llama-server` (внешний процесс), OpenAI-compatible API. Не дублирует Ollama: Ollama управляет своим каталогом; llamacpp — «как есть» любой `.gguf` из `data/models/` (куда кладёт lane28 Model Manager).

## Почему порт 8090

`8080` занят backend drmAIcu, поэтому llama-server стартует на **8090** (`llamacpp_url` в settings.json, default `http://127.0.0.1:8090/v1`). `PORT_TO_PROVIDER[8090] = 'llamacpp'` — авто-детект в probe.

## Быстрый старт

```bash
llama-server -m data/models/Qwen2.5-Coder-7B-Q4_K_M.gguf --port 8090 -ngl 999 -c 8192
```

или через провайдер: `core/providers/llamacpp.py` → `LlamaCppProvider.start(model_path, n_gpu_layers='auto', ctx_size=8192)`.

## Возможности (core/providers/llamacpp.py)

- **start/stop/status** — subprocess `llama-server`, health-ожидание `/v1/models` (fail-closed: `health_timeout` → stop + release claim).
- **VRAM-учёт** — claim через ResourceGovernor (`admit_local_model('router', size_gb)`); `n_gpu_layers='auto'` = full GPU offload (999), если `size_gb + 1 GB reserve <= vram_free`, иначе CPU (0).
- **hot-swap** — llama-server не меняет модель без рестарта, поэтому честный `stop()+start()` (`hot_swap: true, restarted: true`); если рестарт невозможен — fail-closed ошибка.
- **chat** — `POST /v1/chat/completions`; пустая `model` → берётся из `/v1/models`.
- **SSRF-guard** — только loopback/private/link-local URL (публичный IP отклоняется `url_rejected`).
- **Регистрация** — модель попадает в `core/model_registry` как `provider='llamacpp', kind='local', file={path, sha256, size_gb}`; matrix видит её как local (LOCAL_FIRST_BONUS), agent_engine — как openai-compatible провайдера (`_query_openai_style`).

## Интеграция

- `core/providers_profile.py`: `LOCAL_PROVIDER_IDS += 'llamacpp'`, профиль `openai-compatible`, `health_path=/models`.
- `core/router/matrix.py`: `LOCAL_PROVIDERS += 'llamacpp'`, sync по порту 8090.
- `agent_engine.py`: клиент `AsyncOpenAI(llamacpp_url)`, candidates из registry, `_query_model` → openai-style.

## Тесты

`tests/test_llamacpp_provider.py` — fake HTTP-сервер (`/v1/models`, `/v1/chat/completions`) + мок `Popen`: health, chat, start/stop/hot-swap, VRAM-claims, SSRF, fail-closed (model_not_found / not_gguf / health_timeout / spawn_failed / already_running / vram_exhausted).
