
import io
import json
import re
import logging
from datetime import date
from pathlib import Path

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse

from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

from pypdf import PdfReader
from docx import Document
from pptx import Presentation

from gemini_service import generate_gemini_response

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/evidence", tags=["Evidence Checker"])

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
    "Missing Evidence",
]


def clean_text(value):
    if value is None:
        return ""
    return str(value).strip()


def normalize_header(value):
    value = clean_text(value).lower()
    return re.sub(r"[^a-z0-9]", "", value)


def find_column(headers, aliases):
    normalized = [normalize_header(x) for x in headers]

    for alias in aliases:
        target = normalize_header(alias)
        if target in normalized:
            return normalized.index(target)

    return None


def read_evaluation_workbook(content):
    try:
        workbook = load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=True
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="The evaluation workbook could not be opened. Please upload a valid .xlsx file."
        ) from exc

    required = {
        "control": ["Control Number", "Control No.", "Control No", "Control"],
        "rule": ["Rule Requirement"],
        "operation": ["Operation Requirement"],
    }

    optional = {
        "version": ["Version", "ATSG Version"],
    }

    controls = []
    found_header = False
    entity_name = "Entity"

    for sheet in workbook.worksheets:

        rows = sheet.iter_rows(values_only=True)

        for row_number, row in enumerate(rows, start=1):

            if row_number > 40:
                break

            headers = [clean_text(x) for x in row]

            control_col = find_column(headers, required["control"])
            rule_col = find_column(headers, required["rule"])
            operation_col = find_column(headers, required["operation"])

            if (
                control_col is None
                or rule_col is None
                or operation_col is None
            ):
                continue

            version_col = find_column(
                headers,
                optional["version"]
            )

            found_header = True

            for data_row in sheet.iter_rows(
                min_row=row_number + 1,
                values_only=True
            ):

                control = (
                    data_row[control_col]
                    if control_col < len(data_row)
                    else None
                )

                rule = (
                    data_row[rule_col]
                    if rule_col < len(data_row)
                    else None
                )

                operation = (
                    data_row[operation_col]
                    if operation_col < len(data_row)
                    else None
                )

                if control is None:
                    continue

                version = (
                    data_row[version_col]
                    if version_col is not None
                    and version_col < len(data_row)
                    else "N/A"
                )

                controls.append({
                    "control": clean_text(control),
                    "version": clean_text(version) or "N/A",
                    "rule": clean_text(rule) or "N/A",
                    "operation": clean_text(operation) or "N/A",
                })

            break

        if found_header:
            break

    # Look for subsidiary/entity name in workbook cells.
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(
            min_row=1,
            max_row=min(sheet.max_row, 15),
            values_only=True
        ):
            values = [clean_text(x) for x in row]

            for index, value in enumerate(values):
                key = normalize_header(value)

                if key in [
                    "subsidiaryname",
                    "entityname",
                    "companyname",
                    "subsidiary",
                ]:
                    if index + 1 < len(values) and values[index + 1]:
                        entity_name = values[index + 1]
                        break

            if entity_name != "Entity":
                break

        if entity_name != "Entity":
            break

    workbook.close()

    if not found_header:
        raise HTTPException(
            status_code=400,
            detail=(
                "Required columns were not found. "
                "The workbook must contain Control Number, "
                "Rule Requirement and Operation Requirement."
            )
        )

    if not controls:
        raise HTTPException(
            status_code=400,
            detail="No control records were found in the evaluation workbook."
        )

    return controls, entity_name


def extract_pdf(content):
    reader = PdfReader(io.BytesIO(content))
    pages = []

    for page in reader.pages:
        pages.append(page.extract_text() or "")

    return "\n".join(pages)


def extract_docx(content):
    document = Document(io.BytesIO(content))
    parts = []

    for paragraph in document.paragraphs:
        if paragraph.text.strip():
            parts.append(paragraph.text)

    for table in document.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text for cell in row.cells))

    return "\n".join(parts)


def extract_pptx(content):
    presentation = Presentation(io.BytesIO(content))
    parts = []

    for slide_number, slide in enumerate(
        presentation.slides,
        start=1
    ):
        parts.append(f"Slide {slide_number}")

        for shape in slide.shapes:
            if hasattr(shape, "text") and shape.text.strip():
                parts.append(shape.text)

    return "\n".join(parts)


