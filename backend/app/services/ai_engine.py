import os
import re
import logging
import httpx
from datetime import datetime, timezone

from sqlalchemy import select, text
from app.models import ProviderSetting


class AIEngineError(RuntimeError):
    pass


class ProviderFailure(RuntimeError):
    def __init__(self, provider, status=None, retryable=True, message=None):
        self.provider = provider
        self.status = status
        self.retryable = retryable
        super().__init__(message or f"{provider} provider request failed")


class ProviderResult:
    def __init__(
        self,
        answer,
        provider,
        model,
        input_units=0,
        output_units=0
    ):
        self.answer = answer
        self.provider = provider
        self.model = model
        self.input_units = input_units
        self.output_units = output_units


class AIResult(dict):
    def __init__(
        self,
        answer,
        provider,
        model,
        input_units=0,
        output_units=0
    ):
        super().__init__(
            answer=answer,
            provider=provider,
            model=model,
            input_units=input_units,
            output_units=output_units,
            success=True
        )

    @property
    def answer(self):
        return self["answer"]

    @property
    def provider(self):
        return self["provider"]

    @property
    def model(self):
        return self["model"]

    @property
    def input_units(self):
        return self["input_units"]

    @property
    def output_units(self):
        return self["output_units"]


PROVIDER_CONFIG = {
    "openai": {
        "label": "OpenAI",
        "env": "OPENAI_API_KEY",
        "model": "gpt-4.1-mini",
        "url": "https://api.openai.com/v1/chat/completions",
        "type": "openai"
    },
    "gemini": {
        "label": "Google Gemini",
        "env": "GEMINI_API_KEY",
        "model": "gemini-2.5-flash",
        "type": "gemini"
    },
    "groq": {
        "label": "Groq",
        "env": "GROQ_API_KEY",
        "model": "openai/gpt-oss-120b",
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "type": "openai"
    },
    "cloudflare": {
        "label": "Cloudflare",
        "env": "CLOUDFLARE_API_TOKEN",
        "model": "@cf/qwen/qwen3.8-27b",
        "type": "cloudflare"
    },
    "deepseek": {
        "label": "DeepSeek",
        "env": "DEEPSEEK_API_KEY",
        "model": "deepseek-chat",
        "url": "https://api.deepseek.com/chat/completions",
        "type": "openai"
    },
    "mistral": {
        "label": "Mistral",
        "env": "MISTRAL_API_KEY",
        "model": "mistral-small-latest",
        "url": "https://api.mistral.ai/v1/chat/completions",
        "type": "openai"
    },
    "cohere": {
        "label": "Cohere",
        "env": "COHERE_API_KEY",
        "model": "command-a-03-2025",
        "url": "https://api.cohere.com/v2/chat",
        "type": "cohere"
    },
    "nvidia": {
        "label": "NVIDIA",
        "env": "NVIDIA_API_KEY",
        "model": "meta/llama-3.1-70b-instruct",
        "url": "https://integrate.api.nvidia.com/v1/chat/completions",
        "type": "openai"
    },
    "siliconflow": {
        "label": "SiliconFlow",
        "env": "SILICONFLOW_API_KEY",
        "model": "Qwen/Qwen2.5-72B-Instruct",
        "url": "https://api.siliconflow.com/v1/chat/completions",
        "type": "openai"
    },
    "dashscope": {
        "label": "DashScope",
        "env": "DASHSCOPE_API_KEY",
        "model": "qwen-plus",
        "url": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
        "type": "openai"
    },
    "cerebras": {
        "label": "Cerebras",
        "env": "CEREBRAS_API_KEY",
        "model": "llama-3.3-70b",
        "url": "https://api.cerebras.ai/v1/chat/completions",
        "type": "openai"
    },
    "huggingface": {
        "label": "Hugging Face",
        "env": "HUGGINGFACE_API_KEY",
        "model": "meta-llama/Llama-3.3-70B-Instruct",
        "url": "https://router.huggingface.co/v1/chat/completions",
        "type": "openai"
    },
    "openrouter": {
        "label": "OpenRouter",
        "env": "OPENROUTER_API_KEY",
        "model": "openai/gpt-4.1-mini",
        "url": "https://openrouter.ai/api/v1/chat/completions",
        "type": "openai"
    },
    "vercel": {
        "label": "Vercel AI Gateway",
        "env": "VERCEL_AI_GATEWAY_API_KEY",
        "model": "openai/gpt-4.1-mini",
        "url": "https://ai-gateway.vercel.sh/v1/chat/completions",
        "type": "openai"
    },
    "ollama": {
        "label": "Ollama",
        "env": "OLLAMA_API_KEY",
        "model": "llama3.2",
        "url": "http://127.0.0.1:11434/v1/chat/completions",
        "type": "openai"
    }
}

PROVIDER_ORDER = tuple(PROVIDER_CONFIG.keys())


def _env(name, default=""):
    return os.getenv(name, default).strip()


logger = logging.getLogger("ainova.providers")


