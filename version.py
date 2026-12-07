# version.py — единый источник версии drmAIcu (B68 FIX P2-21)
# Все модули (main.py, patch_engine.py, agent_engine.py), package.json,
# README и ARCHITECTURE берут версию отсюда.
VERSION = '4.1.182'
# Автоинкремент (скилл ui-contracts): patch = BASE_PATCH + число коммитов с BASE_SHA
# (релизные файлы из счёта исключены — см. core/updater/versioning.py).
BASE_SHA = 'f09e587a1c991ee108dbe9eccb144840b78c5a9c'
BASE_PATCH = 18
