# VIGILANT Backend Update

## Framework-neutral ingestion

- Removed the dedicated framework-specific catalog extraction branch. All frameworks now use the same configured Gemini/Groq extraction path.
- The extraction prompt discovers the hierarchy from the supplied source instead of assuming fixed levels or a particular publisher.
- Preview categories support arbitrary parent/child depth through category paths, parent names and parent codes.
- Save logic maps category references to the framework's own category records and ignores cyclic parent relationships.
- Control evidence excerpts continue to be verified against the retrieved or uploaded source before they appear in the verified controls list.
- Rule text is retained with the saved requirement statement; operational steps are stored separately as implementation guidance.

## URL retrieval and source discovery

- Analyst-supplied HTML pages are parsed for visible text and relevant linked publications.
- Relevant same-site links and direct downloadable documents are retrieved, subject to public-address validation and download limits.
- Supports PDF, DOCX, PPTX, XLSX, TXT, CSV, LOG and image sources where the existing evidence extraction service supports them.
- The URL preview now reports retrieved sources, failed linked resources and retrieval warnings.
- Prompt-based and framework-name discovery use the generic public-source research path; publisher authority and completeness remain subject to analyst verification.

## Long-source processing

- Source text is processed in overlapping AI segments and merged before preview.
- Current synchronous processing window: up to 180,000 extracted characters, split into at most nine segments of approximately 22,000 characters each.
- URL downloads and document uploads retain explicit size limits. A warning is returned when the source is truncated or linked sources fail.

## VIGILANT branding and compatibility

- Updated FastAPI application metadata, health responses, API name, README and ingestion documentation to VIGILANT.
- Removed organization-specific wording from the spreadsheet evaluator and changed generated workbook names to use the VIGILANT prefix.
- Preserved the existing evidence extraction, spreadsheet compliance evaluation, authentication, RBAC, organization, subsidiary, framework, assessment and regional-control modules.
- The supplied sample evaluation workbook remains included and is still parsed by the evaluator.

## Validation performed

- Python `compileall` syntax validation.
- Isolated helper tests for HTML link discovery, linked-source bundling, generic publisher handling, source chunking, merge/deduplication and framework-neutral prompts.
- Spreadsheet parsing checks against the supplied sample workbook and a generic `Framework Version` workbook.

A live FastAPI startup, database migration/connection, and live Gemini/Groq API call were not run in this build environment. Those must be verified with the deployment's actual environment variables, database and provider credentials.

## Current limitations

- URL crawling is static HTML parsing; JavaScript-rendered pages may require a direct downloadable publication URL.
- URL retrieval follows one layer of relevant linked resources, with a maximum of six linked resources per analyst-supplied page.
- Framework-name and prompt discovery currently use a public search RSS feed. Search coverage can vary; an analyst-provided publisher URL or document is the preferred source when available.
- Large source sets exceeding the 180,000-character processing window require additional ingestion/job orchestration work rather than being silently represented as complete.