def _record_provider_event(provider, model, event_type, error_type=""):
    try:
        from app.database import SessionLocal
        from datetime import datetime, timezone
        with SessionLocal() as session:
            session.execute(text("""
                CREATE TABLE IF NOT EXISTS provider_health_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    event_type TEXT NOT NULL,
                    error_type TEXT NOT NULL DEFAULT '',
                    message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
            """))
            session.execute(text("""
                INSERT INTO provider_health_events(provider,model,event_type,error_type,message,created_at)
                VALUES(:provider,:model,:event,:error,:message,:created)
            """), {
                "provider": provider,
                "model": model,
                "event": event_type,
                "error": error_type,
                "message": "Provider request succeeded" if event_type == "success" else "Provider request failed",
                "created": datetime.now(timezone.utc).isoformat(),
            })
            session.commit()
    except Exception:
        logger.exception("Could not record provider health event")


def _settings(db=None):
    saved = {}

    if db is not None:
        try:
            rows = db.scalars(select(ProviderSetting)).all()
            saved = {
                str(row.provider).lower(): row
                for row in rows
            }
        except Exception:
            saved = {}

    result = {}

    for index, name in enumerate(PROVIDER_ORDER):
        config = PROVIDER_CONFIG[name]
        row = saved.get(name)

        result[name] = {
            "name": name,
            "label": config["label"],
            "enabled": bool(row.enabled) if row else False,
            "priority": int(row.priority) if row and row.priority else index + 1,
            "model": (
                str(row.model).strip()
                if row and row.model
                else config["model"]
            ),
            "key": _env(config["env"]),
            "url": config.get("url", ""),
            "type": config["type"]
        }

    result["cloudflare"]["account"] = _env(
        "CLOUDFLARE_ACCOUNT_ID"
    )

    return result


def _credentials_ready(item):
    """Check configuration independently from the provider enabled state."""
    if not item.get("model", "").strip():
        return False

    if not item.get("key", "").strip():
        return False

    if item.get("name") == "cloudflare":
        return bool(item.get("account", "").strip())

    return True


def _ordered_provider_names(settings):
    defaults = {name: index for index, name in enumerate(PROVIDER_ORDER)}
    return sorted(
        PROVIDER_ORDER,
        key=lambda name: (int(settings[name].get("priority") or defaults[name] + 1), defaults[name]),
    )


def configured_providers(db=None):
    """Return enabled, configured providers in the administrator's priority order."""
    settings = _settings(db)
    return [
        name
        for name in _ordered_provider_names(settings)
        if settings[name]["enabled"] and _credentials_ready(settings[name])
    ]


def provider_catalog(db=None):
    settings = _settings(db)
    output = []

    for name in _ordered_provider_names(settings):
        item = settings[name]

        credentials_ready = _credentials_ready(item)

        output.append({
            "provider": name,
            "name": item["label"],
            "enabled": item["enabled"],
            "configured": bool(item["key"]),
            "ready": credentials_ready,
            "model": item["model"],
            "priority": item["priority"],
            "modality": "text"
        })

    output.append({
        "provider": "bfl",
        "name": "Black Forest Labs",
        "enabled": False,
        "configured": bool(_env("BFL_API_KEY")),
        "ready": False,
        "model": "configured-separately",
        "priority": len(output) + 1,
        "modality": "image_video"
    })

    return output



def _clean_answer(answer):
    if not isinstance(answer, str):
        return ""

    answer = answer.replace("\x00", "").strip()
    answer = re.sub(r"\n{4,}", "\n\n\n", answer)

    return answer[:100000]


def _extract_openai_text(data):
    choices = data.get("choices") or []

    if not choices:
        return ""

    message = choices[0].get("message") or {}
    content = message.get("content", "")

    if isinstance(content, str):
        return content

    if isinstance(content, list):
        return "\n".join(
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict)
            and part.get("type") == "text"
        )

    return ""


async def _post(client, url, key, payload):
    response = await client.post(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        },
        json=payload
    )

    response.raise_for_status()

    return response.json()


async def _openai_compatible(client, item, message, system_prompt=None):
    data = await _post(
        client,
        item["url"],
        item["key"],
        {
            "model": item["model"],
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt or (
                        "You are a helpful and accurate assistant. "
                        "Respond in the user's language."
                    )
                },
                {
                    "role": "user",
                    "content": message
                }
            ],
            "temperature": 0.7
        }
    )

    return _extract_openai_text(data)


