
import io
import json
import logging
import re
from datetime import date
from pathlib import Path

from fastapi import APIRouter, UploadFile, File, Form, HTTPException
from fastapi.responses import StreamingResponse, JSONResponse

from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from pypdf import PdfReader
from docx import Document
from pptx import Presentation

from gemini_service import generate_gemini_response


router = APIRouter(
    prefix="/api/v1/evidence",
    tags=["Evidence Checker"]
)

logger = logging.getLogger(__name__)

MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_FILES = 50
MAX_TOTAL_SIZE = 100 * 1024 * 1024

OUTPUT_COLUMNS = [
    "Control No.",
    "Version",
    "Rule Requirement",
    "Rule Evidence Status",
    "Operation Requirement",
    "Operation Evidence Status",
    "Submitted Evidence Files",
    "Evidence Summary",
    "Language",
    "Readability & Visibility",
    "Sufficiency Level",
    "Missing Evidence"
]

SUPPORTED_EXTENSIONS = {
    ".pdf", ".docx", ".pptx", ".xlsx",
    ".txt", ".csv", ".log",
    ".png", ".jpg", ".jpeg", ".webp", ".bmp"
}

IMAGE_EXTENSIONS = {
    ".png", ".jpg", ".jpeg", ".webp", ".bmp"
}


# ---------------------------------------------------------
# FILE VALIDATION
# ---------------------------------------------------------

async def read_upload(upload: UploadFile):
    content = await upload.read()

    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail=f"{upload.filename} exceeds the 20 MB file limit."
        )

    return content


async def read_and_validate_uploads(
    evaluation_file: UploadFile,
    evidence_files: list[UploadFile]
):
    if not evaluation_file:
        raise HTTPException(
            status_code=400,
            detail="Evaluation workbook is required."
        )

    if not evaluation_file.filename.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail="Evaluation workbook must be an XLSX file."
        )

    if len(evidence_files) > MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {MAX_FILES} evidence files are allowed."
        )

    evaluation_content = await read_upload(evaluation_file)

    if not evaluation_content:
        raise HTTPException(
            status_code=400,
            detail="Evaluation workbook is empty."
        )

    evidence_data = []
    total_size = len(evaluation_content)

    for upload in evidence_files:
        if not upload.filename:
            continue

        content = await read_upload(upload)

        total_size += len(content)

        if total_size > MAX_TOTAL_SIZE:
            raise HTTPException(
                status_code=413,
                detail="Combined upload size exceeds 100 MB."
            )

        if not content:
            evidence_data.append({
                "filename": upload.filename,
                "content": b"",
                "text": "",
                "language": "Unknown",
                "readability": "Blank",
                "note": "The uploaded file is empty."
            })
            continue

        extension = Path(upload.filename).suffix.lower()

        if extension not in SUPPORTED_EXTENSIONS:
            evidence_data.append({
                "filename": upload.filename,
                "content": content,
                "text": "",
                "language": "Unknown",
                "readability": "Not Reviewable",
                "note": "Unsupported file format."
            })
            continue

        extracted = extract_evidence(
            upload.filename,
            content
        )

        evidence_data.append({
            "filename": upload.filename,
            "content": content,
            **extracted
        })

    return evaluation_content, evidence_data


# ---------------------------------------------------------
# EVALUATION WORKBOOK READER
# ---------------------------------------------------------

