import asyncio
import logging
import re
from collections import Counter
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from database import get_db
from evidence_checker import extract_evidence, parse_ai_json
from gemini_service import generate_framework_ai_response
from models import (
    User, Framework, FrameworkVersion, FrameworkCategory,
    FrameworkRequirement, FrameworkRequirementAudit,
)
from services.permission_service import require_permission
from services.framework_research_service import (
    research_framework, research_prompt_sources, retrieve_user_url,
)
from services.organization_access_service import (
    is_platform_admin,
    require_organization_access,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/framework-ingestion",
    tags=["Framework Ingestion"],
)

MAX_FILE_SIZE = 40 * 1024 * 1024
MAX_TEXT_LENGTH = 1000000
# Smaller segments keep prompt + completion usage within typical Groq TPM limits.
AI_CHUNK_SIZE = 7000
AI_CHUNK_OVERLAP = 0

SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".pptx", ".xlsx",
    ".txt", ".csv", ".log",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp",
}


def normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "")).strip().casefold()


def parse_framework_ai_json(response):
    """Parse framework JSON, using a conservative syntax-repair fallback.

    This helper is intentionally local to framework ingestion. The shared
    evidence-checker parser and its existing callers remain unchanged.
    """
    try:
        parsed = parse_ai_json(response)
    except (ValueError, TypeError) as original_error:
        try:
            from json_repair import repair_json
            parsed = repair_json(response, return_objects=True)
        except Exception as repair_error:
            raise ValueError(
                "AI response was not valid JSON and automatic syntax repair failed."
            ) from repair_error

        if not isinstance(parsed, dict):
            raise ValueError(
                "AI response could not be repaired into a JSON object."
            ) from original_error

        warnings = parsed.get("warnings")
        if not isinstance(warnings, list):
            warnings = []
            parsed["warnings"] = warnings
        warning = (
            "The AI response required JSON syntax repair. Review every extracted "
            "category and control against the cited source before approval."
        )
        if warning not in warnings:
            warnings.append(warning)
        logger.warning("Framework AI response required local JSON syntax repair.")
        return parsed

    if not isinstance(parsed, dict):
        raise ValueError("AI returned a JSON value that is not an object.")
    return parsed


def validate_evidence_excerpt(control, source_text):
    excerpt = control.get("evidence_excerpt")

    if not isinstance(excerpt, str) or len(excerpt.strip()) < 12:
        return False

    return normalize_text(excerpt) in normalize_text(source_text)