async def _groq(client, item, message, system_prompt=None):
    try:
        answer = await _openai_compatible(client, item, message, system_prompt)
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        raise ProviderFailure(
            "groq",
            status=status,
            retryable=status == 429 or status >= 500,
            message=f"Groq returned HTTP {status}"
        ) from exc
    except (httpx.TimeoutException, httpx.NetworkError) as exc:
        raise ProviderFailure(
            "groq",
            retryable=True,
            message="Groq network request failed"
        ) from exc

    return ProviderResult(
        answer=answer,
        provider="groq",
        model=item["model"],
        input_units=max(1, (len(message) + 3) // 4),
        output_units=max(1, (len(answer) + 3) // 4)
    )


async def _gemini(client, item, message, system_prompt=None):
    model = item["model"]

    url = (
        "https://generativelanguage.googleapis.com/v1beta/"
        f"models/{model}:generateContent"
    )

    response = await client.post(
        url,
        headers={"x-goog-api-key": item["key"]},
        json={
            "systemInstruction": {
                "parts": [{
                    "text": system_prompt or (
                        "You are a helpful and accurate assistant. "
                        "Respond in the user's language."
                    )
                }]
            },
            "contents": [{
                "role": "user",
                "parts": [{"text": message}]
            }],
            "generationConfig": {"temperature": 0.7}
        }
    )

    response.raise_for_status()

    data = response.json()
    candidates = data.get("candidates") or []

    if not candidates:
        return ""

    content = candidates[0].get("content") or {}

    return "\n".join(
        str(part.get("text", ""))
        for part in content.get("parts", [])
        if isinstance(part, dict)
    )


async def _cloudflare(client, item, message, system_prompt=None):
    account = item["account"]

    url = (
        "https://api.cloudflare.com/client/v4/accounts/"
        f"{account}/ai/run/{item['model']}"
    )

    response = await client.post(
        url,
        headers={
            "Authorization": f"Bearer {item['key']}",
            "Content-Type": "application/json"
        },
        json={
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt or "Respond accurately in the user's language."
                },
                {
                    "role": "user",
                    "content": message
                }
            ]
        }
    )

    response.raise_for_status()

    data = response.json()
    result = data.get("result") or {}

    if not data.get("success", True):
        raise RuntimeError("Cloudflare request failed")

    answer = result.get("response")

    if isinstance(answer, str):
        return answer

    return _extract_openai_text(result)


async def _cohere(client, item, message, system_prompt=None):
    data = await _post(
        client,
        item["url"],
        item["key"],
        {
            "model": item["model"],
            "messages": [
                {
                    "role": "system",
                    "content": system_prompt or "Respond accurately in the user's language."
                },
                {
                    "role": "user",
                    "content": message
                }
            ]
        }
    )

    parts = (
        data.get("message", {})
        .get("content", [])
    )

    return "\n".join(
        str(part.get("text", ""))
        for part in parts
        if isinstance(part, dict)
    )


async def _generate(client, item, message, system_prompt=None):
    provider_type = item["type"]

    if provider_type == "gemini":
        return await _gemini(client, item, message, system_prompt)

    if item["name"] == "groq":
        return await _groq(client, item, message, system_prompt)

    if provider_type == "cloudflare":
        return await _cloudflare(client, item, message, system_prompt)

    if provider_type == "cohere":
        return await _cohere(client, item, message, system_prompt)

    return await _openai_compatible(client, item, message, system_prompt)


async def generate_answer(message, db=None, system_prompt=None):
    if not isinstance(message, str) or not message.strip():
        raise ValueError("پیام خالی است.")

    clean_message = message.strip()
    clean_system_prompt = str(system_prompt or "").strip()[:12000] or None
    settings = _settings(db)


    available = [
        settings[name]
        for name in _ordered_provider_names(settings)
        if settings[name]["enabled"]
        and _credentials_ready(settings[name])
    ]

    if not available:
        raise AIEngineError(
            "هیچ Provider فعال و آماده‌ای وجود ندارد. "
            "فعال‌سازی باید از پنل مدیریت انجام شود."
        )

    errors = []

    timeout = httpx.Timeout(90.0, connect=15.0)

    limits = httpx.Limits(
        max_connections=10,
        max_keepalive_connections=5
    )

    async with httpx.AsyncClient(
        timeout=timeout,
        limits=limits
    ) as client:

        for item in available:
            try:
                generated = await _generate(
                    client,
                    item,
                    clean_message,
                    clean_system_prompt,
                )

                if isinstance(generated, ProviderResult):
                    answer = _clean_answer(generated.answer)
                    provider = generated.provider or item["name"]
                    model = generated.model or item["model"]
                    input_units = generated.input_units
                    output_units = generated.output_units
                else:
                    answer = _clean_answer(generated)
                    provider = item["name"]
                    model = item["model"]
                    input_units = max(1, (len(clean_message) + 3) // 4)
                    output_units = max(1, (len(answer) + 3) // 4)

                if not answer:
                    raise RuntimeError("Empty provider response")

                _record_provider_event(provider, model, "success")
                return AIResult(
                    answer=answer,
                    provider=provider,
                    model=model,
                    input_units=input_units,
                    output_units=output_units
                )

            except Exception as exc:
                _record_provider_event(item["name"], item["model"], "failure", type(exc).__name__)
                errors.append(
                    f"{item['name']}: {type(exc).__name__}"
                )

    raise AIEngineError(
        "تمام Providerهای فعال ناموفق بودند: "
        + "، ".join(errors)
    )