def read_evaluation_workbook(content: bytes):
    try:
        workbook = load_workbook(
            io.BytesIO(content),
            data_only=True
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Could not read evaluation workbook: {str(exc)}"
        )

    worksheet = workbook.active

    headers = {}

    for row in worksheet.iter_rows(min_row=1, max_row=min(15, worksheet.max_row)):
        for cell in row:
            if cell.value is not None:
                normalized = str(cell.value).strip().lower()
                headers[normalized] = cell.column

        if any(
            key in headers
            for key in ["control no.", "control no", "control number"]
        ):
            header_row = row[0].row
            break
    else:
        raise HTTPException(
            status_code=400,
            detail="Could not find the Control No. header in the evaluation workbook."
        )

    def find_column(possible_names):
        for name in possible_names:
            if name in headers:
                return headers[name]
        return None

    control_col = find_column([
        "control no.",
        "control no",
        "control number"
    ])

    version_col = find_column([
        "version",
        "control version"
    ])

    rule_col = find_column([
        "rule requirement",
        "rule requirements"
    ])

    operation_col = find_column([
        "operation requirement",
        "operational requirement",
        "operation requirements"
    ])

    if not control_col:
        raise HTTPException(
            status_code=400,
            detail="Control No. column is missing."
        )

    if not rule_col or not operation_col:
        raise HTTPException(
            status_code=400,
            detail="Rule Requirement or Operation Requirement column is missing."
        )

    controls = []

    for row_number in range(header_row + 1, worksheet.max_row + 1):
        control = worksheet.cell(row_number, control_col).value

        rule = worksheet.cell(row_number, rule_col).value
        operation = worksheet.cell(row_number, operation_col).value

        if control is None:
            continue

        controls.append({
            "row_index": len(controls) + 1,
            "control": str(control),
            "version": (
                worksheet.cell(row_number, version_col).value
                if version_col else None
            ),
            "rule": rule,
            "operation": operation
        })

    if not controls:
        raise HTTPException(
            status_code=400,
            detail="No control records were found in the evaluation workbook."
        )

    entity = "Subsidiary"

    for row in worksheet.iter_rows(min_row=1, max_row=min(10, worksheet.max_row)):
        for cell in row:
            if cell.value and isinstance(cell.value, str):
                value = cell.value.strip()

                if "subsidiary" in value.lower():
                    entity = re.sub(
                        r"(?i)subsidiary\s*[:\-]?\s*",
                        "",
                        value
                    ).strip() or "Subsidiary"
                    break

    return controls, entity


# ---------------------------------------------------------
# EVIDENCE TEXT EXTRACTION
# ---------------------------------------------------------

def extract_pdf(content):
    reader = PdfReader(io.BytesIO(content))
    pages = []

    for page in reader.pages:
        pages.append(page.extract_text() or "")

    return "\n".join(pages)


def extract_docx(content):
    document = Document(io.BytesIO(content))

    paragraphs = [
        paragraph.text
        for paragraph in document.paragraphs
        if paragraph.text.strip()
    ]

    for table in document.tables:
        for row in table.rows:
            paragraphs.append(
                " | ".join(cell.text for cell in row.cells)
            )

    return "\n".join(paragraphs)


def extract_pptx(content):
    presentation = Presentation(io.BytesIO(content))
    parts = []

    for slide in presentation.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                parts.append(shape.text)

            if shape.has_table:
                for row in shape.table.rows:
                    parts.append(
                        " | ".join(cell.text for cell in row.cells)
                    )

    return "\n".join(parts)


def extract_xlsx(content):
    workbook = load_workbook(
        io.BytesIO(content),
        data_only=True
    )

    parts = []

    for worksheet in workbook.worksheets:
        parts.append(f"Sheet: {worksheet.title}")

        for row in worksheet.iter_rows(values_only=True):
            values = [
                str(value)
                for value in row
                if value is not None
            ]

            if values:
                parts.append(" | ".join(values))

    return "\n".join(parts)


def extract_evidence(filename, content):
    extension = Path(filename).suffix.lower()

    try:
        if extension in IMAGE_EXTENSIONS:
            return {
                "text": "",
                "language": "Unknown",
                "readability": "Not Reviewable",
                "note": (
                    "Image OCR and visual inspection are not implemented."
                )
            }

        if extension == ".pdf":
            text = extract_pdf(content)

        elif extension == ".docx":
            text = extract_docx(content)

        elif extension == ".pptx":
            text = extract_pptx(content)

        elif extension == ".xlsx":
            text = extract_xlsx(content)

        elif extension in [".txt", ".csv", ".log"]:
            text = content.decode(
                "utf-8-sig",
                errors="replace"
            )

        else:
            return {
                "text": "",
                "language": "Unknown",
                "readability": "Not Reviewable",
                "note": "Unsupported file format."
            }

        if not text.strip():
            return {
                "text": "",
                "language": "Unknown",
                "readability": "Blank",
                "note": "No readable text was extracted."
            }

        return {
            "text": text[:30000],
            "language": "Not Yet Determined",
            "readability": "Text Extracted",
            "note": ""
        }

    except Exception as exc:
        logger.exception(
            "Evidence extraction failed for %s",
            filename
        )

        return {
            "text": "",
            "language": "Unknown",
            "readability": "Corrupted - Not Readable",
            "note": str(exc)
        }


