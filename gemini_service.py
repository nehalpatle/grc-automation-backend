
import os
import asyncio
import logging

from google import genai
from google.genai import errors

logger = logging.getLogger(__name__)

GEMINI_MODEL = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.8-flash"
)

MAX_RETRIES = 3


async def generate_gemini_response(prompt: str) -> str:

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("Gemini API key is not configured.")

    if not prompt or not prompt.strip():
        raise ValueError("Prompt cannot be empty.")

    client = genai.Client(api_key=api_key)

    try:
        async with client.aio as ai:

            for attempt in range(MAX_RETRIES):

                try:
                    logger.info(
                        "Sending request to Gemini. Attempt %s/%s",
                        attempt + 1,
                        MAX_RETRIES
                    )

                    response = await ai.models.generate_content(
                        model=GEMINI_MODEL,
                        contents=prompt.strip()
                    )

                    if not response.text:
                        raise RuntimeError(
                            "Gemini returned an empty response."
                        )

                    logger.info("Gemini request successful.")
                    return response.text

                except errors.ServerError as exc:

                    if exc.code == 503 and attempt < MAX_RETRIES - 1:
                        delay = 2 ** (attempt + 1)

                        logger.warning(
                            "Gemini temporarily unavailable. "
                            "Retrying in %s seconds.",
                            delay
                        )

                        await asyncio.sleep(delay)
                        continue

                    raise

    except Exception as exc:
        logger.exception(
            "Gemini API failed: %s",
            type(exc).__name__
        )

        raise RuntimeError(
            f"Gemini request failed: {type(exc).__name__}"
        ) from exc
