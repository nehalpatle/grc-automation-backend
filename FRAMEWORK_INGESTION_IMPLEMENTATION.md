# VIGILANT Framework Ingestion API

VIGILANT supports framework ingestion without assuming a specific publisher, industry, jurisdiction or fixed hierarchy. The same preview and explicit-save pipeline is used for all source methods.

## Preview endpoint

`POST /api/v1/framework-ingestion/preview` (`multipart/form-data`)

Common fields:

- `source_method`: `builder`, `url`, `document` or `prompt`
- `framework_name`: optional framework name
- `framework_version`: optional edition/version
- `organization_id`: selected organization ID for an organization-owned framework

Method-specific fields:

- URL: `source_url`. The service retrieves the supplied public page and discovers relevant linked publications and downloadable documents.
- Document: `file` (PDF, DOCX, PPTX, XLSX, TXT, CSV, LOG, PNG, JPG, JPEG, WEBP or BMP).
- Prompt: `prompt_text` describing the framework or requirement domain. Public-web discovery returns candidate sources for analyst verification.
- Builder: `source_text` containing source material pasted by the analyst.

Long source material is split into bounded, overlapping segments for AI extraction and merged before the preview is returned. Each requirement must contain a source-verifiable evidence excerpt. Hierarchy nodes are represented as categories with parent relationships; the source's own levels and labels are preserved when identified. No fixed framework-specific hierarchy is assumed.

The preview response includes `categories`, `controls`, `sources`, `warnings`, `rejected_controls`, `review_required` and `saved_to_database: false`.

## Save endpoint

`POST /api/v1/framework-ingestion/save` (`application/json`)

Example payload shape:

```json
{
  "review_confirmed": true,
  "organization_id": 12,
  "framework_code": "EXAMPLE_FRAMEWORK",
  "framework_name": "Example Framework",
  "framework_description": "Framework description",
  "publisher": "Publisher",
  "version": "1.0",
  "source_method": "url",
  "source_url": "https://example.org/framework",
  "categories": [
    {
      "category_code": "GOV",
      "name": "Governance",
      "category_level": "Domain",
      "category_path": ["Governance"]
    },
    {
      "category_code": "GOV-01",
      "name": "Access Governance",
      "parent_category_code": "GOV",
      "category_path": ["Governance", "Access Governance"]
    }
  ],
  "controls": [
    {
      "original_reference": "GOV-01.1",
      "title": "Access approval",
      "statement": "Access must be approved.",
      "rule": "Access must be approved.",
      "operation": "Review access periodically.",
      "category_code": "GOV-01",
      "requirement_type": "control",
      "criticality": "medium",
      "source_clause": "GOV-01.1"
    }
  ]
}
```

`review_confirmed` must be `true`. A non-null `organization_id` creates an organization-owned framework and requires organization access. A null `organization_id` creates a global framework and is restricted to platform administrators. Framework, version, category, requirement and audit records are saved in one transaction. Imported requirements remain `validation_status = draft` pending separate human approval. Duplicate framework/version codes return HTTP 409 rather than overwriting existing records.

## AI configuration

Extraction uses the Gemini or Groq provider selected in AI Settings. The selected organization ID is passed to the AI service so organization-level provider/model overrides are honored, with the global configuration used when no override exists. API keys remain in environment variables and are not stored in the database.