# ---------------------------------------------------------
# AI RESPONSE PARSING
# ---------------------------------------------------------

def parse_ai_json(response):
    if isinstance(response, dict):
        return response

    if not isinstance(response, str):
        raise ValueError("AI response was not text or JSON.")

    cleaned = response.strip()

    cleaned = re.sub(
        r"^```(?:json)?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE
    )

    cleaned = re.sub(
        r"\s*```$",
        "",
        cleaned
    )

    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass

    start = cleaned.find("{")
    end = cleaned.rfind("}")

    if start >= 0 and end > start:
        return json.loads(cleaned[start:end + 1])

    raise ValueError("Could not parse JSON from AI response.")


# ---------------------------------------------------------
# LANGUAGE INSPECTION
# ---------------------------------------------------------

def build_language_prompt(evidence_data):
    evidence_summary = []

    for item in evidence_data:
        evidence_summary.append({
            "filename": item["filename"],
            "readable_text": item["text"][:5000],
            "readability": item["readability"]
        })

    return f"""
You are performing a document language identification task.

Identify the primary language of each uploaded evidence document.

Do not perform a compliance assessment.
Do not decide whether evidence is sufficient.
Do not invent document content.

Return ONLY valid JSON in this exact structure:

{{
  "files": [
    {{
      "filename": "exact uploaded filename",
      "language": "English / Hindi / Japanese / etc.",
      "is_non_english": true,
      "confidence": "High / Medium / Low"
    }}
  ]
}}

Rules:
- Use only the exact filenames supplied.
- If the file is unreadable, blank, or an image without OCR, use "Unknown".
- If multiple languages are present, identify the primary language and mention other languages in the language field.
- English-only content should have is_non_english=false.
- Unknown language should have is_non_english=false.

Documents:
{json.dumps(evidence_summary, ensure_ascii=False)}
"""


def inspect_languages(evidence_data):
    files = []

    readable_items = [
        item for item in evidence_data
        if item["text"].strip()
    ]

    ai_files = {}

    if readable_items:
        prompt = build_language_prompt(readable_items)

        try:
            response = generate_gemini_response(prompt)
            result = parse_ai_json(response)

            for item in result.get("files", []):
                filename = item.get("filename")

                if filename:
                    ai_files[filename] = item

        except Exception:
            logger.exception("Language inspection failed.")

    for item in evidence_data:
        detected = ai_files.get(item["filename"], {})

        if item["readability"] in [
            "Blank",
            "Not Reviewable",
            "Corrupted - Not Readable"
        ]:
            language = "Unknown"
            non_english = False
            confidence = "Low"
        else:
            language = detected.get(
                "language",
                "Unknown"
            )

            non_english = bool(
                detected.get("is_non_english", False)
            )

            confidence = detected.get(
                "confidence",
                "Low"
            )

        files.append({
            "filename": item["filename"],
            "language": language,
            "is_non_english": non_english,
            "confidence": confidence,
            "readability": item["readability"]
        })

    return files


@router.post("/inspect")
async def inspect_evidence_languages(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(default=[])
):
    """
    Stage 1:
    Inspect evidence languages before the completeness review.
    """

    await read_upload(evaluation_file)

    if len(evidence_files) > MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {MAX_FILES} evidence files are allowed."
        )

    evidence_data = []
    total_size = 0

    for upload in evidence_files:
        if not upload.filename:
            continue

        content = await read_upload(upload)
        total_size += len(content)

        if total_size > MAX_TOTAL_SIZE:
            raise HTTPException(
                status_code=413,
                detail="Evidence upload exceeds the 100 MB limit."
            )

        extension = Path(upload.filename).suffix.lower()

        if extension not in SUPPORTED_EXTENSIONS:
            evidence_data.append({
                "filename": upload.filename,
                "text": "",
                "readability": "Not Reviewable"
            })
            continue

        extracted = extract_evidence(
            upload.filename,
            content
        )

        evidence_data.append({
            "filename": upload.filename,
            "text": extracted["text"],
            "readability": extracted["readability"]
        })

    language_results = inspect_languages(evidence_data)

    non_english_files = [
        item for item in language_results
        if item["is_non_english"]
    ]

    return JSONResponse({
        "success": True,
        "files": language_results,
        "non_english_detected": len(non_english_files) > 0,
        "non_english_files": non_english_files,
        "message": (
            "Non-English evidence detected."
            if non_english_files
            else "No non-English evidence was identified."
        )
    })


