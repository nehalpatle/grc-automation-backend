
import os
import asyncio
import logging

from google import genai
from google.genai import errors, types

from openai import AsyncOpenAI, APIStatusError, APIConnectionError

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
# Serialize provider calls in this API process to reduce TPM/RPM bursts when
# multiple users start evaluations at the same time.
_AI_REQUEST_SEMAPHORE = asyncio.Semaphore(1)


def get_ai_config(organization_id=None):
    """
    Load the currently selected provider and model from Neon.
    API keys remain in backend environment variables.
    """

    try:
        # Lazy imports prevent circular imports.
        from database import SessionLocal
        from ai_config import get_or_create_setting, get_organization_setting

        with SessionLocal() as db:
            if organization_id is None:
                setting = get_or_create_setting(db)
            else:
                setting, _ = get_organization_setting(db, organization_id)

            provider = setting.provider.strip().lower()
            model = setting.model.strip()

    except Exception as exc:
        logger.exception("Could not load saved AI configuration")
        raise RuntimeError(
            "Could not load AI configuration from the database."
        ) from exc

    if provider == "gemini":
        api_key = (
            os.getenv("GEMINI_API_KEY", "").strip()
            or os.getenv("AI_API_KEY", "").strip()
        )

    elif provider == "groq":
        api_key = (
            os.getenv("GROQ_API_KEY", "").strip()
            or os.getenv("AI_API_KEY", "").strip()
        )

    else:
        raise ValueError(
            f"Unsupported AI provider: {provider}"
        )

    if not api_key:
        raise ValueError(
            f"API key is missing for provider: {provider}"
        )

    if not model:
        raise ValueError(
            f"AI model is not configured for provider: {provider}"
        )

    return provider, api_key, model


async def call_gemini(api_key, model, prompt, json_mode=False):
    request_options = {}
    if json_mode:
        request_options["config"] = types.GenerateContentConfig(
            response_mime_type="application/json",
            temperature=0.0,
        )

    for attempt in range(MAX_RETRIES):
        client = genai.Client(api_key=api_key)
        try:
            async with client.aio as ai:
                response = await ai.models.generate_content(
                    model=model,
                    contents=prompt,
                    **request_options,
                )

            candidates = getattr(response, "candidates", None) or []
            if candidates:
                finish_reason = getattr(candidates[0], "finish_reason", None)
                finish_label = str(getattr(finish_reason, "name", finish_reason) or "").upper()
                if "MAX_TOKENS" in finish_label or "MAX_OUTPUT_TOKENS" in finish_label:
                    raise RuntimeError(
                        "Gemini truncated the framework response at its output-token limit."
                    )

            if not response.text:
                raise RuntimeError("Gemini returned an empty response.")

            return response.text.strip()

        except Exception as exc:
            code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
            if code in {429, 503} and attempt < MAX_RETRIES - 1:
                delay = min(10 * (2 ** attempt), 60)
                logger.warning(
                    "Gemini temporarily unavailable (HTTP %s). Retrying in %s seconds.",
                    code,
                    delay,
                )
                await asyncio.sleep(delay)
                continue
            raise

    raise RuntimeError("Gemini did not return a response after bounded retries.")


def _groq_completion_token_limit():
    """Return a bounded output-token budget for Groq requests."""
    try:
        configured = int(os.getenv("GROQ_MAX_COMPLETION_TOKENS", "4096"))
    except (TypeError, ValueError):
        configured = 2500
    return max(512, min(configured, 4096))


def _parse_provider_reset(value):
    """Parse provider reset headers such as 12.5s, 1m2.5s, or plain seconds."""
    if value is None:
        return None
    raw = str(value).strip().lower()
    try:
        return max(1.0, float(raw.rstrip("s")))
    except (TypeError, ValueError):
        pass

    import re
    minutes = re.search(r"([0-9]+(?:\.[0-9]+)?)m", raw)
    seconds = re.search(r"([0-9]+(?:\.[0-9]+)?)s", raw)
    if minutes or seconds:
        return max(1.0, (float(minutes.group(1)) * 60 if minutes else 0.0)
                   + (float(seconds.group(1)) if seconds else 0.0))
    return None


