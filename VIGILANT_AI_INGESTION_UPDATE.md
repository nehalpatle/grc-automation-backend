# VIGILANT AI Framework Ingestion Update

## Changes in this package

- Reduced framework AI source segments from 22,000 to 5,000 characters, with 350-character overlap, to reduce Groq request token pressure.
- Removed the fixed nine-segment processing ceiling. All text within the existing 180,000-character processing limit is now segmented for extraction.
- Kept the existing 180,000-character source limit and existing warning when a larger source is truncated.
- Added a bounded Groq completion budget (`GROQ_MAX_COMPLETION_TOKENS`, default 2,500; allowed range 512–4,096).
- Added Groq `429` retry handling using `Retry-After` / token-reset headers where available. `413` requests are not retried because the request itself must be reduced; framework extraction can then use the configured Gemini fallback.
- Uses low reasoning effort for the configured `openai/gpt-oss-*` Groq models to reserve more of the completion budget for structured extraction output.
- Updated the example Gemini fallback model to `gemini-3.5-flash-lite`.
- Preserves duplicate-looking extracted control records so the existing analyst-review duplicate detection can flag them instead of silently merging them.
- Preserved source-evidence verification, preview-only extraction, analyst review, and explicit save/approval behavior.

## Configuration

The `.env.example` file documents:

```env
GROQ_MAX_COMPLETION_TOKENS=2500
GEMINI_MODEL=gemini-3.5-flash-lite
```

Keep your existing `.env` file and secrets. Do not replace it with `.env.example`. Confirm that your local `.env` has the Gemini model set to `gemini-3.5-flash-lite` if you want that model used for fallback.

## Validation performed

- Python syntax compilation completed successfully for the backend source files.
- The chunk splitter was exercised with a source requiring more than nine segments; it continued through the final segment.
- The merge function was checked to confirm that duplicate-looking control records remain separate for analyst review.

A live provider extraction was not run because this package does not include API credentials.