def build_extraction_prompt(
    framework_name,
    source_text,
    source_filename,
    source_url,
):
    return f"""
You are the source-grounded framework ingestion engine for VIGILANT, a
multi-organization GRC platform. You must work with ANY framework, standard,
regulation, policy set, control catalogue or industry-specific requirement set.
Do not assume a particular publisher, industry, country or framework structure.

FRAMEWORK NAME:
{framework_name or "Not specified"}

SOURCE FILENAME:
{source_filename or "Not supplied"}

SOURCE URL:
{source_url or "Not supplied"}

SOURCE CONTENT:
---------------- SOURCE START ----------------
{source_text}
---------------- SOURCE END ----------------

EXTRACTION REQUIREMENTS:

1. Extract only information explicitly supported by the supplied source.
   Never invent, assume, complete or generate missing requirements.
2. Discover the hierarchy used by THIS source. It may use domains, pillars,
   functions, sections, parts, principles, clauses, categories, subcategories,
   control families, controls, safeguards, requirements or another structure.
   Preserve the source's terminology and order. Do not force unused levels.
3. Return each hierarchy node in "categories". Use parent_category or
   parent_category_code to connect each node to its direct parent. Use
   category_level to describe the source's own level when identifiable.
   category_path should be an ordered array from the top-level node to this
   node. Preserve original identifiers in category_code.
4. Return actual controls, safeguards, clauses or requirements in "controls".
   A heading, summary, objective, category count or expected count is not a
   control unless the source states an actionable or assessable requirement.
5. Preserve original wording and identifiers. Do not rewrite a requirement in
   a way that changes its meaning. Do not invent IDs, legal obligations,
   citations, page numbers or control references. For spreadsheet sources, each
   source row is a candidate record: return source_row when a row number is
   present, and do not split one row into multiple controls unless it contains
   clearly distinct control identifiers.
6. For every control, include an exact verbatim evidence_excerpt copied from
   THIS source segment, between 12 and 500 characters. The excerpt must
   directly support the extracted statement. If no verifiable excerpt exists,
   do not return that control.
7. Keep separately labelled rule text, operational steps and implementation
   guidance in their respective fields. Do not combine rule and operation.
8. Map each control to category_name and, where available, category_code and
   category_path. If the source has no category structure, use null.
9. Keep source_page and source_clause only when explicitly available.
10. Preserve duplicate-looking entries and flag them; do not silently remove.
    Do not create extra controls by splitting descriptions, examples, guidance,
    risk statements, or sub-bullets that belong to an existing control row.
11. Use criticality values critical, high, medium or low. If not specified,
    use medium and set criticality_source to not_specified.
12. If this segment contains only part of the framework, extract what is
    present and add a warning that coverage may be incomplete. Do not infer
    content from a table of contents or a referenced but unavailable document.

Return ONLY valid JSON. Do not use Markdown fences.

Required JSON structure:
{{
  "framework_name": "name or null",
  "framework_description": "description or null",
  "publisher": "publisher or null",
  "version": "version or null",
  "categories": [
    {{
      "category_code": "original identifier or null",
      "name": "exact hierarchy node name",
      "description": "source-supported description or null",
      "category_level": "source terminology or null",
      "parent_category": "direct parent name or null",
      "parent_category_code": "direct parent identifier or null",
      "category_path": ["top level", "...", "this node"]
    }}
  ],
  "controls": [
    {{
      "original_reference": "original requirement identifier or null",
      "title": "requirement title",
      "statement": "actual source requirement statement",
      "rule": "separately labelled rule text or null",
      "operation": "separately labelled operational steps or null",
      "description": "source-supported description or null",
      "implementation_guidance": "source-supported guidance or null",
      "category_name": "direct category name or null",
      "category_code": "direct category identifier or null",
      "category_path": ["top level", "...", "direct category"],
      "requirement_type": "source terminology or general",
      "criticality": "medium",
      "criticality_source": "explicit or not_specified",
      "applicability": null,
      "source_page": null,
      "source_clause": null,
      "source_row": null,
      "evidence_excerpt": "verbatim source excerpt"
    }}
  ],
  "warnings": [],
  "source_observations": []
}}

If the source contains no actual requirements, return an empty controls array.
Do not return sample, illustrative, recommended or model-generated controls.
"""