def _provider_retry_delay(exc, attempt):
    """Honor provider reset headers; otherwise use bounded exponential backoff."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", {}) or {}
    for header_name in (
        "retry-after",
        "x-ratelimit-reset-tokens",
        "x-ratelimit-reset-requests",
    ):
        delay = _parse_provider_reset(headers.get(header_name))
        if delay is not None:
            return min(max(delay + 1.0, 2.0), 120.0)
    return min(15.0 * (2 ** attempt), 60.0)


async def call_groq(api_key, model, prompt, json_mode=False):
    client = AsyncOpenAI(
        api_key=api_key,
        base_url="https://api.groq.com/openai/v1",
        timeout=120.0,
        max_retries=0
    )

    try:
        request_options = {
            "model": model,
            "messages": [
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            "temperature": 0.0,
            "max_completion_tokens": _groq_completion_token_limit()
        }
        if model.startswith("openai/gpt-oss-"):
            # Reduce hidden reasoning-token consumption so more of the bounded
            # completion budget remains available for the required JSON output.
            request_options["reasoning_effort"] = "low"
        if json_mode:
            # Groq's OpenAI-compatible JSON mode constrains framework responses
            # to a JSON object instead of free-form prose or Markdown.
            request_options["response_format"] = {"type": "json_object"}

        for attempt in range(MAX_RETRIES):
            try:
                response = await client.chat.completions.create(**request_options)
                choice = response.choices[0]
                content = choice.message.content
                finish_reason = getattr(choice, "finish_reason", None)

                if finish_reason == "length":
                    raise RuntimeError(
                        "Groq truncated the framework response at its output-token limit. "
                        "Reduce the source segment size or increase GROQ_MAX_COMPLETION_TOKENS."
                    )
                if not content or not content.strip():
                    raise RuntimeError("Groq returned an empty response.")

                return content.strip()

            except APIStatusError as exc:
                if exc.status_code == 429 and attempt < MAX_RETRIES - 1:
                    delay = _provider_retry_delay(exc, attempt)
                    logger.warning(
                        "Groq rate limit reached (429); retry %s/%s in %.1f seconds.",
                        attempt + 1,
                        MAX_RETRIES - 1,
                        delay,
                    )
                    await asyncio.sleep(delay)
                    continue
                if exc.status_code == 429:
                    logger.error(
                        "Groq rate limit persisted after %s attempts; trying configured fallback.",
                        MAX_RETRIES,
                    )
                raise

    finally:
        await client.close()


def _alternate_provider_config(primary_provider):
    """Resolve the alternate configured provider without changing saved AI settings."""
    if primary_provider == "groq":
        provider = "gemini"
        api_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("AI_API_KEY", "").strip()
        model = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()
    elif primary_provider == "gemini":
        provider = "groq"
        api_key = os.getenv("GROQ_API_KEY", "").strip() or os.getenv("AI_API_KEY", "").strip()
        model = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip()
    else:
        return None
    if not api_key or not model:
        return None
    return provider, api_key, model


async def _call_provider(provider, api_key, model, prompt, json_mode=False):
    if provider == "gemini":
        return await call_gemini(api_key, model, prompt, json_mode=json_mode)
    if provider == "groq":
        return await call_groq(api_key, model, prompt, json_mode=json_mode)
    raise ValueError(f"Unsupported AI provider: {provider}")


def _is_fallback_worthy(exc):
    """Fallback only for availability/quota/transport failures, not bad requests."""
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status in {408, 429, 500, 502, 503, 504}:
        return True
    if isinstance(exc, (APIConnectionError, TimeoutError, ConnectionError)):
        return True
    name = type(exc).__name__.lower()
    return any(token in name for token in ("timeout", "connection", "servererror", "resourceexhausted"))


async def generate_ai_response(prompt, organization_id=None, json_mode=False, allow_fallback=True):
    """Use the saved provider, retry transient limits, then fail over safely.

    A process-wide semaphore prevents concurrent requests from multiplying token
    bursts when multiple evaluations are submitted at the same time.
    """
    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty.")

    async with _AI_REQUEST_SEMAPHORE:
        provider, api_key, model = get_ai_config(organization_id)
        logger.info("AI request started | provider=%s | model=%s", provider, model)
        try:
            response_text = await _call_provider(provider, api_key, model, prompt.strip(), json_mode)
            if not response_text or not response_text.strip():
                raise RuntimeError("AI returned an empty response.")
            logger.info("AI request completed | provider=%s | model=%s", provider, model)
            return response_text.strip()
        except Exception as primary_error:
            if not allow_fallback:
                logger.exception("AI request failed; provider fallback is disabled for this evaluation.")
                raise RuntimeError(
                    f"{provider} evaluation request failed: {type(primary_error).__name__}: {str(primary_error)[:260]}"
                ) from primary_error
            if not _is_fallback_worthy(primary_error):
                logger.exception("AI request failed; error is not eligible for provider fallback.")
                raise RuntimeError(
                    f"{provider} request failed: {type(primary_error).__name__}: {str(primary_error)[:260]}"
                ) from primary_error

            fallback = _alternate_provider_config(provider)
            if not fallback:
                logger.exception("Primary AI provider failed and alternate provider is not configured.")
                raise RuntimeError(
                    f"{provider} failed ({type(primary_error).__name__}); alternate provider credentials/model are not configured."
                ) from primary_error

            fallback_provider, fallback_key, fallback_model = fallback
            logger.warning(
                "AI provider failover started | primary=%s | fallback=%s | model=%s | cause=%s",
                provider, fallback_provider, fallback_model, type(primary_error).__name__
            )
            try:
                response_text = await _call_provider(
                    fallback_provider, fallback_key, fallback_model, prompt.strip(), json_mode
                )
                if not response_text or not response_text.strip():
                    raise RuntimeError("Alternate AI provider returned an empty response.")
                logger.info("AI provider failover completed | provider=%s | model=%s", fallback_provider, fallback_model)
                return response_text.strip()
            except Exception as fallback_error:
                logger.exception("Both configured AI providers failed.")
                raise RuntimeError(
                    f"Primary {provider} failed ({type(primary_error).__name__}: {str(primary_error)[:160]}); "
                    f"fallback {fallback_provider} failed ({type(fallback_error).__name__}: {str(fallback_error)[:160]}). "
                    "The providers may be temporarily rate-limited or unavailable. Wait for the provider quota window to reset and retry."
                ) from fallback_error


async def generate_framework_ai_response(prompt, organization_id=None, allow_fallback=True):
    """Generate JSON; callers may disable provider switching for reproducible evaluations."""
    return await generate_ai_response(
        prompt,
        organization_id=organization_id,
        json_mode=True,
        allow_fallback=allow_fallback,
    )


# Backward compatibility for existing modules.
async def generate_gemini_response(prompt, organization_id=None):
    return await generate_ai_response(prompt, organization_id=organization_id)

