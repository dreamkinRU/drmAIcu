# version.py — единый источник версии drmAIcu (B68 FIX P2-21)
# Все модули (main.py, patch_engine.py, agent_engine.py), package.json,
# README и ARCHITECTURE берут версию отсюда.
VERSION = '5.0.0'
# Автоинкремент (скилл ui-contracts): patch = BASE_PATCH + число коммитов с BASE_SHA
# (релизные файлы из счёта исключены — см. core/updater/versioning.py).
BASE_SHA = '591b5c7d7e22fabcec80a9adcce55a27e057a256'
BASE_PATCH = 0