def extract_xlsx(content):
    workbook = load_workbook(
        io.BytesIO(content),
        read_only=True,
        data_only=True
    )

    parts = []

    for sheet in workbook.worksheets:
        parts.append(f"Sheet: {sheet.title}")

        for row in sheet.iter_rows(values_only=True):
            values = [
                clean_text(value)
                for value in row
                if value is not None
            ]

            if values:
                parts.append(" | ".join(values))

    workbook.close()
    return "\n".join(parts)


def extract_evidence(filename, content):
    extension = Path(filename).suffix.lower()

    try:
        if extension == ".pdf":
            extracted = extract_pdf(content)

        elif extension == ".docx":
            extracted = extract_docx(content)

        elif extension == ".pptx":
            extracted = extract_pptx(content)

        elif extension == ".xlsx":
            extracted = extract_xlsx(content)

        elif extension in [".txt", ".csv", ".log"]:
            extracted = content.decode("utf-8", errors="replace")

        elif extension in [
            ".png", ".jpg", ".jpeg", ".webp", ".bmp"
        ]:
            return {
                "filename": filename,
                "text": "",
                "readability": "Not Reviewable",
                "note": (
                    "Image uploaded. OCR/image inspection is not "
                    "available in this initial version."
                ),
            }

        else:
            return {
                "filename": filename,
                "text": "",
                "readability": "Corrupted - Not Readable",
                "note": "Unsupported file format.",
            }

        if not extracted.strip():
            return {
                "filename": filename,
                "text": "",
                "readability": "Blank",
                "note": "No readable text could be extracted.",
            }

        return {
            "filename": filename,
            "text": extracted[:18000],
            "readability": "Clear and Readable",
            "note": "",
        }

    except Exception:
        logger.exception("Evidence extraction failed: %s", filename)

        return {
            "filename": filename,
            "text": "",
            "readability": "Corrupted - Not Readable",
            "note": "The file could not be read.",
        }


def parse_ai_json(response):
    response = response.strip()

    response = re.sub(
        r"^```(?:json)?\s*",
        "",
        response,
        flags=re.IGNORECASE
    )

    response = re.sub(r"\s*```$", "", response)

    try:
        return json.loads(response)
    except json.JSONDecodeError as exc:
        raise HTTPException(
            status_code=502,
            detail="Gemini returned an invalid assessment format. Please retry."
        ) from exc


def build_analysis_prompt(controls, evidence):
    control_data = json.dumps(
        controls,
        ensure_ascii=False
    )

    evidence_data = []

    for item in evidence:
        evidence_data.append({
            "filename": item["filename"],
            "readability": item["readability"],
            "note": item["note"],
            "content": item["text"][:18000],
        })

    evidence_json = json.dumps(
        evidence_data,
        ensure_ascii=False
    )

    return f"""
You are an evidence completeness reviewer for a cybersecurity GRC
assessment.

IMPORTANT:
This is NOT a compliance assessment.

Do not determine whether a control is compliant.
Do not determine whether evidence proves effectiveness.
Do not assign pass or fail.
Do not suggest remediation.

Your task is limited to:
1. Identifying which submitted documents relate to each control,
   based on document contents, not filenames.
2. Checking whether evidence is present separately for Rule and
   Operation requirements.
3. Identifying the language of submitted evidence.
4. Reporting extraction/readability limitations.
5. Giving a short factual description of each relevant document.

A document may relate to more than one control.

If the relationship between a document and a control is unclear,
do not guess. Use Not Reviewable where appropriate.

For every control, return:
- rule_status: Submitted, Missing or Not Reviewable
- operation_status: Submitted, Missing or Not Reviewable
- filenames: list of relevant submitted filenames
- summary: concise factual description of the submitted evidence
- language: English, Japanese, Chinese, Mixed, Other or N/A
- readability: Clear and Readable, Blurry, Partially Visible,
  Cropped, Blank, Corrupted - Not Readable or N/A
- sufficiency: Submitted, Partial, Missing or Not Reviewable
- missing: missing evidence components, or N/A

Do not treat the existence of a related file as proof of compliance.

Sufficiency is only an evidence completeness label:
- Submitted: evidence appears to be present for both requirements.
- Partial: evidence appears to be present for only one requirement
  or some evidence is unavailable.
- Missing: no evidence is associated with the control.
- Not Reviewable: submitted evidence cannot be reviewed.

If no evidence relates to a requirement, use Missing.
If relevant evidence exists but cannot be read, use Not Reviewable.

Return ONLY valid JSON in this exact structure:

{{
  "results": [
    {{
      "control": "control number",
      "rule_status": "Submitted",
      "operation_status": "Missing",
      "filenames": ["example.pdf"],
      "summary": "Short factual document summary.",
      "language": "English",
      "readability": "Clear and Readable",
      "sufficiency": "Partial",
      "missing": "Operation evidence"
    }}
  ]
}}

CONTROLS:
{control_data}

SUBMITTED EVIDENCE:
{evidence_json}
"""


