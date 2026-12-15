# VIGILANT Framework Ingestion – JSON and Retrieval Diagnostics Update

This update addresses the invalid-JSON failure seen during URL-based framework preview.

## Changes

1. **Structured JSON responses for framework extraction**
   - Groq framework requests use OpenAI-compatible JSON object mode.
   - Gemini framework requests ask the API for `application/json` output.
   - Other AI workflows continue using their existing response mode.

2. **Framework-local JSON recovery**
   - Framework ingestion first uses the existing shared JSON parser.
   - If parsing fails, it uses `json-repair` to recover JSON syntax where possible.
   - Recovered responses receive a warning in the preview so an analyst knows to inspect the extracted records.
   - The shared `evidence_checker.parse_ai_json` implementation is not changed.

3. **Truncation detection**
   - Groq responses ending with `finish_reason=length` now raise a clear error instead of being treated as complete output.

4. **URL retrieval diagnostics**
   - Linked-source retrieval failures now log and return a short reason, rather than only the exception type.
   - A failed linked page does not silently become framework content.

5. **Existing source verification remains in place**
   - A control still needs a title, statement, and a verbatim evidence excerpt verified against retrieved source text before it appears as a verified control in the preview.
   - Preview remains unsaved and requires analyst review/approval.

## Install/update dependencies

From the backend project directory, with the virtual environment active:

```powershell
python -m pip install -r requirements.txt
```

The added dependency is `json-repair`.

## Restart backend

```powershell
python -m uvicorn main:app --reload --host 127.0.0.1 --port 8005
```

## Retest

Use the same official framework URL again. If URL retrieval still fails, inspect the `failed_sources` reason and backend log detail. If the AI response is truncated, lower `AI_CHUNK_SIZE` or increase `GROQ_MAX_COMPLETION_TOKENS` cautiously, taking the configured Groq TPM limit into account.

## Scope

- No database schema or migration changes.
- No `.env` file or API keys are included.
- No changes to the shared evidence-checker parser.
- Existing organization, framework, assessment, and regional-control modules are retained.

## Validation performed for this package

- Python `compileall` syntax check completed successfully.
- Live Groq/Gemini API calls and live public-URL retrieval were not run in this build environment.
