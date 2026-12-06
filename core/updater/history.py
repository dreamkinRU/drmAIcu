# -*- coding: utf-8 -*-
"""
История операций апдейтера (вынесено из manager.py, P1-декомпозиция):
archive terminal journal -> data/updater/history/<id>.json, чтение архива,
enrichment версий по head и synthetic manual-запись. Read-only + запись архива; без UpdateError —
здесь нужен UpdateError из manager, поэтому он импортируется лениво внутри replace_journal.
"""
import json
import os
import re
from datetime import datetime


def replace_journal(temp, destination):
    # Cloud clients and antivirus can transiently hold the destination on Windows.
    from core.updater.manager import UpdateError
    import time
    for attempt in range(5):
        try:
            os.replace(temp, destination)
            return
        except PermissionError as exc:
            if attempt == 4:
                raise UpdateError("Журнал заблокирован. Путь исправлен: приостановите облачную синхронизацию и проверьте сохранённый временный журнал.", "journal_write_blocked", 423) from exc
            time.sleep(0.1 * (2 ** attempt))


def archive_terminal(journal, journal_dir, version_or_none=None):
    if journal.get("state") not in ("COMPLETED", "FAILED"):
        return
    operation_id = journal.get("id", "")
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        return
    directory = os.path.join(journal_dir, "history")
    os.makedirs(directory, exist_ok=True)
    destination = os.path.join(directory, operation_id + ".json")
    record = {key: journal.get(key) for key in (
        "id", "state", "created_at", "updated_at", "old_head", "remote_head", "new_head",
        "current_version", "target_version", "backup_ref", "backup_verified",
        "local_changes", "local_changes_restored", "restart_required", "restart_verified_at",
        "error_code", "note",
        "started_at", "finished_at", "duration_seconds")}
    record["report_schema"] = 2
    for key in ("current_version", "target_version"):
        if not record.get(key):
            head = record.get("old_head" if key == "current_version" else "remote_head")
            if head and version_or_none is not None:
                record[key] = version_or_none(head)
    for key in ("new_head", "local_changes", "local_changes_restored", "backup_verified",
                "restart_required", "restart_verified_at", "restart_health", "started_at", "error_code",
                "frontend_fingerprint"):
        record[key] = journal.get(key)
    summary = journal.get("change_summary") or {}
    record["change_summary"] = {key: summary[key] for key in
        ("requirements_changed", "npm_lock_changed", "frontend_changed") if key in summary}
    record["events"] = [{key: event.get(key) for key in ("at", "state", "step", "code")}
                        for event in journal.get("events", [])[-200:]]
    record["finished_at"] = journal.get("updated_at")
    try:
        record["duration_seconds"] = max(0, int((datetime.fromisoformat(record["finished_at"]) -
                                                  datetime.fromisoformat(record["started_at"])).total_seconds()))
    except (TypeError, ValueError):
        record["duration_seconds"] = None
    record["environment_steps"] = [
        {"step": item.get("step"), "ok": item.get("ok"), "code": item.get("code"), "at": item.get("at"),
         "diagnostic": item.get("diagnostic")}
        for item in journal.get("environment_steps", [])]
    with open(destination + ".tmp", "w", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False)
        stream.flush()
        os.fsync(stream.fileno())
    replace_journal(destination + ".tmp", destination)


def load_history(journal_dir, limit=50):
    directory = os.path.join(journal_dir, "history")
    if not os.path.isdir(directory):
        return []
    records = []
    for name in os.listdir(directory):
        if not re.fullmatch(r"[0-9a-f]{32}\.json", name):
            continue
        try:
            with open(os.path.join(directory, name), encoding="utf-8") as stream:
                record = json.load(stream)
            if isinstance(record, dict):
                records.append(record)
        except (OSError, ValueError):
            continue
    return sorted(records, key=lambda item: str(item.get("updated_at") or ""), reverse=True)[:limit]


def version_tuple(value):
    try:
        return tuple(int(part) for part in str(value).split("."))
    except (ValueError, AttributeError):
        return ()


def history_records(journal_dir, git_ok, version_or_none, limit=50):
    """load_history + enrichment версий по head + synthetic manual-запись, если HEAD продвинут вручную.
    git_ok/version_or_none прокидываются из manager, чтобы не было циклического импорта."""
    records = load_history(journal_dir, limit)
    # Enrich old archives without inventing missing execution evidence.
    for record in records:
        for key, head_key in (("current_version", "old_head"), ("target_version", "remote_head")):
            head = record.get(head_key)
            if not record.get(key) and isinstance(head, str) and re.fullmatch(r"[0-9a-f]{7,64}", head):
                record[key] = version_or_none(head)
    head = git_ok(["rev-parse", "HEAD"])
    installed = version_or_none(head)
    if installed:
        last = next((r for r in records if r.get("state") == "COMPLETED"), None)
        last_target = (last or {}).get("target_version")
        if (last_target and version_tuple(installed) > version_tuple(last_target)) or not records:
            records.insert(0, {
                "state": "COMPLETED",
                "manual": True,
                "current_version": last_target,
                "target_version": installed,
                "new_head": head,
                "note": "Версия HEAD продвинута вручную (ручной git fetch/merge).",
            })
    return records
