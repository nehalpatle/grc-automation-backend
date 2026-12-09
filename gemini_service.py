
import os
import asyncio
import logging

from google import genai
from google.genai import errors

from openai import AsyncOpenAI, APIStatusError, APIConnectionError

logger = logging.getLogger(__name__)

MAX_RETRIES = 3


def get_ai_config():
    """
    Read provider configuration from environment variables.
    Supports Gemini, Groq and OpenRouter.
    """

    provider = os.getenv("AI_PROVIDER", "gemini").strip().lower()

    # Generic settings take priority.
    api_key = os.getenv("AI_API_KEY", "").strip()
    model = os.getenv("AI_MODEL", "").strip()

    # Backward compatibility with existing Gemini settings.
    if provider == "gemini":
        api_key = api_key or os.getenv("GEMINI_API_KEY", "").strip()
        model = model or os.getenv(
            "GEMINI_MODEL", "gemini-3.8-flash"
        )

    elif provider == "groq":
        api_key = api_key or os.getenv("GROQ_API_KEY", "").strip()
        model = model or os.getenv("GROQ_MODEL", "").strip()

    elif provider == "openrouter":
        api_key = api_key or os.getenv(
            "OPENROUTER_API_KEY", ""
        ).strip()
        model = model or os.getenv("OPENROUTER_MODEL", "").strip()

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


async def call_gemini(api_key, model, prompt):
    client = genai.Client(api_key=api_key)

    async with client.aio as ai:
        response = await ai.models.generate_content(
            model=model,
            contents=prompt
        )

    return response.text


async def call_openai_compatible(provider, api_key, model, prompt):

    if provider == "groq":
        base_url = "https://api.groq.com/openai/v1"

    elif provider == "openrouter":
        base_url = "https://openrouter.ai/api/v1"

    else:
        raise ValueError("Invalid OpenAI-compatible provider")

    client = AsyncOpenAI(
        api_key=api_key,
        base_url=base_url,
        timeout=120.0,
        max_retries=0
    )

    try:
        response = await client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.1
        )

        content = response.choices[0].message.content

        if not content or not content.strip():
            raise RuntimeError(
                f"{provider} returned an empty response"
            )

        return content.strip()

    finally:
        await client.close()


async def generate_ai_response(prompt):
    """
    Provider-independent AI response function.
    """

    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty")

    provider, api_key, model = get_ai_config()

    for attempt in range(MAX_RETRIES):

        try:
            logger.info(
                "AI request started | provider=%s | model=%s",
                provider,
                model
            )

            if provider == "gemini":
                response_text = await call_gemini(
                    api_key, model, prompt.strip()
                )

            else:
                response_text = await call_openai_compatible(
                    provider, api_key, model, prompt.strip()
                )

            if not response_text or not response_text.strip():
                raise RuntimeError("AI returned an empty response")

            logger.info(
                "AI request completed | provider=%s",
                provider
            )

            return response_text.strip()

        except errors.ServerError as exc:
            if exc.code == 503 and attempt < MAX_RETRIES - 1:
                delay = 2 ** (attempt + 1)

                logger.warning(
                    "Gemini temporarily unavailable. Retrying in %s seconds",
                    delay
                )

                await asyncio.sleep(delay)
                continue

            logger.exception("Gemini API request failed")
            raise RuntimeError(
                f"Gemini request failed: {type(exc).__name__}"
            ) from exc

        except APIStatusError as exc:
            # Do not retry quota or rate-limit errors.
            logger.error(
                "%s API returned HTTP %s",
                provider,
                exc.status_code
            )

            raise RuntimeError(
                f"{provider} request failed with HTTP {exc.status_code}"
            ) from exc

        except APIConnectionError as exc:
            if attempt < MAX_RETRIES - 1:
                delay = 2 ** (attempt + 1)
                logger.warning(
                    "%s connection failed. Retrying in %s seconds",
                    provider,
                    delay
                )
                await asyncio.sleep(delay)
                continue

            raise RuntimeError(
                f"{provider} connection failed"
            ) from exc

        except Exception as exc:
            logger.exception(
                "AI request failed | provider=%s",
                provider
            )

            raise RuntimeError(
                f"{provider} request failed: {type(exc).__name__}"
            ) from exc


# Backward-compatible function:
# Existing modules can continue importing this function.
async def generate_gemini_response(prompt):
    return await generate_ai_response(prompt)