# ---------------------------------------------------------
# MODULE 01 COMPLETENESS ANALYSIS
# ---------------------------------------------------------

def build_analysis_prompt(
    controls,
    evidence_data,
    translation_choice
):
    evidence_payload = []

    for item in evidence_data:
        evidence_payload.append({
            "filename": item["filename"],
            "text": item["text"][:30000],
            "readability": item["readability"],
            "note": item["note"]
        })

    translation_instruction = (
        "You may translate non-English evidence internally into English "
        "for understanding and summarization. Preserve the original "
        "language in the Language field. Do not invent missing content."
        if translation_choice == "yes"
        else
        "Do not translate the evidence. Analyze the original-language "
        "content where possible. Preserve the original language in "
        "the Language field."
    )

    return f"""
You are an Evidence Completeness Reviewer.

Your task is ONLY to assess the presence, language, text extractability,
readability based on extracted text, and completeness of submitted evidence.

You are NOT performing a compliance assessment.

Do not decide whether a control is compliant.
Do not certify that a requirement is fulfilled.
Do not invent evidence, filenames, references, or document content.

TRANSLATION INSTRUCTION:
{translation_instruction}

For every control:
- Preserve the supplied Control No. exactly.
- Identify evidence relevant to the Rule Requirement.
- Identify evidence relevant to the Operation Requirement.
- Evaluate Rule and Operation evidence separately.
- Use only exact uploaded filenames.
- Summarize what the submitted evidence appears to contain.
- Identify missing evidence or information.
- Do not treat a filename alone as proof of evidence content.

Allowed evidence statuses:
- Submitted
- Missing
- Not Reviewable

Allowed sufficiency levels:
- Submitted
- Partial
- Missing
- Not Reviewable

Readability:
- Text Extracted
- Blank
- Corrupted - Not Readable
- Not Reviewable

If a document is an image and OCR is unavailable, mark its readability
as Not Reviewable. Do not assume its contents.

Return ONLY valid JSON using this structure:

{{
  "files": [
    {{
      "filename": "exact uploaded filename",
      "language": "English / Hindi / etc.",
      "readability": "Text Extracted"
    }}
  ],
  "results": [
    {{
      "row_index": 1,
      "control": "exact Control No.",
      "rule_files": ["exact filename"],
      "operation_files": ["exact filename"],
      "evidence_summary": "Factual summary of submitted evidence.",
      "rule_status": "Submitted",
      "operation_status": "Missing",
      "sufficiency": "Partial",
      "missing_evidence": "Describe missing evidence."
    }}
  ]
}}

All controls must appear in results.
If no evidence supports a requirement, use Missing.
If relevant evidence exists but cannot be reviewed, use Not Reviewable.
Do not include filenames that were not uploaded.

CONTROLS:
{json.dumps(controls, ensure_ascii=False, default=str)}

UPLOADED EVIDENCE:
{json.dumps(evidence_payload, ensure_ascii=False)}
"""


def normalize_filename_list(value, valid_filenames):
    if not isinstance(value, list):
        return []

    return [
        filename
        for filename in value
        if isinstance(filename, str)
        and filename in valid_filenames
    ]


def normalize_status(value, allowed, default):
    if value in allowed:
        return value
    return default


