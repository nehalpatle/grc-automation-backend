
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
    Load the currently selected provider and model from Neon.
    API keys remain in backend environment variables.
    """

    try:
        # Lazy imports prevent circular imports.
        from database import SessionLocal
        from ai_config import get_or_create_setting

        with SessionLocal() as db:
            setting = get_or_create_setting(db)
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


async def call_gemini(api_key, model, prompt):
    client = genai.Client(api_key=api_key)

    async with client.aio as ai:
        response = await ai.models.generate_content(
            model=model,
            contents=prompt
        )

    if not response.text:
        raise RuntimeError("Gemini returned an empty response.")

    return response.text.strip()


async def call_groq(api_key, model, prompt):
    client = AsyncOpenAI(
        api_key=api_key,
        base_url="https://api.groq.com/openai/v1",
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
            raise RuntimeError("Groq returned an empty response.")

        return content.strip()

    finally:
        await client.close()


async def generate_ai_response(prompt):
    """
    Provider-independent AI response function.
    Uses the provider and model currently saved in Neon.
    """

    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty.")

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
                    api_key,
                    model,
                    prompt.strip()
                )

            elif provider == "groq":
                response_text = await call_groq(
                    api_key,
                    model,
                    prompt.strip()
                )

            else:
                raise ValueError(
                    f"Unsupported AI provider: {provider}"
                )

            if not response_text:
                raise RuntimeError("AI returned an empty response.")

            logger.info(
                "AI request completed | provider=%s | model=%s",
                provider,
                model
            )

            return response_text

        except errors.ServerError as exc:
            if exc.code == 503 and attempt < MAX_RETRIES - 1:
                delay = 2 ** (attempt + 1)

                logger.warning(
                    "Gemini temporarily unavailable. Retrying in %s seconds.",
                    delay
                )

                await asyncio.sleep(delay)
                continue

            logger.exception("Gemini API request failed")

            raise RuntimeError(
                f"Gemini request failed: {type(exc).__name__}"
            ) from exc

        except APIStatusError as exc:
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
                    "%s connection failed. Retrying in %s seconds.",
                    provider,
                    delay
                )

                await asyncio.sleep(delay)
                continue

            raise RuntimeError(
                f"{provider} connection failed."
            ) from exc

        except Exception as exc:
            logger.exception(
                "AI request failed | provider=%s",
                provider
            )

            raise RuntimeError(
                f"{provider} request failed: {type(exc).__name__}"
            ) from exc


# Backward compatibility for existing modules.
async def generate_gemini_response(prompt):
    return await generate_ai_response(prompt)