def safe_value(value, allowed, default):
    if value in allowed:
        return value
    return default


def create_review_workbook(controls, evidence, ai_results, entity_name):
    results = {}

    for item in ai_results:
        control_id = clean_text(item.get("control"))
        if control_id:
            results[control_id] = item

    workbook = Workbook()

    sheet = workbook.active
    sheet.title = "Evidence Completeness Review"

    sheet.append(OUTPUT_COLUMNS)

    evidence_by_name = {
        item["filename"]: item
        for item in evidence
    }

    for control in controls:
        item = results.get(control["control"], {})

        filenames = item.get("filenames", [])
        if not isinstance(filenames, list):
            filenames = []

        filenames = [
            name for name in filenames
            if isinstance(name, str)
            and name in evidence_by_name
        ]

        unreadable_items = [
            evidence_by_name[name]
            for name in filenames
            if evidence_by_name[name]["readability"]
            != "Clear and Readable"
        ]

        rule_status = safe_value(
            item.get("rule_status"),
            ["Submitted", "Missing", "Not Reviewable"],
            "Not Reviewable"
        )

        operation_status = safe_value(
            item.get("operation_status"),
            ["Submitted", "Missing", "Not Reviewable"],
            "Not Reviewable"
        )

        language = safe_value(
            item.get("language"),
            ["English", "Japanese", "Chinese", "Mixed", "Other", "N/A"],
            "N/A"
        )

        readability = safe_value(
            item.get("readability"),
            [
                "Clear and Readable",
                "Blurry",
                "Partially Visible",
                "Cropped",
                "Blank",
                "Corrupted - Not Readable",
            ],
            "N/A"
        )

        sufficiency = safe_value(
            item.get("sufficiency"),
            ["Submitted", "Partial", "Missing", "Not Reviewable"],
            "Not Reviewable"
        )

        if not filenames:
            rule_status = "Missing"
            operation_status = "Missing"
            sufficiency = "Missing"
            language = "N/A"
            readability = "N/A"

        if unreadable_items:
            readability = unreadable_items[0]["readability"]

        if (
            rule_status == "Not Reviewable"
            or operation_status == "Not Reviewable"
        ):
            sufficiency = "Not Reviewable"

        if (
            rule_status == "Missing"
            and operation_status == "Missing"
        ):
            sufficiency = "Missing"

        if (
            (rule_status == "Submitted" and operation_status == "Missing")
            or (rule_status == "Missing" and operation_status == "Submitted")
        ):
            sufficiency = "Partial"

        summary = clean_text(item.get("summary")) or "N/A"
        missing = clean_text(item.get("missing")) or "N/A"

        if not filenames:
            summary = "No evidence submitted."

        sheet.append([
            control["control"],
            control["version"],
            control["rule"],
            rule_status,
            control["operation"],
            operation_status,
            ", ".join(filenames) if filenames else "None",
            summary,
            language,
            readability,
            sufficiency,
            missing,
        ])

    # Header formatting
    header_fill = PatternFill(
        "solid",
        fgColor="17365D"
    )

    for cell in sheet[1]:
        cell.font = Font(
            bold=True,
            color="FFFFFF"
        )
        cell.fill = header_fill
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True
        )

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.row_dimensions[1].height = 35

    widths = [
        15, 12, 35, 22, 35, 24,
        35, 45, 18, 28, 20, 35
    ]

    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[
            get_column_letter(index)
        ].width = width

    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=True
            )

    sufficiency_colors = {
        "Submitted": "C6EFCE",
        "Partial": "FFEB9C",
        "Missing": "FFC7CE",
        "Not Reviewable": "D9E1F2",
    }

    for row in range(2, sheet.max_row + 1):
        cell = sheet.cell(row=row, column=11)
        color = sufficiency_colors.get(cell.value)

        if color:
            cell.fill = PatternFill(
                "solid",
                fgColor=color
            )

    # Summary sheet
    summary_sheet = workbook.create_sheet("Summary")

    summary_sheet.append(["Evidence Completeness Summary"])
    summary_sheet.append(["Sufficiency Level", "Control Count"])

    counts = {
        "Submitted": 0,
        "Partial": 0,
        "Missing": 0,
        "Not Reviewable": 0,
    }

    for row in sheet.iter_rows(min_row=2, values_only=True):
        level = row[10]
        if level in counts:
            counts[level] += 1

    for level, count in counts.items():
        summary_sheet.append([level, count])

    summary_sheet.append([])
    summary_sheet.append(["Files Requiring Attention"])
    summary_sheet.append(["Filename", "Language", "Readability"])

    for item in evidence:
        if (
            item["readability"] != "Clear and Readable"
        ):
            summary_sheet.append([
                item["filename"],
                "N/A",
                item["readability"],
            ])

    summary_sheet.column_dimensions["A"].width = 40
    summary_sheet.column_dimensions["B"].width = 24
    summary_sheet.column_dimensions["C"].width = 30

    for cell in summary_sheet[1]:
        cell.font = Font(bold=True, size=14)

    for cell in summary_sheet[2]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill

    for row in summary_sheet.iter_rows():
        for cell in row:
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=True
            )

    output = io.BytesIO()
    workbook.save(output)
    output.seek(0)

    # Re-open and validate the generated workbook.
    check = load_workbook(
        io.BytesIO(output.getvalue()),
        read_only=True
    )

    check_sheet = check["Evidence Completeness Review"]

    if check_sheet.max_row != len(controls) + 1:
        raise HTTPException(
            status_code=500,
            detail="Generated workbook validation failed."
        )

    check.close()

    safe_entity = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        entity_name
    ).strip("_") or "Entity"

    filename = (
        f"{safe_entity}_Evidence_Completeness_Review_"
        f"{date.today().isoformat()}.xlsx"
    )

    return output, filename