def normalize_ai_results(ai_result, controls, evidence_data):
    valid_filenames = {
        item["filename"]
        for item in evidence_data
    }

    returned = ai_result.get("results", [])

    by_row = {}
    by_control = {}

    for result in returned:
        if not isinstance(result, dict):
            continue

        row_index = result.get("row_index")

        if row_index is not None:
            by_row[str(row_index)] = result

        control = result.get("control")

        if control is not None:
            by_control.setdefault(str(control), []).append(result)

    normalized = []

    for control in controls:
        result = by_row.get(str(control["row_index"]))

        if result is None:
            matches = by_control.get(control["control"], [])
            if matches:
                result = matches.pop(0)

        if result is None:
            result = {}

        rule_files = normalize_filename_list(
            result.get("rule_files", []),
            valid_filenames
        )

        operation_files = normalize_filename_list(
            result.get("operation_files", []),
            valid_filenames
        )

        rule_status = normalize_status(
            result.get("rule_status"),
            ["Submitted", "Missing", "Not Reviewable"],
            "Missing"
        )

        operation_status = normalize_status(
            result.get("operation_status"),
            ["Submitted", "Missing", "Not Reviewable"],
            "Missing"
        )

        sufficiency = normalize_status(
            result.get("sufficiency"),
            ["Submitted", "Partial", "Missing", "Not Reviewable"],
            "Missing"
        )

        # Do not allow an AI result to mark evidence as submitted
        # when it has not identified an uploaded filename.
        if not rule_files and rule_status == "Submitted":
            rule_status = "Missing"

        if not operation_files and operation_status == "Submitted":
            operation_status = "Missing"

        normalized.append({
            **control,
            "rule_files": rule_files,
            "operation_files": operation_files,
            "evidence_summary": str(
                result.get("evidence_summary", "")
            ),
            "rule_status": rule_status,
            "operation_status": operation_status,
            "sufficiency": sufficiency,
            "missing_evidence": str(
                result.get("missing_evidence", "")
            )
        })

    return normalized


# ---------------------------------------------------------
# EXCEL REPORT GENERATION
# ---------------------------------------------------------

def create_review_workbook(
    controls,
    normalized_results,
    evidence_data,
    language_results
):
    workbook = Workbook()

    worksheet = workbook.active
    worksheet.title = "Evidence Completeness Review"

    summary_sheet = workbook.create_sheet("Summary")

    worksheet.append(OUTPUT_COLUMNS)

    evidence_by_name = {
        item["filename"]: item
        for item in evidence_data
    }

    language_by_name = {
        item["filename"]: item
        for item in language_results
    }

    for result in normalized_results:
        filenames = list(dict.fromkeys(
            result["rule_files"] + result["operation_files"]
        ))

        submitted_files = "; ".join(filenames)

        related_items = [
            evidence_by_name[name]
            for name in filenames
            if name in evidence_by_name
        ]

        related_languages = [
            language_by_name.get(name, {}).get(
                "language",
                "Unknown"
            )
            for name in filenames
        ]

        languages = "; ".join(
            dict.fromkeys(related_languages)
        ) if related_languages else "N/A"

        readability_values = [
            item["readability"]
            for item in related_items
        ]

        if not related_items:
            readability = "N/A"
        elif "Not Reviewable" in readability_values:
            readability = "Not Reviewable"
        elif "Corrupted - Not Readable" in readability_values:
            readability = "Corrupted - Not Readable"
        elif "Blank" in readability_values:
            readability = "Blank"
        else:
            readability = "Text Extracted"

        missing = result["missing_evidence"]

        if not missing and (
            result["rule_status"] == "Missing"
            or result["operation_status"] == "Missing"
        ):
            missing = "Evidence not identified for one or more requirements."

        worksheet.append([
            result["control"],
            result["version"] if result["version"] is not None else "",
            result["rule"] if result["rule"] is not None else "",
            result["rule_status"],
            result["operation"] if result["operation"] is not None else "",
            result["operation_status"],
            submitted_files,
            result["evidence_summary"],
            languages,
            readability,
            result["sufficiency"],
            missing
        ])

    # Summary sheet
    summary_sheet.append(["Evidence Completeness Review Summary"])
    summary_sheet.append(["Generated Date", str(date.today())])
    summary_sheet.append(["Total Controls", len(normalized_results)])

    summary_sheet.append([
        "Controls with Rule Evidence",
        sum(
            1 for item in normalized_results
            if item["rule_status"] == "Submitted"
        )
    ])

    summary_sheet.append([
        "Controls with Operation Evidence",
        sum(
            1 for item in normalized_results
            if item["operation_status"] == "Submitted"
        )
    ])

    summary_sheet.append([
        "Controls with Missing Evidence",
        sum(
            1 for item in normalized_results
            if item["rule_status"] == "Missing"
            or item["operation_status"] == "Missing"
        )
    ])

    summary_sheet.append([
        "Controls Requiring Review",
        sum(
            1 for item in normalized_results
            if item["rule_status"] == "Not Reviewable"
            or item["operation_status"] == "Not Reviewable"
        )
    ])

    summary_sheet.append([])
    summary_sheet.append(["Uploaded Evidence Files"])
    summary_sheet.append([
        "Filename",
        "Language",
        "Readability"
    ])

    for item in evidence_data:
        language = language_by_name.get(
            item["filename"],
            {}
        ).get("language", "Unknown")

        summary_sheet.append([
            item["filename"],
            language,
            item["readability"]
        ])

    # Formatting
    header_fill = PatternFill(
        fill_type="solid",
        fgColor="17365D"
    )

    header_font = Font(
        bold=True,
        color="FFFFFF"
    )

    thin_border = Border(
        bottom=Side(
            style="thin",
            color="D9E2F3"
        )
    )

    for sheet in [worksheet, summary_sheet]:
        sheet.freeze_panes = "A2"

        for row in sheet.iter_rows():
            for cell in row:
                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=True
                )
                cell.border = thin_border

        for cell in sheet[1]:
            cell.fill = header_fill
            cell.font = header_font

    for cell in summary_sheet[9]:
        cell.fill = header_fill
        cell.font = header_font

    widths = [
        16, 12, 40, 22, 40, 25,
        35, 50, 22, 25, 20, 45
    ]

    for index, width in enumerate(widths, start=1):
        worksheet.column_dimensions[
            get_column_letter(index)
        ].width = width

    for column in range(1, 4):
        summary_sheet.column_dimensions[
            get_column_letter(column)
        ].width = 38

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)

    return output


