
import os
import logging

from google import genai

logger = logging.getLogger(__name__)

GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


async def generate_gemini_response(prompt: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        logger.error("GEMINI_API_KEY environment variable is missing.")
        raise RuntimeError("Gemini API key is not configured.")

    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty.")

    try:
        async with genai.Client(api_key=api_key).aio as client:
            response = await client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt.strip()
            )

        result = response.text

        if not result:
            logger.error("Gemini returned an empty response.")
            raise RuntimeError("Gemini returned an empty response.")

        return result

    except Exception as exc:
        logger.exception(
            "Gemini API request failed. Exception type: %s",
            type(exc).__name__
        )
        raise RuntimeError(
            f"Gemini request failed: {type(exc).__name__}"
        ) from exc
