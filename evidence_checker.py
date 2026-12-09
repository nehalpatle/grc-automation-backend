
import io
import json
import re
import logging
from datetime import date
from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, UploadFile, File, HTTPException
from fastapi.responses import StreamingResponse

from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment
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

READABILITY_VALUES = [
    "Clear and Readable",
    "Blurry",
    "Partially Visible",
    "Cropped",
    "Blank",
    "Corrupted - Not Readable",
]

LANGUAGE_VALUES = [
    "English", "Japanese", "Chinese", "Mixed", "Other", "N/A"
]

STATUS_VALUES = ["Submitted", "Missing", "Not Reviewable"]

SUFFICIENCY_VALUES = [
    "Submitted", "Partial", "Missing", "Not Reviewable"
]


def clean_text(value):
    if value is None:
        return ""
    return str(value).strip()


def normalize_header(value):
    return re.sub(
        r"[^a-z0-9]",
        "",
        clean_text(value).lower()
    )


def find_column(headers, aliases):
    normalized = [normalize_header(x) for x in headers]

    for alias in aliases:
        target = normalize_header(alias)
        if target in normalized:
            return normalized.index(target)

    return None


def safe_filename(filename):
    return Path(filename or "unnamed_file").name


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
            detail="Invalid evaluation workbook. Please upload a valid .xlsx file."
        ) from exc

    controls = []
    found_header = False
    entity_name = "Entity"

    required = {
        "control": ["Control Number", "Control No.", "Control No", "Control"],
        "rule": ["Rule Requirement"],
        "operation": ["Operation Requirement"],
    }

    for sheet in workbook.worksheets:
        for row_number, row in enumerate(
            sheet.iter_rows(values_only=True),
            start=1
        ):
            if row_number > 40:
                break

            headers = [clean_text(x) for x in row]

            control_col = find_column(headers, required["control"])
            rule_col = find_column(headers, required["rule"])
            operation_col = find_column(headers, required["operation"])

            if None in (control_col, rule_col, operation_col):
                continue

            version_col = find_column(
                headers,
                ["Version", "ATSG Version"]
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

                if control is None or not clean_text(control):
                    continue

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

    # Read subsidiary/entity name from workbook metadata.
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows(
            min_row=1,
            max_row=min(sheet.max_row, 20),
            values_only=True
        ):
            values = [clean_text(x) for x in row]

            for index, value in enumerate(values):
                if normalize_header(value) in [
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
            detail="No control records were found."
        )

    return controls, entity_name


def extract_pdf(content):
    reader = PdfReader(io.BytesIO(content))
    parts = []

    for number, page in enumerate(reader.pages, start=1):
        parts.append(f"Page {number}")
        parts.append(page.extract_text() or "")

    return "\n".join(parts)


def extract_docx(content):
    document = Document(io.BytesIO(content))
    parts = []

    for paragraph in document.paragraphs:
        if paragraph.text.strip():
            parts.append(paragraph.text)

    for table_number, table in enumerate(document.tables, start=1):
        parts.append(f"Table {table_number}")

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

        for row_number, row in enumerate(
            sheet.iter_rows(values_only=True),
            start=1
        ):
            values = [
                clean_text(value)
                for value in row
                if value is not None
            ]

            if values:
                parts.append(
                    f"Row {row_number}: " + " | ".join(values)
                )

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

        elif extension in [".png", ".jpg", ".jpeg", ".webp", ".bmp"]:
            return {
                "filename": filename,
                "text": "",
                "readability": "Not Reviewable",
                "note": "Image uploaded. OCR/image inspection is not implemented.",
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
            detail="Gemini returned an invalid response. Please retry."
        ) from exc


def build_analysis_prompt(controls, evidence):
    control_data = json.dumps(controls, ensure_ascii=False)

    evidence_data = [
        {
            "filename": item["filename"],
            "readability": item["readability"],
            "note": item["note"],
            "content": item["text"][:18000],
        }
        for item in evidence
    ]

    evidence_json = json.dumps(
        evidence_data,
        ensure_ascii=False
    )

    return f"""
You are an ATSG GRC evidence completeness reviewer.

IMPORTANT: This is NOT a compliance assessment.

Do not determine compliance, effectiveness, pass/fail or audit conclusions.
Do not decide whether evidence satisfies a control.
Only check whether evidence is present, its language and its readability.

STRICT EVIDENCE MAPPING RULES:

1. Evaluate each control independently.
2. Evaluate its Rule Requirement and Operation Requirement separately.
3. Return separate filenames for Rule and Operation.
4. Never copy the same filenames into every control.
5. A filename may be associated with multiple controls ONLY when
   its actual content contains relevant information for each one.
6. Do not associate a document merely because its title sounds relevant.
7. Use document contents, not filenames, to determine relevance.
8. If a document does not contain information relevant to a requirement,
   do not associate it with that requirement.
9. Do not invent filenames or document content.
10. If relevance is uncertain, do not guess.
11. A policy or procedure may be evidence of a documented rule.
12. Do not treat a policy alone as evidence that an operation occurred.

For each uploaded file, independently identify:
- language: English, Japanese, Chinese, Mixed, Other or N/A
- readability: one of the allowed readability values
- summary: a short factual description of the document

For every control return:
- control: exact control number
- rule_filenames: only files relevant to the Rule Requirement
- operation_filenames: only files relevant to the Operation Requirement
- rule_summary: short factual summary of relevant Rule evidence
- operation_summary: short factual summary of relevant Operation evidence
- missing_rule: missing evidence components, or N/A
- missing_operation: missing evidence components, or N/A

If a requirement has no relevant evidence, return an empty filename list.
If relevant evidence exists but cannot be read, associate it only when
the document content or available metadata establishes relevance.

For language and readability, use the file-level analysis below.
Do not infer that an unreadable image is English.

Return ONLY valid JSON in this structure:

{{
  "files": [
    {{
      "filename": "exact uploaded filename",
      "language": "English",
      "readability": "Clear and Readable",
      "summary": "Factual document description."
    }}
  ],
  "results": [
    {{
      "control": "exact control number",
      "rule_filenames": ["exact filename"],
      "operation_filenames": [],
      "rule_summary": "Factual summary or N/A",
      "operation_summary": "Factual summary or N/A",
      "missing_rule": "N/A",
      "missing_operation": "Operational records"
    }}
  ]
}}

CONTROLS:
{control_data}

UPLOADED FILES:
{evidence_json}
"""


def allowed_value(value, allowed, default):
    return value if value in allowed else default


def derive_sufficiency(rule_status, operation_status):
    if "Not Reviewable" in (rule_status, operation_status):
        return "Not Reviewable"

    if rule_status == "Missing" and operation_status == "Missing":
        return "Missing"

    if rule_status == "Submitted" and operation_status == "Submitted":
        return "Submitted"

    return "Partial"


def create_review_workbook(controls, evidence, parsed, entity_name):
    file_lookup = {
        item["filename"]: item
        for item in evidence
    }

    ai_file_data = {}

    for item in parsed.get("files", []):
        if isinstance(item, dict):
            filename = clean_text(item.get("filename"))
            if filename in file_lookup:
                ai_file_data[filename] = item

    ai_results = {}

    for item in parsed.get("results", []):
        if isinstance(item, dict):
            control_id = clean_text(item.get("control"))
            if control_id:
                ai_results[control_id] = item

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Evidence Completeness Review"
    sheet.append(OUTPUT_COLUMNS)

    summary_file_rows = []

    for evidence_item in evidence:
        ai_file = ai_file_data.get(evidence_item["filename"], {})

        language = allowed_value(
            ai_file.get("language"),
            LANGUAGE_VALUES,
            "N/A"
        )

        readability = evidence_item["readability"]

        # Gemini may identify visual limitations, but cannot override
        # extraction failures detected by the backend.
        if readability == "Clear and Readable":
            readability = allowed_value(
                ai_file.get("readability"),
                READABILITY_VALUES,
                "Clear and Readable"
            )

        summary_file_rows.append({
            "filename": evidence_item["filename"],
            "language": language,
            "readability": readability,
            "summary": clean_text(ai_file.get("summary")) or "N/A",
        })

    for control in controls:
        item = ai_results.get(control["control"], {})

        rule_files = item.get("rule_filenames", [])
        operation_files = item.get("operation_filenames", [])

        if not isinstance(rule_files, list):
            rule_files = []

        if not isinstance(operation_files, list):
            operation_files = []

        # Only accept exact filenames from uploaded files.
        rule_files = list(dict.fromkeys(
            name for name in rule_files
            if isinstance(name, str) and name in file_lookup
        ))

        operation_files = list(dict.fromkeys(
            name for name in operation_files
            if isinstance(name, str) and name in file_lookup
        ))

        def get_status(filenames):
            if not filenames:
                return "Missing"

            if any(
                file_lookup[name]["readability"] != "Clear and Readable"
                for name in filenames
            ):
                return "Not Reviewable"

            return "Submitted"

        rule_status = get_status(rule_files)
        operation_status = get_status(operation_files)

        all_files = list(dict.fromkeys(rule_files + operation_files))

        if not all_files:
            language = "N/A"
            readability = "N/A"
            summary = "No relevant evidence identified."
        else:
            file_languages = [
                next(
                    (
                        f["language"] for f in summary_file_rows
                        if f["filename"] == name
                    ),
                    "N/A"
                )
                for name in all_files
            ]

            unique_languages = list(dict.fromkeys(file_languages))

            if len(unique_languages) == 1:
                language = unique_languages[0]
            elif all(x == "N/A" for x in unique_languages):
                language = "N/A"
            else:
                language = "Mixed"

            file_readability = [
                file_lookup[name]["readability"]
                for name in all_files
            ]

            if any(x != "Clear and Readable" for x in file_readability):
                readability = next(
                    x for x in file_readability
                    if x != "Clear and Readable"
                )
            else:
                readability = "Clear and Readable"

            summaries = []

            if rule_files:
                summaries.append(
                    "Rule: " +
                    (clean_text(item.get("rule_summary")) or "Evidence submitted.")
                )

            if operation_files:
                summaries.append(
                    "Operation: " +
                    (clean_text(item.get("operation_summary")) or "Evidence submitted.")
                )

            summary = " ".join(summaries) or "N/A"

        sufficiency = derive_sufficiency(
            rule_status,
            operation_status
        )

        missing_parts = []

        if rule_status == "Missing":
            missing_parts.append(
                "Rule: " +
                (clean_text(item.get("missing_rule")) or "Rule evidence")
            )

        if operation_status == "Missing":
            missing_parts.append(
                "Operation: " +
                (clean_text(item.get("missing_operation")) or "Operational evidence")
            )

        if rule_status == "Not Reviewable":
            missing_parts.append("Rule evidence requires review.")

        if operation_status == "Not Reviewable":
            missing_parts.append("Operation evidence requires review.")

        missing = "; ".join(missing_parts) if missing_parts else "N/A"

        sheet.append([
            control["control"],
            control["version"],
            control["rule"],
            rule_status,
            control["operation"],
            operation_status,
            ", ".join(all_files) if all_files else "None",
            summary,
            language,
            readability,
            sufficiency,
            missing,
        ])

    header_fill = PatternFill("solid", fgColor="17365D")

    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True
        )

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.row_dimensions[1].height = 38

    widths = [
        15, 12, 40, 22, 40, 24,
        40, 55, 18, 28, 20, 40
    ]

    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width

    for row in sheet.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=True
            )

    colors = {
        "Submitted": "C6EFCE",
        "Partial": "FFEB9C",
        "Missing": "FFC7CE",
        "Not Reviewable": "D9E1F2",
    }

    for row in range(2, sheet.max_row + 1):
        cell = sheet.cell(row=row, column=11)
        cell.fill = PatternFill(
            "solid",
            fgColor=colors[cell.value]
        )

    # Summary sheet
    summary_sheet = workbook.create_sheet("Summary")

    summary_sheet.append(["Evidence Completeness Summary"])
    summary_sheet.append(["Sufficiency Level", "Control Count"])

    counts = {value: 0 for value in SUFFICIENCY_VALUES}

    for row in sheet.iter_rows(min_row=2, values_only=True):
        counts[row[10]] += 1

    for level in SUFFICIENCY_VALUES:
        summary_sheet.append([level, counts[level]])

    summary_sheet.append([])
    summary_sheet.append(["Files Requiring Attention"])
    summary_sheet.append(["Filename", "Language", "Readability", "File Summary"])

    for item in summary_file_rows:
        if (
            item["language"] != "English"
            or item["readability"] != "Clear and Readable"
        ):
            summary_sheet.append([
                item["filename"],
                item["language"],
                item["readability"],
                item["summary"],
            ])

    for row in [1, 2, 8]:
        for cell in summary_sheet[row]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill

    summary_sheet.freeze_panes = "A3"
    summary_sheet.auto_filter.ref = (
        f"A9:D{max(summary_sheet.max_row, 9)}"
    )

    for column, width in {
        "A": 42, "B": 20, "C": 30, "D": 60
    }.items():
        summary_sheet.column_dimensions[column].width = width

    for row in summary_sheet.iter_rows():
        for cell in row:
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=True
            )

    output = io.BytesIO()
    workbook.save(output)
    file_bytes = output.getvalue()

    # Re-open and validate the workbook.
    check = load_workbook(
        io.BytesIO(file_bytes),
        read_only=True,
        data_only=True
    )

    expected_sheets = [
        "Evidence Completeness Review",
        "Summary"
    ]

    if check.sheetnames != expected_sheets:
        check.close()
        raise HTTPException(
            status_code=500,
            detail="Generated workbook has an invalid sheet structure."
        )

    check_sheet = check["Evidence Completeness Review"]

    if check_sheet.max_row != len(controls) + 1:
        check.close()
        raise HTTPException(
            status_code=500,
            detail="Generated workbook control count validation failed."
        )

    for row in check_sheet.iter_rows(min_row=2, values_only=True):
        if len(row) != len(OUTPUT_COLUMNS) or any(
            value is None or str(value).strip() == ""
            for value in row
        ):
            check.close()
            raise HTTPException(
                status_code=500,
                detail="Generated workbook contains an empty required cell."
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

    return file_bytes, filename


@router.post("/check")
async def check_evidence(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(...)
):
    if not evaluation_file.filename or not evaluation_file.filename.lower().endswith(".xlsx"):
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

    controls, entity_name = read_evaluation_workbook(evaluation_content)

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

        if content:
            evidence.append(
                extract_evidence(
                    safe_filename(uploaded.filename),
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

    prompt = build_analysis_prompt(controls, evidence)

    try:
        logger.info(
            "Evidence Checker started: %s controls, %s evidence files",
            len(controls),
            len(evidence)
        )

        response = await generate_gemini_response(prompt)
        parsed = parse_ai_json(response)

        if not isinstance(parsed, dict):
            raise ValueError("Invalid Gemini response structure.")

        if not isinstance(parsed.get("results"), list):
            raise ValueError("Gemini did not return control results.")

        file_bytes, filename = create_review_workbook(
            controls,
            evidence,
            parsed,
            entity_name
        )

        logger.info(
            "Evidence Checker completed successfully: %s",
            filename
        )

        encoded_filename = quote(filename)

        return StreamingResponse(
            io.BytesIO(file_bytes),
            media_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            headers={
                "Content-Disposition": (
                    f"attachment; filename=\"{filename}\"; "
                    f"filename*=UTF-8''{encoded_filename}"
                ),
                "Content-Length": str(len(file_bytes)),
                "Cache-Control": "no-store",
            }
        )

    except HTTPException:
        raise

    except Exception as exc:
        logger.exception("Evidence Checker failed")

        raise HTTPException(
            status_code=502,
            detail=(
                "Evidence analysis failed. Check the Render logs "
                "for details and try again."
            )
        ) from exc
