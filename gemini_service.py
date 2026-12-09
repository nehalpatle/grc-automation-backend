
import os

from google import genai


GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


async def generate_gemini_response(prompt: str) -> str:
    """
    Send a prompt to Gemini and return its text response.
    The API key is read from the server environment.
    """

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured on the server.")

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
            raise RuntimeError("Gemini returned an empty response.")

        return result

    except Exception as exc:
        # Do not expose API keys or internal credentials in error messages.
        raise RuntimeError(
            f"Gemini request failed: {type(exc).__name__}"
        ) from exc