def split_source_text(text, chunk_size=AI_CHUNK_SIZE, overlap=AI_CHUNK_OVERLAP):
    """Split long sources into bounded overlapping segments without dropping text."""
    value = (text or "").strip()
    if not value:
        return []
    if len(value) <= chunk_size:
        return [value]

    chunks = []
    start = 0
    length = len(value)
    # Process every segment of the accepted source text; never stop at a
    # fixed chunk count and silently omit the remainder.
    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            boundary = max(
                value.rfind("\n", start + int(chunk_size * 0.60), end),
                value.rfind(". ", start + int(chunk_size * 0.60), end),
            )
            if boundary > start:
                end = boundary + 1
        chunk = value[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        start = max(start + 1, end - overlap)

    return chunks


async def extract_source_segment(
    source_chunk,
    framework_name,
    source_filename,
    source_url,
    organization_id,
    segment_label,
    depth=0,
):
    """Extract one segment, recursively reducing it when the model truncates or returns invalid JSON."""
    chunk_prompt = build_extraction_prompt(
        framework_name=framework_name,
        source_text=source_chunk,
        source_filename=source_filename,
        source_url=source_url,
    )
    chunk_prompt += (
        f"\n\nSOURCE SEGMENT: {segment_label}. "
        "Extract only content present in this segment. Do not assume this segment is the complete framework."
    )

    try:
        ai_response = await generate_framework_ai_response(
            chunk_prompt,
            organization_id=organization_id,
        )
        parsed = parse_framework_ai_json(ai_response)
        if not isinstance(parsed, dict):
            raise ValueError("AI returned an invalid JSON object.")
        return [parsed]
    except Exception as exc:
        error_text = str(exc).lower()
        retryable = (
            "json" in error_text
            or "truncat" in error_text
            or "token limit" in error_text
            or "output-token" in error_text
            or "invalid json" in error_text
            or "not valid json" in error_text
            or "rate limit" in error_text
            or "429" in error_text
            or "tpm" in error_text
        )
        if not retryable or depth >= 4 or len(source_chunk) <= 1000:
            raise

        next_size = max(800, len(source_chunk) // 2)
        smaller_segments = split_source_text(
            source_chunk,
            chunk_size=next_size,
            overlap=min(120, max(40, next_size // 12)),
        )
        if len(smaller_segments) < 2:
            midpoint = len(source_chunk) // 2
            smaller_segments = [
                source_chunk[:midpoint].strip(),
                source_chunk[max(0, midpoint - 80):].strip(),
            ]
            smaller_segments = [part for part in smaller_segments if part]

        if len(smaller_segments) < 2:
            raise

        logger.warning(
            "Retrying framework source segment at a smaller size | label=%s | chars=%s | depth=%s | reason=%s",
            segment_label,
            len(source_chunk),
            depth + 1,
            type(exc).__name__,
        )
        results = []
        for child_index, child in enumerate(smaller_segments, start=1):
            results.extend(await extract_source_segment(
                child,
                framework_name,
                source_filename,
                source_url,
                organization_id,
                f"{segment_label}.{child_index}",
                depth + 1,
            ))
        for item in results:
            warnings = item.setdefault("warnings", [])
            if isinstance(warnings, list):
                warning = "This source segment was split into smaller segments after an incomplete or invalid AI response."
                if warning not in warnings:
                    warnings.append(warning)
        return results


def merge_extraction_results(results):
    """Merge per-segment AI results while retaining source-backed records."""
    merged = {
        "framework_name": None,
        "framework_description": None,
        "publisher": None,
        "version": None,
        "categories": [],
        "controls": [],
        "warnings": [],
        "source_observations": [],
    }
    category_index = {}

    def add_unique(target, values):
        for value in values if isinstance(values, list) else []:
            text_value = str(value).strip()
            if text_value and text_value not in target:
                target.append(text_value)

    def merge_record(index, target, record):
        for key, value in record.items():
            if value not in (None, "", [], {}):
                if target.get(key) in (None, "", [], {}):
                    target[key] = value

    for result in results:
        if not isinstance(result, dict):
            continue
        for key in ("framework_name", "framework_description", "publisher", "version"):
            if not merged[key] and result.get(key):
                merged[key] = result[key]
        add_unique(merged["warnings"], result.get("warnings"))
        add_unique(merged["source_observations"], result.get("source_observations"))

        for record in result.get("categories", []) if isinstance(result.get("categories"), list) else []:
            if not isinstance(record, dict):
                continue
            code = normalize_text(record.get("category_code"))
            path = record.get("category_path")
            if isinstance(path, list):
                path_key = normalize_text(" > ".join(str(part) for part in path))
            else:
                path_key = normalize_text(path)
            parent = normalize_text(record.get("parent_category") or record.get("parent_category_code"))
            name = normalize_text(record.get("name") or record.get("category_name"))
            key = (
                "path:" + path_key if path_key
                else ("code:" + code + "|parent:" + parent if code
                      else "node:" + parent + "/" + name)
            )
            if not key or key.endswith("/"):
                continue
            if key not in category_index:
                category_index[key] = dict(record)
                merged["categories"].append(category_index[key])
            else:
                merge_record(category_index, category_index[key], record)

        for record in result.get("controls", []) if isinstance(result.get("controls"), list) else []:
            if not isinstance(record, dict):
                continue
            # Preserve every source-backed control record. Overlapping chunks
            # and genuinely similar controls are flagged later for analyst review.
            merged["controls"].append(dict(record))

    return merged


@router.post("/preview")
async def preview_framework_ingestion(
    source_method: str = Form(...),
    framework_name: str = Form(default=""),
    framework_version: str = Form(default=""),
    source_text: str = Form(default=""),
    prompt_text: str = Form(default=""),
    source_url: str = Form(default=""),
    organization_id: int | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(
        require_permission("frameworks.manage")
    ),
):
    if source_method not in {"builder", "document", "url", "prompt"}:
        raise HTTPException(
            status_code=400,
            detail="Source method must be builder, document, url or prompt.",
        )

    if organization_id is not None:
        require_organization_access(
            db,
            current_user,
            organization_id,
        )
    research_sources = []
    research_warnings = []
    research_failures = []

    if source_method != "document" and file is not None:
        raise HTTPException(
            status_code=400,
            detail="File uploads are accepted only in Document Upload mode.",
        )
    if source_method == "prompt" and not (prompt_text or source_text or framework_name).strip():
        raise HTTPException(
            status_code=400,
            detail="Enter a prompt describing the framework or controls to discover.",
        )

    if source_method == "url" and source_url.strip():
        try:
            fetched = await asyncio.to_thread(
                retrieve_user_url, source_url.strip()
            )
        except Exception as exc:
            logger.exception("Analyst-provided framework URL retrieval failed.")
            raise HTTPException(
                status_code=502,
                detail=f"Unable to retrieve the supplied URL: {type(exc).__name__}: {str(exc)[:220]}",
            )
        source_text = fetched["text"]
        source_url = fetched["url"]
        research_sources = fetched.get("sources", [{
            "title": fetched["title"],
            "url": fetched["url"],
            "characters_retrieved": fetched["characters_retrieved"],
        }])
        research_warnings.extend(fetched.get("warnings", []))
        research_failures.extend(fetched.get("failed_sources", []))

    if source_method == "prompt":
        discovery_prompt = (prompt_text or source_text or framework_name).strip()
        try:
            research = await research_prompt_sources(
                discovery_prompt, framework_version
            )
        except Exception as exc:
            logger.exception("Prompt-based framework discovery failed.")
            raise HTTPException(
                status_code=502,
                detail=f"Prompt-based source discovery failed: {type(exc).__name__}: {str(exc)[:220]}",
            )
        research_sources = research.get("sources", [])
        research_warnings = research.get("warnings", [])
        research_failures = research.get("failed_sources", [])
        if not research.get("source_text", "").strip():
            return {
                "status": "retrieval_failed",
                "saved_to_database": False,
                "source_method": source_method,
                "organization_id": organization_id,
                "framework_name": framework_name or discovery_prompt,
                "sources": research_sources,
                "failed_sources": research_failures,
                "categories": [],
                "controls": [],
                "rejected_controls": [],
                "warnings": research_warnings,
                "source_observations": [],
                "review_required": True,
            }
        source_text = research["source_text"]
        if not source_url.strip() and research_sources:
            source_url = research_sources[0].get("url", "")
        framework_name = framework_name.strip() or discovery_prompt[:200]

    if source_method == "builder" and file is not None:
        raise HTTPException(
            status_code=400,
            detail="AI-Assisted Builder accepts pasted text, not a file.",
        )

    if source_method == "document" and file is None:
        raise HTTPException(
            status_code=400,
            detail="Please upload a document.",
        )

    if (
        source_method == "url"
        and file is None
        and not source_text.strip()
    ):
        try:
            research = await research_framework(
                framework_name,
                framework_version,
            )
        except Exception as exc:
            logger.exception("Framework source research failed.")
            raise HTTPException(
                status_code=502,
                detail=f"Framework source research failed: {type(exc).__name__}: {str(exc)[:220]}",
            )

        research_sources = research.get("sources", [])
        research_warnings = research.get("warnings", [])
        research_failures = research.get("failed_sources", [])

        if (
            research.get("status") != "sources_retrieved"
            or not research.get("source_text", "").strip()
        ):
            return {
                "status": "retrieval_failed",
                "saved_to_database": False,
                "source_method": source_method,
                "organization_id": organization_id,
                "framework_name": framework_name,
                "version": framework_version or None,
                "sources": research_sources,
                "failed_sources": research_failures,
                "categories": [],
                "controls": [],
                "rejected_controls": [],
                "warnings": research_warnings,
                "source_observations": [],
                "review_required": True,
            }

        source_text = research["source_text"]
        if not source_url.strip() and research_sources:
            source_url = research_sources[0].get("url", "")

    extracted = {
        "text": source_text.strip(),
        "readability": "Text Extracted",
        "note": "",
        "ocr_confidence": None,
    }

    source_filename = None

    if file is not None:
        source_filename = Path(file.filename or "").name
        extension = Path(source_filename).suffix.lower()

        if extension not in SUPPORTED_EXTENSIONS:
            raise HTTPException(
                status_code=415,
                detail=f"Unsupported file extension: {extension or 'unknown'}.",
            )

        content = await file.read(MAX_FILE_SIZE + 1)

        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail="File exceeds the 15 MB upload limit.",
            )

        if not content:
            raise HTTPException(
                status_code=400,
                detail="The uploaded file is empty.",
            )

        extracted = extract_evidence(source_filename, content)

        if extracted.get("readability") not in {
            "Text Extracted",
        }:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "The document could not be reliably extracted.",
                    "readability": extracted.get("readability"),
                    "note": extracted.get("note"),
                },
            )

        if source_text.strip():
            raise HTTPException(
                status_code=400,
                detail="Provide either a document or pasted text, not both.",
            )

    text_content = (extracted.get("text") or "").strip()

    if not text_content:
        raise HTTPException(
            status_code=422,
            detail="No readable source content was found.",
        )

    text_content = text_content[:MAX_TEXT_LENGTH]

    source_chunks = split_source_text(text_content)
    if not source_chunks:
        raise HTTPException(status_code=422, detail="No readable source segments were found.")

    chunk_results = []
    try:
        for chunk_index, source_chunk in enumerate(source_chunks, start=1):
            segment_results = await extract_source_segment(
                source_chunk=source_chunk,
                framework_name=framework_name.strip(),
                source_filename=source_filename,
                source_url=source_url.strip(),
                organization_id=organization_id,
                segment_label=f"{chunk_index} of {len(source_chunks)}",
            )
            chunk_results.extend(segment_results)
        result = merge_extraction_results(chunk_results)
    except Exception as exc:
        logger.exception("Framework ingestion preview failed.")
        raise HTTPException(
            status_code=502,
            detail=f"AI extraction failed while processing the source: {type(exc).__name__}: {str(exc)[:220]}",
        )

    if not isinstance(result, dict):
        raise HTTPException(
            status_code=502,
            detail="AI returned an invalid preview structure.",
        )

    categories = result.get("categories", [])
    controls = result.get("controls", [])
    warnings = result.get("warnings", [])
    observations = result.get("source_observations", [])

    if not isinstance(warnings, list):
        warnings = ["AI returned invalid warning data."]

    if not isinstance(categories, list):
        categories = []
        warnings.append("Category extraction returned an invalid structure.")

    if not isinstance(controls, list):
        controls = []
        warnings.append("Control extraction returned an invalid structure.")

    if not isinstance(observations, list):
        observations = []

    verified_controls = []
    rejected_controls = []

    for index, control in enumerate(controls):
        if not isinstance(control, dict):
            rejected_controls.append({
                "index": index,
                "reason": "Control record is not a JSON object.",
            })
            continue

        title = str(control.get("title") or "").strip()
        statement = str(
            control.get("statement") or control.get("rule") or ""
        ).strip()

        if not title or not statement:
            rejected_controls.append({
                "index": index,
                "reason": "Control title or requirement statement is missing.",
            })
            continue

        if not validate_evidence_excerpt(control, text_content):
            rejected_controls.append({
                "index": index,
                "reason": (
                    "Supporting excerpt is missing or could not be "
                    "verified against the supplied source."
                ),
            })
            continue

        control["title"] = title
        control["statement"] = statement
        # Keep rule, operation and implementation guidance as distinct fields.
        control["rule"] = str(control.get("rule") or "").strip() or None
        operation_value = control.get("operation") or control.get("operations")
        if isinstance(operation_value, list):
            operation_value = "\n".join(str(item) for item in operation_value)
        control["operation"] = str(operation_value or "").strip() or None
        control["implementation_guidance"] = (
            str(control.get("implementation_guidance") or "").strip() or None
        )
        control["preview_status"] = "needs_analyst_review"
        verified_controls.append(control)

    # Chunk boundaries previously repeated the same control in adjacent chunks.
    # Reconcile exact repeats by source reference + normalized statement. Keep
    # distinct statements even when a framework reuses a reference.
    duplicate_keys = Counter()
    duplicate_indices = []
    deduplicated_controls = []
    exact_seen = set()

    for index, control in enumerate(verified_controls):
        reference = normalize_text(control.get("original_reference"))
        title = normalize_text(control.get("title"))
        statement_key = normalize_text(control.get("statement"))
        row_value = normalize_text(control.get("source_row"))
        identity = (f"row:{row_value}" if row_value else f"ref:{reference}" if reference else f"title:{title}")
        exact_key = (identity, statement_key)
        if exact_key in exact_seen:
            duplicate_indices.append(index)
            continue
        exact_seen.add(exact_key)
        duplicate_keys[identity] += 1
        control["possible_duplicate"] = duplicate_keys[identity] > 1
        if control["possible_duplicate"]:
            duplicate_indices.append(len(deduplicated_controls))
        deduplicated_controls.append(control)

    verified_controls = deduplicated_controls

    if rejected_controls:
        warnings.append(
            f"{len(rejected_controls)} control record(s) were excluded "
            "because their source evidence could not be verified."
        )

    if duplicate_indices:
        warnings.append(
            f"{len(duplicate_indices)} duplicate or reused-reference record(s) "
            "were identified for analyst review. Exact repeats from overlapping "
            "source segments were merged without changing distinct requirements."
        )

    if not verified_controls:
        warnings.append(
            "No verifiable control requirements were extracted. "
            "Category names or expected counts alone are not controls."
        )

    if research_warnings:
        warnings.extend(research_warnings)
    if len((extracted.get("text") or "").strip()) > MAX_TEXT_LENGTH:
        warnings.append(
            "The source exceeded the configured processing limit and was truncated before AI extraction."
        )

    return {
        "status": "preview_ready",
        "saved_to_database": False,
        "source_method": source_method,
        "organization_id": organization_id,
        "framework_name": (
            result.get("framework_name")
            or framework_name.strip()
            or None
        ),
        "framework_description": result.get("framework_description"),
        "publisher": result.get("publisher"),
        "version": result.get("version"),
        "source_url": source_url.strip() or None,
        "sources": research_sources,
        "failed_sources": research_failures,
        "source_filename": source_filename,
        "extraction": {
            "readability": extracted.get("readability"),
            "note": extracted.get("note"),
            "ocr_confidence": extracted.get("ocr_confidence"),
            "characters_processed": len(text_content),
        },
        "categories": categories,
        "controls": verified_controls,
        "rejected_controls": rejected_controls,
        "warnings": warnings,
        "source_observations": observations,
        "review_required": True,
    }







class FrameworkIngestionSaveRequest(BaseModel):
    review_confirmed: bool = False
    organization_id: int | None = Field(default=None, gt=0)
    framework_code: str | None = Field(default=None, max_length=50)
    framework_name: str = Field(min_length=1, max_length=200)
    framework_description: str | None = None
    publisher: str | None = Field(default=None, max_length=200)
    version: str = Field(default="1.0", min_length=1, max_length=80)
    source_method: Literal["builder", "document", "url", "prompt"] = "builder"
    source_url: str | None = Field(default=None, max_length=1000)
    source_filename: str | None = Field(default=None, max_length=500)
    categories: list[dict] = Field(default_factory=list)
    controls: list[dict] = Field(default_factory=list)


def _framework_code(value: str) -> str:
    code = re.sub(r"[^A-Za-z0-9]+", "_", (value or "").strip()).strip("_").upper()
    return (code or "FRAMEWORK")[:50]


def _category_code(item: dict, index: int) -> str:
    raw = item.get("category_code") or item.get("category_id") or item.get("code") or item.get("name") or f"CATEGORY_{index + 1}"
    code = re.sub(r"[^A-Za-z0-9]+", "_", str(raw)).strip("_").upper()
    return (code or f"CATEGORY_{index + 1}")[:80]


@router.post("/save", status_code=201)
def save_framework_ingestion(
    request: FrameworkIngestionSaveRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_permission("frameworks.manage")),
):
    """Persist an analyst-reviewed preview. AI previews never save automatically."""
    if not request.review_confirmed:
        raise HTTPException(
            status_code=400,
            detail="Confirm analyst review before adding this framework to the database.",
        )
    if not request.controls:
        raise HTTPException(status_code=422, detail="At least one control is required.")

    if request.organization_id is None:
        if not is_platform_admin(current_user):
            raise HTTPException(
                status_code=403,
                detail="Only platform administrators can create global frameworks.",
            )
    else:
        require_organization_access(db, current_user, request.organization_id)

    framework_name = request.framework_name.strip()
    code = _framework_code(request.framework_code or framework_name)
    framework = Framework(
        organization_id=request.organization_id,
        framework_code=code,
        name=framework_name,
        description=request.framework_description,
        framework_type="custom" if request.organization_id else "standard",
        issuing_authority=request.publisher,
        official_website=request.source_url,
        is_custom=request.organization_id is not None,
        is_active=True,
        created_by=current_user.id,
    )

    try:
        db.add(framework)
        db.flush()
        version_code = (request.version or "1.0").strip()
        version = FrameworkVersion(
            framework_id=framework.id,
            version_code=version_code,
            version_name=version_code,
            description=request.framework_description,
            is_current=True,
            is_active=True,
            created_by=current_user.id,
        )
        db.add(version)
        db.flush()

        category_lookup = {}
        category_name_lookup = {}
        category_path_lookup = {}
        category_rows = []
        used_category_codes = set()

        for index, item in enumerate(request.categories):
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("category_name") or "").strip()
            if not name:
                continue
            base_code = _category_code(item, index)
            category_code = base_code
            suffix = 2
            while category_code in used_category_codes:
                tail = f"_{suffix}"
                category_code = f"{base_code[:80-len(tail)]}{tail}"
                suffix += 1
            used_category_codes.add(category_code)
            row = FrameworkCategory(
                framework_version_id=version.id,
                category_code=category_code,
                name=name[:200],
                description=item.get("description"),
                display_order=index,
                is_active=True,
            )
            db.add(row)
            category_rows.append((row, item, category_code))
        db.flush()

        def add_unique_lookup(mapping, key, value):
            normalized = str(key or "").strip().casefold()
            if not normalized:
                return
            if normalized not in mapping:
                mapping[normalized] = value
            elif mapping[normalized] != value:
                mapping[normalized] = None

        for row, item, generated_code in category_rows:
            add_unique_lookup(category_lookup, generated_code, row.id)
            add_unique_lookup(category_lookup, item.get("category_code"), row.id)
            add_unique_lookup(category_lookup, item.get("category_id"), row.id)
            add_unique_lookup(category_lookup, item.get("id"), row.id)
            name = item.get("name") or item.get("category_name")
            add_unique_lookup(category_name_lookup, name, row.id)
            path = item.get("category_path")
            if isinstance(path, list):
                path = " > ".join(str(part) for part in path)
            add_unique_lookup(category_path_lookup, path, row.id)

        for row, item, generated_code in category_rows:
            parent_id = None
            parent_code = item.get("parent_category_code")
            if parent_code:
                parent_id = category_lookup.get(str(parent_code).strip().casefold())
            if not parent_id:
                parent_name = item.get("parent_category") or item.get("parent_name")
                parent_id = category_name_lookup.get(str(parent_name or "").strip().casefold())
            if not parent_id:
                path = item.get("category_path")
                if isinstance(path, list) and len(path) > 1:
                    parent_path = " > ".join(str(part) for part in path[:-1])
                    parent_id = category_path_lookup.get(parent_path.strip().casefold())
            if parent_id and parent_id != row.id:
                row.parent_category_id = parent_id

        # Reject cyclic parent chains from malformed or ambiguous AI output.
        parent_by_id = {row.id: row.parent_category_id for row, _, _ in category_rows}
        for row, _, _ in category_rows:
            seen_ids = {row.id}
            ancestor_id = parent_by_id.get(row.id)
            has_cycle = False
            while ancestor_id:
                if ancestor_id in seen_ids:
                    has_cycle = True
                    break
                seen_ids.add(ancestor_id)
                ancestor_id = parent_by_id.get(ancestor_id)
            if has_cycle:
                row.parent_category_id = None
                parent_by_id[row.id] = None

        db.flush()
        saved_controls = 0
        for control in request.controls:
            if not isinstance(control, dict):
                continue
            title = str(control.get("title") or control.get("name") or "").strip()
            statement = str(
                control.get("statement") or control.get("rule") or control.get("control_text") or ""
            ).strip()
            rule_text = str(control.get("rule") or "").strip() or None
            operation_value = control.get("operation") or control.get("operations")
            if isinstance(operation_value, list):
                operation_value = "\n".join(str(item) for item in operation_value)
            operation_text = str(operation_value or "").strip() or None
            if not title or not statement:
                continue
            category_id = None
            category_code = control.get("category_code") or control.get("category_id")
            if category_code:
                category_id = category_lookup.get(str(category_code).strip().casefold())
            if not category_id:
                category_path = control.get("category_path")
                if isinstance(category_path, list):
                    category_path = " > ".join(str(part) for part in category_path)
                if category_path:
                    category_id = category_path_lookup.get(str(category_path).strip().casefold())
            if not category_id:
                category_name = str(
                    control.get("category_name") or control.get("category") or ""
                ).strip().casefold()
                category_id = category_name_lookup.get(category_name) if category_name else None
            guidance = (
                control.get("implementation_guidance")
                or control.get("source_guidance_examples")
            )
            if isinstance(guidance, list):
                guidance = "\n".join(str(item) for item in guidance)
            requirement = FrameworkRequirement(
                framework_version_id=version.id,
                category_id=category_id,
                original_reference=str(control.get("original_reference") or control.get("control_id") or "")[:150] or None,
                title=title[:500],
                statement=statement,
                rule_text=rule_text,
                operation_text=operation_text,
                description=control.get("description"),
                implementation_guidance=(str(guidance) if guidance is not None else None),
                source_evidence_excerpt=str(control.get("evidence_excerpt") or "").strip() or None,
                requirement_type=str(control.get("requirement_type") or "general")[:100],
                criticality=(
                    str(control.get("criticality") or "medium").lower()
                    if str(control.get("criticality") or "medium").lower() in {"critical", "high", "medium", "low"}
                    else "medium"
                ),
                applicability=control.get("applicability"),
                source_document_name=request.source_filename,
                source_page=control.get("source_page") if isinstance(control.get("source_page"), int) else None,
                source_clause=str(control.get("source_clause") or "")[:150] or None,
                source_url=str(control.get("source_url") or request.source_url or "")[:1000] or None,
                extraction_method=request.source_method,
                validation_status="draft",
                is_active=True,
                created_by=current_user.id,
            )
            db.add(requirement)
            db.flush()
            db.add(FrameworkRequirementAudit(
                requirement_id=requirement.id,
                action="created_from_ingestion",
                previous_values=None,
                new_values={
                    "validation_status": "draft",
                    "source_method": request.source_method,
                    "title": title,
                },
                comments="Saved from analyst-reviewed framework ingestion preview. Pending validation.",
                performed_by=current_user.id,
            ))
            saved_controls += 1

        if not saved_controls:
            raise HTTPException(status_code=422, detail="No valid controls could be saved.")

        db.commit()
        db.refresh(framework)
        return {
            "status": "saved",
            "saved_to_database": True,
            "framework_id": framework.id,
            "framework_version_id": version.id,
            "framework_name": framework.name,
            "organization_id": framework.organization_id,
            "categories_saved": len(category_rows),
            "controls_saved": saved_controls,
            "validation_status": "draft",
            "message": "Framework saved. All controls remain draft until separately approved by an analyst.",
        }
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="A framework or version with this code already exists in this organization scope. Edit the existing framework or use a different code/version.",
        ) from exc
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        logger.exception("Framework ingestion save failed.")
        raise HTTPException(status_code=500, detail="Framework could not be saved.") from exc
