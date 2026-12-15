import asyncio
import os
from dotenv import load_dotenv
from google import genai

load_dotenv()

api_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("AI_API_KEY", "").strip()

if not api_key:
    raise RuntimeError("Gemini API key was not found.")

async def main():
    client = genai.Client(api_key=api_key)

    async with client.aio as ai:
        response = await ai.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents="Reply with exactly: VIGILANT GEMINI TEST SUCCESS"
        )

    print("MODEL TEST RESPONSE:")
    print(response.text)

asyncio.run(main())