@router.post("/check")
async def check_evidence(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(...)
):
    if not evaluation_file.filename.lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=400,
            detail="Evaluation file must be an .xlsx workbook."
        )

    if not evidence_files:
        raise HTTPException(
            status_code=400,
            detail="Please upload at least one evidence file."
        )

    if len(evidence_files) > MAX_FILES:
        raise HTTPException(
            status_code=400,
            detail=f"Maximum {MAX_FILES} evidence files are allowed."
        )

    evaluation_content = await evaluation_file.read()

    if len(evaluation_content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail="Evaluation workbook exceeds the 20 MB limit."
        )

    controls, entity_name = read_evaluation_workbook(
        evaluation_content
    )

    evidence = []
    total_size = 0

    for uploaded in evidence_files:
        content = await uploaded.read()

        total_size += len(content)

        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"{uploaded.filename} exceeds the 20 MB limit."
            )

        if not content:
            continue

        evidence.append(
            extract_evidence(
                uploaded.filename or "unnamed_file",
                content
            )
        )

    if total_size > MAX_TOTAL_SIZE:
        raise HTTPException(
            status_code=413,
            detail="Total evidence upload exceeds the 100 MB limit."
        )

    if not evidence:
        raise HTTPException(
            status_code=400,
            detail="No usable evidence files were uploaded."
        )

    prompt = build_analysis_prompt(
        controls,
        evidence
    )

    try:
        response = await generate_gemini_response(prompt)
        parsed = parse_ai_json(response)

        ai_results = parsed.get("results", [])

        if not isinstance(ai_results, list):
            raise ValueError("Invalid Gemini result structure.")

        output, filename = create_review_workbook(
            controls,
            evidence,
            ai_results,
            entity_name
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

    except HTTPException:
        raise

    except Exception as exc:
        logger.exception("Evidence Checker failed")

        raise HTTPException(
            status_code=502,
            detail=(
                "Evidence analysis failed. Please check Gemini "
                "availability and try again."
            )
        ) from exc
