# main.py — точка сборки drmAIcu Core (v3.14.0 refactor)
# UI + сборка приложения; REST-маршруты разнесены по api/routes_*.py,
# движок патчей — patch_engine.py, движок агентов — agent_engine.py.
# Версия — единый источник version.py.
from version import VERSION as _VER
from nicegui import ui, app
import json
import os
import threading
from fastapi.middleware.cors import CORSMiddleware

try:
    app.add_middleware(CORSMiddleware, allow_origins=['http://127.0.0.1:5173', 'http://localhost:5173', 'http://127.0.0.1:8080', 'http://localhost:8080'], allow_credentials=True, allow_methods=['*'], allow_headers=['*'])
except RuntimeError:
    pass

import patch_engine as _pe
from api import ALL_ROUTERS
from api.routes_plugins import router as plugins_diag_router
from api.shared import log, load_cfg, get_engine, local_origin_guard, install_quiet_disconnect_handler
from core.plugins.routes import plugin_router, startup_plugins

# Лог ядра переезжает в api.shared; движок патчей и агентный движок получают ту же функцию лога.
_pe.log = log

# SEC-01/R-014: единый loopback+Origin guard-middleware для всех mutating /api/* (require_origin=True) — только подключение, роуты не меняем.
try:
    app.middleware('http')(local_origin_guard)
except RuntimeError:
    pass


@app.on_event('startup')
def _quiet_client_disconnects():
    # WinError 10054 при обрыве соединения браузером/Vite-прокси не должен засорять лог traceback-ом.
    install_quiet_disconnect_handler()

# Монтаж маршрутов: плагины (как раньше) + доменные роутеры API-слоя.
# PLUG-02 (R-017): diagnostics-роутер плагинов — ДО plugin_router, чтобы
# /api/plugins/{diagnostics,health,manifests} не перехватывались маршрутом /{pid}.
app.include_router(plugins_diag_router)
app.include_router(plugin_router)
for _router in ALL_ROUTERS:
    app.include_router(_router)
startup_plugins()


def create_ui():
    ui.dark_mode().enable()

    # Шапка
    with ui.header().classes('bg-gray-900 text-white p-4'):
        ui.label('drmAIcu Core v' + _VER + ' HARDENED').classes('text-xl font-bold')

    # Вкладки
    with ui.tabs().classes('w-full') as tabs:
        console_tab = ui.tab('🖥 Консоль')

    with ui.tab_panels(tabs, value=console_tab).classes('w-full'):
        with ui.tab_panel(console_tab):
            # Выбор провайдера
            provider_select = ui.select(
                ['Ollama', 'Groq', 'Все'],
                value='Ollama',
                label='Провайдер'
            ).classes('w-64 mb-4')

            # Выбор модели
            model_select = ui.select(

                [],

                label='Модель'

            ).classes('w-64 mb-4')

            # Промпт
            prompt_input = ui.textarea(
                label='Промпт',
                placeholder='Опишите задачу... (Ctrl+Enter для отправки)'
            ).classes('w-full mb-4').props('rows=4')

            # Ответ
            response_display = ui.markdown('*Ожидание запроса...*').classes('w-full')

            # Функция загрузки моделей
            def load_models():
                try:
                    import requests
                    cfg = load_cfg()
                    r = requests.get(cfg.get('ollama_url', 'http://localhost:11434') + '/api/tags', timeout=5)
                    if r.status_code == 200:
                        models_data = r.json().get('models', [])
                        model_names = [m['name'] for m in models_data]
                        model_select.options = model_names
                        if model_names and not model_select.value:
                            model_select.value = model_names[0]
                except Exception as e:
                    log(f'Ошибка загрузки моделей: {e}', 'ERROR')

            # Функция отправки задачи
            async def send_task():
                prompt = prompt_input.value
                if not prompt:
                    response_display.content = '**Ошибка:** Введите промпт'
                    return

                response_display.content = '*Обработка...*'

                try:
                    import requests
                    payload = {
                        'prompt': prompt,
                        'mode': 'fast',
                        'model': model_select.value or '',
                        'provider': 'ollama' if provider_select.value == 'Ollama' else 'groq' if provider_select.value == 'Groq' else 'all'
                    }
                    r = requests.post('http://127.0.0.1:8080/api/task', json=payload, timeout=120)
                    if r.status_code == 200:
                        result = r.json()
                        if result.get('success'):
                            payload = result.get('result', '')
                            if isinstance(payload, dict):
                                payload = payload.get('result') or ''
                            response_display.content = payload or '*Нет ответа*'
                        else:
                            response_display.content = f"**Ошибка:** {result.get('error', 'Неизвестная ошибка')}"
                    else:
                        response_display.content = f'**HTTP Ошибка:** {r.status_code}'
                except Exception as e:
                    response_display.content = f'**Исключение:** {str(e)}'

            # Кнопка отправки
            ui.button('▶ Отправить', on_click=send_task).classes('bg-green-500 text-white mb-4')

            # Автообновление списка моделей каждые 10 секунд
            ui.timer(10.0, load_models)

            # Загрузка моделей при старте — таймером, чтобы окно/порт не ждали Ollama
            ui.timer(0.1, load_models, once=True)

            # Обработка Enter
            prompt_input.on('keydown.enter', send_task)


# NiceGUI 404-обработчик перезапускает main.py в ТОМ ЖЕ процессе через
# runpy.run_path(sys.argv[0], run_name='__main__'). Без guard повторный запуск
# падал на pre-bind (порт держит сам живой сервер) с SystemExit(2) внутри ASGI-задачи,
# что валило весь core после рестарта. Sentinel процессный: реальный рестарт —
# новый процесс, env там чистый.
_reexec_guard = os.environ.get('DRMAICU_CORE_MAIN_ENTERED') == '1' and __name__ == '__main__'
if __name__ in {'__main__', '__mp_main__'} and not _reexec_guard:
    if __name__ == '__main__':
        os.environ['DRMAICU_CORE_MAIN_ENTERED'] = '1'
    log('Starting drmAIcu Core v' + _VER + ' HARDENED...')
    # B51 FIX (P1-04): crash-восстановление незавершённой транзакции после перезапуска
    rec_j = _pe.recover_journal()
    if rec_j:
        try:
            log('CRASH RECOVERY: ' + json.dumps(rec_j, ensure_ascii=False), 'WARNING')
        except Exception:
            pass
    # Прогрев движка не блокирует запуск: порт 8080 и `GET /api/version` поднимаются первыми,
    # поэтому watchdog видит готовность через 2 s, а не после инициализации движка.
    # Pre-bind check: занятый порт (зомби-экземпляр) раньше ронял ui.run с proactor AssertionError
    # вместо понятной ошибки — core не поднимался, а прокси 5173 отвечал 503 «Core unavailable».
    import socket as _socket
    with _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM) as _s:
        try:
            _s.bind(('127.0.0.1', 8080))  # без SO_REUSEADDR: на Windows он позволяет отбить занятый порт
        except OSError as exc:
            log('PORT 8080 BUSY (%s) — другой экземпляр core держит порт; выход, watchdog зачистит.' % exc, 'ERROR')
            raise SystemExit(2)
    threading.Thread(target=get_engine, name='core-warmup', daemon=True).start()
    create_ui()
    ui.run(title='drmAIcu Core', host='127.0.0.1', port=8080, reload=False, show=False, access_log=False, use_colors=False)
