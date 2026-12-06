---
name: images-inline
version: 1.0.0
description: Read-only правила вставки изображений в ответы drmAIcu — только app-served relative URL (/api/...) или прямой <img> с data-URI вне markdown; абсолютные пути ФС и data: внутри markdown не рендерятся (react-markdown)
author: drmAIcu
capabilities: [files.read, files.list, files.search]
gate:
  - scope: [docs/**/*.md, README.md]
    checks: [md-app-served-images]
    ci: docs-only
---

# images-inline

Как изображения попадают в ответ агента в локальном web UI drmAIcu (loopback HTTP).

## Почему пути другие, чем в облачном чате

- UI раздаётся по HTTP с loopback, markdown рендерится через react-markdown (MDTab): проходят только http(s) и relative URL. `data:` URI внутри markdown вырезаются, абсолютные пути (`C:\...`, `/home/...`) из http-страницы не открываются.
- Поэтому вместо signed URL используем app-served URL; «автоприкрепления» как в облачном чате здесь нет — агент сам эмитит markdown.

## Path 1 — изображение уже доступно через API (предпочтительный)

- Скриншот экрана: `GET /api/screen/shot` (image/png, последний из кэша `data/screen/shots`; метаданные — `GET /api/screen/shots`). Вставляй в ответ отдельным абзацем: `[![alt](/api/screen/shot)](/api/screen/shot)`.
- Локальный файл-изображение: найти через capabilities `images-inline.list` / `images-inline.search` (target `files.list` / `files.search`), прочитать через `images-inline.read` (target `files.read`). Далее — app-served relative URL, если endpoint для этого файла существует; иначе опиши содержимое текстом, а не битой ссылкой.

## Path 2 — сгенерированное изображение

- Сохрани файл в обслуживаемый каталог (например, `data/screen/shots` или выделенный media-каталог с read-only endpoint) и вставь relative URL вида `/api/...`. Абсолютный путь файловой системы в markdown не вставляй.

## Правила

1. Только markdown вида `[![alt](url)](url)` — один и тот же URL в превью и в ссылке, каждая картинка в собственном абзаце (пустые строки до и после).
2. Разрешены только app-served relative/loopback URL (`/api/...`) и обычные публичные http(s) URL. Запрещены: абсолютные пути ФС, `data:` внутри markdown, внешние signed URL, HTML (`<img>`).
3. Alt-текст обязателен и осмысленный, `![]()` пустым не оставлять.
4. `data:image/...;base64,...` допустим только прямо в `<img src="...">` вне markdown (как в ScreenTab) — внутри markdown react-markdown его вырежет.
5. Одна картинка — один блок; не ставь несколько изображений в одну строку.

## Anti-patterns (не делай)

- `C:\shots\a.png` или `/home/.../a.png` в markdown — не откроется.
- `![alt](data:image/png;base64,...)` в markdown — src будет вырезан.
- `<img src="...">` — HTML в markdown не рендерится.
- Placeholder-сервисы (placehold.co, picsum.photos) и выдуманные URL.
- Ссылка на repo-файл (GitHub blob/raw) вместо встроенного изображения.

Входные параметры валидируются по `tool.schema.json` при load и при каждом exec.
