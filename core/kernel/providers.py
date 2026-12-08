# -*- coding: utf-8 -*-
"""5.2: provider candidates — выделено из agent_engine (ADR-09 local-first цепочка)."""
from typing import Dict, List


def build_candidates(providers: Dict[str, bool]) -> List[Dict]:
    """Список кандидатов (provider/model/name): локальные первыми, cloud только при opt-in."""
    candidates = []

    if providers['ollama']:
        candidates.extend([
            {"provider": "ollama", "model": "qwen2.5-coder:1.5b", "name": "Ollama: Qwen 1.5B"},
            {"provider": "ollama", "model": "qwen2.5-coder:14b", "name": "Ollama: Qwen 14B"}
        ])

    if providers['lmstudio']:
        candidates.append({"provider": "lmstudio", "model": "", "name": "LM Studio: default"})
    if providers['bionic']:
        candidates.append({"provider": "bionic", "model": "", "name": "Bionic: default"})
    if providers['strata']:
        candidates.append({"provider": "strata", "model": "", "name": "Strata: default"})
    if providers.get('llamacpp'):
        try:
            from core import model_registry
            reg = model_registry.get_registry()
            for m in [m for m in reg.list() if m.get('provider') == 'llamacpp']:
                candidates.append({"provider": "llamacpp", "model": m['model'], "name": "llama.cpp: %s" % m['model']})
        except Exception:
            pass

    if providers['groq']:
        candidates.extend([
            {"provider": "groq", "model": "llama-3.1-8b-versatile", "name": "Groq: Llama 8B"},
            {"provider": "groq", "model": "llama-3.1-70b-versatile", "name": "Groq: Llama 70B"}
        ])

    if providers['openrouter']:
        candidates.extend([
            {"provider": "openrouter", "model": "meta-llama/llama-3.1-8b-instruct:free", "name": "OpenRouter: Llama 8B (free)"},
            {"provider": "openrouter", "model": "qwen/qwen-2.5-coder-32b-instruct:free", "name": "OpenRouter: Qwen 32B (free)"}
        ])

    if providers['gemini']:
        candidates.append({
            "provider": "gemini",
            "model": "gemini-1.5-flash",
            "name": "Gemini: 1.5 Flash"
        })

    if providers['together']:
        candidates.extend([
            {"provider": "together", "model": "meta-llama/Llama-3.1-8B-Instruct-Turbo", "name": "Together: Llama 8B"},
            {"provider": "together", "model": "Qwen/Qwen2.5-Coder-32B-Instruct", "name": "Together: Qwen 32B"}
        ])

    if providers['huggingface']:
        candidates.extend([
            {"provider": "huggingface", "model": "meta-llama/Llama-3.1-8B-Instruct", "name": "HF: Llama 8B"},
            {"provider": "huggingface", "model": "Qwen/Qwen2.5-Coder-32B-Instruct", "name": "HF: Qwen 32B"}
        ])

    return candidates


def build_judge_model(providers: Dict[str, bool]) -> Dict:
    if providers['groq']:
        return {"provider": "groq", "model": "llama-3.1-70b-versatile", "name": "Groq: Llama 70B (judge)"}
    elif providers['openrouter']:
        return {"provider": "openrouter", "model": "qwen/qwen-2.5-coder-32b-instruct:free", "name": "OpenRouter: Qwen 32B (judge)"}
    elif providers['together']:
        return {"provider": "together", "model": "Qwen/Qwen2.5-Coder-32B-Instruct", "name": "Together: Qwen 32B (judge)"}
    else:
        return {"provider": "ollama", "model": "qwen2.5-coder:14b", "name": "Ollama: Qwen 14B (judge)"}


async def aresolve_target(clients: dict, candidates: List[Dict], provider=None, model=None):
    """5.2: резолв (provider, model) для stream_task — вынесено из agent_engine без смены логики."""
    target_provider = (provider or "ollama").lower()
    target_model = (model or "").strip()
    if not target_model:
        if target_provider in ("bionic", "lmstudio", "strata"):
            try:
                client = clients.get(target_provider)
                if client:
                    models_resp = await client.models.list()
                    chat_models = [m.id for m in (models_resp.data or []) if 'embed' not in m.id.lower()]
                    if chat_models:
                        target_model = chat_models[0]
                    elif models_resp.data:
                        target_model = models_resp.data[0].id
            except Exception:
                pass
            if not target_model:
                target_model = "default"
        else:
            cands = [c for c in candidates if c["provider"] == target_provider]
            target_model = cands[0]["model"] if cands else "qwen2.5-coder:1.5b"
    return target_provider, target_model