# ---------------------------------------------------------
# FINAL REPORT ENDPOINT
# ---------------------------------------------------------

@router.post("/check")
async def check_evidence_completeness(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(default=[]),
    all_evidence_uploaded: bool = Form(False),
    translation_choice: str = Form("not_required")
):
    """
    Stage 2:
    Generate the Evidence Completeness Review workbook.
    """

    if not all_evidence_uploaded:
        raise HTTPException(
            status_code=400,
            detail=(
                "Please confirm that all available evidence "
                "has been uploaded before processing."
            )
        )

    if translation_choice not in [
        "yes",
        "no",
        "not_required"
    ]:
        raise HTTPException(
            status_code=400,
            detail="Invalid translation choice."
        )

    evaluation_content, evidence_data = (
        await read_and_validate_uploads(
            evaluation_file,
            evidence_files
        )
    )

    controls, entity = read_evaluation_workbook(
        evaluation_content
    )

    language_results = inspect_languages(evidence_data)

    non_english_detected = any(
        item["is_non_english"]
        for item in language_results
    )

    if non_english_detected and translation_choice == "not_required":
        raise HTTPException(
            status_code=400,
            detail=(
                "Non-English evidence was detected. "
                "Please select whether translation should be used."
            )
        )

    prompt = build_analysis_prompt(
        controls,
        evidence_data,
        translation_choice
    )

    try:
        response = generate_gemini_response(prompt)
        ai_result = parse_ai_json(response)

    except Exception as exc:
        logger.exception("Evidence completeness analysis failed.")

        raise HTTPException(
            status_code=502,
            detail=(
                "AI evidence analysis failed. "
                "Please retry. "
                f"Reason: {str(exc)}"
            )
        )

    normalized_results = normalize_ai_results(
        ai_result,
        controls,
        evidence_data
    )

    output = create_review_workbook(
        controls,
        normalized_results,
        evidence_data,
        language_results
    )

    safe_entity = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        entity
    ).strip("_") or "Subsidiary"

    filename = (
        f"{safe_entity}_Evidence_Completeness_Review_"
        f"{date.today().isoformat()}.xlsx"
    )

    return StreamingResponse(
        output,
        media_type=(
            "application/vnd.openxmlformats-officedocument."
            "spreadsheetml.sheet"
        ),
        headers={
            "Content-Disposition": (
                f'attachment; filename="{filename}"'
            )
        }
    )
