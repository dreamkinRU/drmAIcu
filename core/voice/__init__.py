# -*- coding: utf-8 -*-
"""core.voice — голосовой интерфейс drmAIcu (Phase B, lane3 VOICE: R-033..R-037, issue #102).

Local-first, VRAM-aware: ASR (faster-whisper tiers small/medium/large, LRU-eviction при VRAM >= 85%),
VAD + push-to-talk + опциональный wake word (openWakeWord, по умолчанию ВЫКЛ), TTS local (Piper/Kokoro),
voice activity loop через Capability Gateway (R-018). Cloud ASR — ТОЛЬКО opt-in (R-037) с явным
согласием пользователя + redaction + journal. Модули stdlib-only на import; тяжёлые зависимости
(faster-whisper / piper / openwakeword / requests для cloud) — lazy import внутри функций.
"""
import os

BASE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
VOICE_DIR = os.path.join(BASE, 'data', 'voice')
MODELS_DIR = os.path.join(VOICE_DIR, 'models')
CONFIG_PATH = os.path.join(VOICE_DIR, 'config.json')
CONSENT_PATH = os.path.join(VOICE_DIR, 'consent.json')
JOURNAL_PATH = os.path.join(VOICE_DIR, 'journal.jsonl')
CATALOG_PATH = os.path.join(VOICE_DIR, 'models.json')
AUDIT_PATH = os.path.join(VOICE_DIR, 'stt_audit.json')

from . import intent  # noqa: E402,F401  # R-082 intent-слой (lane24 VOICE-INTENT, §8.4, issue #154)
