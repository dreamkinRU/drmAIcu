
from .routes_agents import router as agents_router
from .routes_context import router as context_router
from .routes_rag import router as rag_router
from .routes_roadmap import router as roadmap_router  # P6: read-only /api/roadmap/*
from .routes_doctor import router as doctor_router
from .routes_memory import router as memory_router  # lane38 R-119
from .routes_otp import router as otp_router  # OTP-бейдж в шапке (action gate)
from .routes_failover import router as failover_router
from .routes_mcp import router as mcp_router
from .routes_patches import router as patches_router
from .routes_privacy import router as privacy_router
from .routes_project import router as project_router
from .routes_providers import router as providers_router
from .routes_quota import router as quota_router  # lane48 R-171 QUOTA-LEDGER (issue #197)
from .routes_router import router as router_router
from .routes_sandbox import router as sandbox_router
from .routes_screen import router as screen_router
from .routes_screen_auto import router as screen_auto_router
from .routes_skills import router as skills_router
from .routes_skills_marketplace import router as skills_marketplace_router
from .routes_system import router as system_router
from .routes_updates import router as updates_router
from .routes_vibe import router as vibe_router
from .routes_voice import router as voice_router
from .routes_voice_session import router as voice_session_router
from .routes_voice_local import router as voice_local_router
from .routes_voice_bench import router as voice_bench_router  # lane56 R-177 (issue #205)
from .routes_local import router as local_router  # lane37 R-117
from .routes_security import router as security_router  # wave 14 R-190: read-only write-audit

ALL_ROUTERS = (agents_router, failover_router, mcp_router, patches_router, privacy_router, project_router, providers_router, quota_router, router_router, sandbox_router, screen_auto_router, screen_router, skills_marketplace_router, skills_router, system_router, updates_router, vibe_router, voice_router, voice_session_router, voice_local_router, voice_bench_router, context_router, rag_router, doctor_router, local_router, memory_router, otp_router, roadmap_router, security_router)






# -*- coding: utf-8 -*-
"""api — REST-слой drmAIcu.

Маршруты разнесены по доменам; main.py собирает приложение.
Точка входа приложения по-прежнему main.py (тесты используют TestClient(main.app)).
"""





