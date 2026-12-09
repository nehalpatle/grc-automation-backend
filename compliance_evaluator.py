
import io
import json
import re
import logging
from pathlib import Path
from datetime import date
from urllib.parse import quote

from fastapi import (
    APIRouter, UploadFile, File, Form, HTTPException
)
from fastapi.responses import StreamingResponse

from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from pypdf import PdfReader
from docx import Document
from pptx import Presentation

from gemini_service import generate_gemini_response

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/compliance",
    tags=["Compliance Evaluation"]
)

MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_FILES = 50
MAX_TOTAL_SIZE = 100 * 1024 * 1024

STATUSES = [
    "CONFIRMED",
    "PARTIALLY CONFIRMED",
    "NOT CONFIRMED",
    "HUMAN REVIEW REQUIRED",
]

OUTPUT_COLUMNS = [
    "ATSG Version",
    "Control Number",
    "Rule Requirement",
    "Operation Requirement",
    "Submitted Documents",
    "AI Evaluation Comment - Rule",
    "Human Reviewer Comment - Rule",
    "AI Evaluation Comment - Operation",
    "Human Reviewer Comment - Operation",
    "Rule Assessment Status",
    "Operational Assessment Status",
    "Review Notes",
    "AI Proposed Feedback",
]


def clean(value):
    return "" if value is None else str(value).strip()


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", clean(value).lower())


def find_column(headers, aliases):
    normalized = [normalize(x) for x in headers]

    for alias in aliases:
        target = normalize(alias)
        if target in normalized:
            return normalized.index(target)

    return None


def safe_filename(filename):
    return Path(filename or "unnamed_file").name


def read_evaluation_workbook(content):
    try:
        wb = load_workbook(
            io.BytesIO(content),
            read_only=True,
            data_only=True
        )
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail="Upload a valid .xlsx evaluation workbook."
        ) from exc

    controls = []
    entity = "Entity"
    ats_version = "N/A"
    found_header = False

    required = {
        "control": [
            "Control Number", "Control No.", "Control No", "Control"
        ],
        "rule": ["Rule Requirement"],
        "operation": ["Operation Requirement"],
    }

    for ws in wb.worksheets:
        for row_number, row in enumerate(
            ws.iter_rows(values_only=True), start=1
        ):
            if row_number > 40:
                break

            headers = [clean(x) for x in row]

            control_col = find_column(
                headers, required["control"]
            )
            rule_col = find_column(headers, required["rule"])
            operation_col = find_column(
                headers, required["operation"]
            )

            if None in (control_col, rule_col, operation_col):
                continue

            version_col = find_column(
                headers, ["ATSG Version", "Version"]
            )

            found_header = True

            for data_row in ws.iter_rows(
                min_row=row_number + 1,
                values_only=True
            ):
                control = (
                    data_row[control_col]
                    if control_col < len(data_row) else None
                )

                if not clean(control):
                    continue

                rule = (
                    data_row[rule_col]
                    if rule_col < len(data_row) else None
                )
                operation = (
                    data_row[operation_col]
                    if operation_col < len(data_row) else None
                )
                version = (
                    data_row[version_col]
                    if version_col is not None
                    and version_col < len(data_row)
                    else "N/A"
                )

                controls.append({
                    "control": clean(control),
                    "version": clean(version) or "N/A",
                    "rule": clean(rule) or "N/A",
                    "operation": clean(operation) or "N/A",
                })

            break

        if found_header:
            break

    # Read entity and version metadata.
    for ws in wb.worksheets:
        for row in ws.iter_rows(
            min_row=1,
            max_row=min(ws.max_row, 25),
            values_only=True
        ):
            values = [clean(x) for x in row]

            for index, value in enumerate(values):
                if index + 1 >= len(values):
                    continue

                key = normalize(value)

                if key in (
                    "subsidiaryname", "entityname",
                    "companyname", "subsidiary"
                ) and values[index + 1]:
                    entity = values[index + 1]

                if key in ("atsgversion", "version"):
                    if values[index + 1]:
                        ats_version = values[index + 1]

        if entity != "Entity" and ats_version != "N/A":
            break

    wb.close()

    if not found_header:
        raise HTTPException(
            status_code=400,
            detail=(
                "Evaluation workbook must contain Control Number, "
                "Rule Requirement and Operation Requirement."
            )
        )

    if not controls:
        raise HTTPException(
            status_code=400,
            detail="No control records found in the evaluation workbook."
        )

    return controls, entity, ats_version


def extract_pdf(content):
    reader = PdfReader(io.BytesIO(content))
    parts = []

    for number, page in enumerate(reader.pages, start=1):
        parts.append(f"[Page {number}]")
        parts.append(page.extract_text() or "")

    return "\n".join(parts)


def extract_docx(content):
    document = Document(io.BytesIO(content))
    parts = []

    for number, paragraph in enumerate(
        document.paragraphs, start=1
    ):
        if paragraph.text.strip():
            parts.append(
                f"[Paragraph {number}] {paragraph.text}"
            )

    for table_number, table in enumerate(
        document.tables, start=1
    ):
        parts.append(f"[Table {table_number}]")

        for row_number, row in enumerate(table.rows, start=1):
            parts.append(
                f"[Table {table_number}, Row {row_number}] "
                + " | ".join(cell.text for cell in row.cells)
            )

    return "\n".join(parts)


def extract_pptx(content):
    presentation = Presentation(io.BytesIO(content))
    parts = []

    for slide_number, slide in enumerate(
        presentation.slides, start=1
    ):
        parts.append(f"[Slide {slide_number}]")

        for shape_number, shape in enumerate(
            slide.shapes, start=1
        ):
            if hasattr(shape, "text") and shape.text.strip():
                parts.append(
                    f"[Slide {slide_number}, Shape {shape_number}] "
                    f"{shape.text}"
                )

    return "\n".join(parts)


def extract_xlsx(content):
    wb = load_workbook(
        io.BytesIO(content),
        read_only=True,
        data_only=True
    )

    parts = []

    for ws in wb.worksheets:
        parts.append(f"[Sheet: {ws.title}]")

        for row_number, row in enumerate(
            ws.iter_rows(values_only=True), start=1
        ):
            values = [
                clean(value) for value in row
                if value is not None
            ]

            if values:
                parts.append(
                    f"[Sheet: {ws.title}, Row {row_number}] "
                    + " | ".join(values)
                )

    wb.close()
    return "\n".join(parts)


def extract_evidence(filename, content):
    extension = Path(filename).suffix.lower()

    try:
        if extension == ".pdf":
            text = extract_pdf(content)
        elif extension == ".docx":
            text = extract_docx(content)
        elif extension == ".pptx":
            text = extract_pptx(content)
        elif extension == ".xlsx":
            text = extract_xlsx(content)
        elif extension in (".txt", ".csv", ".log"):
            text = content.decode("utf-8", errors="replace")
        else:
            return {
                "filename": filename,
                "text": "",
                "readability": "Not Reviewable",
                "note": "Unsupported file type or image requiring OCR.",
            }

        if not text.strip():
            return {
                "filename": filename,
                "text": "",
                "readability": "Not Reviewable",
                "note": "No readable text could be extracted.",
            }

        return {
            "filename": filename,
            "text": text[:18000],
            "readability": "Clear and Readable",
            "note": "",
        }

    except Exception:
        logger.exception("Could not extract %s", filename)
        return {
            "filename": filename,
            "text": "",
            "readability": "Not Reviewable",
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
            detail="AI returned invalid JSON. Please retry."
        ) from exc


def build_prompt(controls, evidence):
    control_data = json.dumps(
        controls, ensure_ascii=False
    )

    evidence_data = [
        {
            "filename": item["filename"],
            "readability": item["readability"],
            "note": item["note"],
            "content": item["text"],
        }
        for item in evidence
    ]

    evidence_json = json.dumps(
        evidence_data, ensure_ascii=False
    )

    return f"""
You are a professional ATSG GRC compliance evidence evaluator.

Evaluate submitted evidence against each control requirement.
This is an evidence-based assessment, not a guess.

MANDATORY RULES:

1. Evaluate every control independently.
2. Evaluate Rule Requirement and Operation Requirement separately.
3. Rule and Operation are two distinct assessment points.
4. Never modify or rewrite the original requirements.
5. Use only the uploaded evidence.
6. Never invent evidence, filenames, quotations, page numbers,
   rows, sheets, paragraphs, slides, dates, approvals or references.
7. Do not use external information as evidence.
8. Do not treat a policy or procedure alone as proof that
   an operation was performed.
9. A policy, procedure, defined role, frequency or approval
   may support a Rule assessment when relevant.
10. Operational records, logs, tickets, completed records
    or execution evidence may support an Operation assessment.
11. A document title alone is not proof of relevance.
12. Associate a document only when its actual content supports
    the specific requirement.
13. A single document may support multiple controls only when
    its content genuinely supports each one.
14. Distinguish missing evidence from unclear or conflicting evidence.
15. If evidence is insufficient to make a reliable determination,
    use HUMAN REVIEW REQUIRED.
16. Do not assume that the absence of evidence proves that
    an activity never occurred.
17. Do not confuse a planned activity with a completed activity.
18. Do not treat an uploaded document as compliant merely
    because it contains similar keywords.

ALLOWED STATUS VALUES:
- CONFIRMED
- PARTIALLY CONFIRMED
- NOT CONFIRMED
- HUMAN REVIEW REQUIRED

STATUS GUIDANCE:

CONFIRMED:
The submitted evidence adequately demonstrates the requirement.

PARTIALLY CONFIRMED:
Some requirement elements are demonstrated, but one or more
elements are missing, incomplete or not adequately demonstrated.

NOT CONFIRMED:
The submitted evidence does not demonstrate the requirement,
or demonstrates a material gap.

HUMAN REVIEW REQUIRED:
Evidence is ambiguous, contradictory, unreadable, or requires
a human judgment that cannot reliably be made from the material.

COMMENTS:

Write detailed, neutral, factual comments.
Explain what the evidence demonstrates and what it does not.
Identify specific gaps.
Use exact evidence references only when they are visible
in the extracted content.

For each reference, return:
- filename: exact uploaded filename
- location: exact page, slide, sheet/row, paragraph or table reference
- quote: short exact supporting text from the evidence

Never fabricate a location or quotation.
If an exact reference cannot be established, return an empty list.

AI PROPOSED FEEDBACK:

For each control, provide feedback using exactly these four
section headings:

[Overview]
[Completion criteria]
[Rule criteria]
[Operational criteria]

Provide actionable, evidence-based feedback for partial,
negative or uncertain findings.
Do not invent corrective actions unrelated to the requirement.
If no feedback is needed for a confirmed point, say so.
Do not combine Rule and Operation findings.

RETURN ONLY VALID JSON:

{{
  "results": [
    {{
      "control": "exact control number",
      "submitted_documents": ["exact uploaded filename"],
      "rule": {{
        "status": "PARTIALLY CONFIRMED",
        "comment": "Detailed factual assessment.",
        "references": [
          {{
            "filename": "exact uploaded filename",
            "location": "Page 2",
            "quote": "Exact supporting text"
          }}
        ]
      }},
      "operation": {{
        "status": "NOT CONFIRMED",
        "comment": "Detailed factual assessment.",
        "references": []
      }},
      "review_notes": "Ambiguity, missing context or N/A.",
      "proposed_feedback": {{
        "overview": "Overall feedback.",
        "completion_criteria": "Completion criteria.",
        "rule_criteria": "Rule-specific feedback.",
        "operational_criteria": "Operation-specific feedback."
      }}
    }}
  ]
}}

CONTROLS:
{control_data}

UPLOADED EVIDENCE:
{evidence_json}
"""


def validate_references(references, file_lookup):
    if not isinstance(references, list):
        return []

    valid = []

    for reference in references:
        if not isinstance(reference, dict):
            continue

        filename = clean(reference.get("filename"))
        location = clean(reference.get("location"))
        quote_text = clean(reference.get("quote"))

        if filename not in file_lookup:
            continue

        source_text = file_lookup[filename]["text"]

        if not location or not quote_text:
            continue

        # Do not accept quotations that are absent from extracted content.
        if quote_text.casefold() not in source_text.casefold():
            continue

        # Require the claimed location to be present in extracted content.
        if location.casefold() not in source_text.casefold():
            continue

        valid.append({
            "filename": filename,
            "location": location,
            "quote": quote_text,
        })

    return valid


def format_comment(comment, references):
    comment = clean(comment) or "No reliable assessment comment returned."

    if references:
        citation_lines = [
            f'{r["filename"]} — {r["location"]}'
            for r in references
        ]
        comment += "\n\nEvidence references:\n" + "\n".join(
            dict.fromkeys(citation_lines)
        )

    return comment


def safe_feedback(value):
    if not isinstance(value, dict):
        value = {}

    sections = [
        ("[Overview]", "overview"),
        ("[Completion criteria]", "completion_criteria"),
        ("[Rule criteria]", "rule_criteria"),
        ("[Operational criteria]", "operational_criteria"),
    ]

    return "\n\n".join(
        heading + "\n" + (
            clean(value.get(key)) or "No additional feedback provided."
        )
        for heading, key in sections
    )


def safe_status(value):
    value = clean(value).upper()
    return value if value in STATUSES else "HUMAN REVIEW REQUIRED"


def create_workbook(controls, evidence, parsed, entity, version):
    file_lookup = {
        item["filename"]: item for item in evidence
    }

    ai_results = {}

    for item in parsed.get("results", []):
        if isinstance(item, dict):
            control = clean(item.get("control"))
            if control and control not in ai_results:
                ai_results[control] = item

    wb = Workbook()
    ws = wb.active
    ws.title = "Human Review"
    ws.append(OUTPUT_COLUMNS)

    human_review_rows = []
    missing_rows = []
    ambiguous_rows = []

    for control in controls:
        result = ai_results.get(control["control"])

        if not result:
            result = {}

        submitted = result.get("submitted_documents", [])
        if not isinstance(submitted, list):
            submitted = []

        submitted = list(dict.fromkeys(
            name for name in submitted
            if isinstance(name, str) and name in file_lookup
        ))

        rule = result.get("rule", {})
        operation = result.get("operation", {})

        if not isinstance(rule, dict):
            rule = {}

        if not isinstance(operation, dict):
            operation = {}

        rule_status = safe_status(rule.get("status"))
        operation_status = safe_status(operation.get("status"))

        rule_refs = validate_references(
            rule.get("references", []), file_lookup
        )
        operation_refs = validate_references(
            operation.get("references", []), file_lookup
        )

        rule_comment = format_comment(
            rule.get("comment"), rule_refs
        )
        operation_comment = format_comment(
            operation.get("comment"), operation_refs
        )

        review_notes = clean(
            result.get("review_notes")
        ) or "N/A"

        feedback = safe_feedback(
            result.get("proposed_feedback")
        )

        # If a status is invalid or the AI omitted a control result,
        # force human review rather than silently assuming compliance.
        if not result:
            rule_status = "HUMAN REVIEW REQUIRED"
            operation_status = "HUMAN REVIEW REQUIRED"
            review_notes = "AI did not return this control."

        ws.append([
            control["version"] or version,
            control["control"],
            control["rule"],
            control["operation"],
            ", ".join(submitted) if submitted else "None",
            rule_comment,
            "",
            operation_comment,
            "",
            rule_status,
            operation_status,
            review_notes,
            feedback,
        ])

        row_data = {
            "control": control["control"],
            "rule_status": rule_status,
            "operation_status": operation_status,
            "rule_comment": rule_comment,
            "operation_comment": operation_comment,
            "notes": review_notes,
        }

        if (
            rule_status == "HUMAN REVIEW REQUIRED"
            or operation_status == "HUMAN REVIEW REQUIRED"
        ):
            human_review_rows.append(row_data)

        if (
            rule_status in ("NOT CONFIRMED", "PARTIALLY CONFIRMED")
            or operation_status in ("NOT CONFIRMED", "PARTIALLY CONFIRMED")
        ):
            missing_rows.append(row_data)

        if (
            "ambiguous" in review_notes.lower()
            or "conflict" in review_notes.lower()
            or rule_status == "HUMAN REVIEW REQUIRED"
            or operation_status == "HUMAN REVIEW REQUIRED"
        ):
            ambiguous_rows.append(row_data)

    # Main worksheet formatting.
    header_fill = PatternFill("solid", fgColor="17365D")

    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True
        )

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 42

    widths = [
        15, 18, 42, 42, 38, 55, 35,
        55, 35, 24, 26, 45, 65
    ]

    for index, width in enumerate(widths, start=1):
        ws.column_dimensions[
            get_column_letter(index)
        ].width = width

    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=True
            )

    status_colors = {
        "CONFIRMED": "C6EFCE",
        "PARTIALLY CONFIRMED": "FFEB9C",
        "NOT CONFIRMED": "FFC7CE",
        "HUMAN REVIEW REQUIRED": "D9E1F2",
    }

    for row_number in range(2, ws.max_row + 1):
        for column in (10, 11):
            cell = ws.cell(row_number, column)
            cell.fill = PatternFill(
                "solid",
                fgColor=status_colors[cell.value]
            )

    # Summary sheet.
    summary = wb.create_sheet("Summary")
    summary.append(["Compliance Evaluation Summary"])
    summary.append(["Assessment Status", "Rule Count", "Operation Count"])

    for status in STATUSES:
        rule_count = sum(
            1 for row in ws.iter_rows(min_row=2, values_only=True)
            if row[9] == status
        )
        operation_count = sum(
            1 for row in ws.iter_rows(min_row=2, values_only=True)
            if row[10] == status
        )
        summary.append([status, rule_count, operation_count])

    summary.append([])
    summary.append(["Total Controls", len(controls)])

    # Support sheets.
    def add_support_sheet(title, rows):
        sheet = wb.create_sheet(title)

        sheet.append([
            "Control Number",
            "Rule Status",
            "Operation Status",
            "Rule Assessment",
            "Operation Assessment",
            "Review Notes",
        ])

        for item in rows:
            sheet.append([
                item["control"],
                item["rule_status"],
                item["operation_status"],
                item["rule_comment"],
                item["operation_comment"],
                item["notes"],
            ])

        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(wrap_text=True)

        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions

        for column, width in {
            "A": 18, "B": 25, "C": 25,
            "D": 55, "E": 55, "F": 45
        }.items():
            sheet.column_dimensions[column].width = width

        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(
                    vertical="top",
                    wrap_text=True
                )

        if not rows:
            sheet.append(["No records identified."])

    add_support_sheet(
        "Controls for Human Review", human_review_rows
    )
    add_support_sheet(
        "Missing Evidence", missing_rows
    )
    add_support_sheet(
        "Ambiguous Evidence", ambiguous_rows
    )

    for row in summary.iter_rows():
        for cell in row:
            cell.alignment = Alignment(
                vertical="top",
                wrap_text=True
            )

    summary.column_dimensions["A"].width = 38
    summary.column_dimensions["B"].width = 20
    summary.column_dimensions["C"].width = 22

    for row_number in (1, 2):
        for cell in summary[row_number]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill

    output = io.BytesIO()
    wb.save(output)
    result = output.getvalue()

    # Validate generated workbook structure and record count.
    check = load_workbook(
        io.BytesIO(result),
        read_only=True,
        data_only=True
    )

    expected_sheets = [
        "Human Review",
        "Summary",
        "Controls for Human Review",
        "Missing Evidence",
        "Ambiguous Evidence",
    ]

    if check.sheetnames != expected_sheets:
        check.close()
        raise HTTPException(
            status_code=500,
            detail="Generated workbook sheet validation failed."
        )

    check_ws = check["Human Review"]

    if check_ws.max_row != len(controls) + 1:
        check.close()
        raise HTTPException(
            status_code=500,
            detail="Generated workbook control count is incorrect."
        )

    # Reviewer comment columns must remain blank.
    for row in check_ws.iter_rows(min_row=2, values_only=True):
        if row[6] not in (None, "") or row[8] not in (None, ""):
            check.close()
            raise HTTPException(
                status_code=500,
                detail="Reviewer comment columns must remain blank."
            )

    check.close()

    safe_entity = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        entity
    ).strip("_") or "Entity"

    safe_version = re.sub(
        r"[^A-Za-z0-9_-]+",
        "_",
        version
    ).strip("_") or "Version"

    filename = (
        f"ATSG_{safe_version}_{safe_entity}_"
        f"Human_Review_Workbook_{date.today().isoformat()}.xlsx"
    )

    return result, filename


@router.post("/evaluate")
async def evaluate_compliance(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(...),
    evaluation_scope: str = Form("all"),
    selected_control_numbers: str = Form(""),
):
    if (
        not evaluation_file.filename
        or not evaluation_file.filename.lower().endswith(".xlsx")
    ):
        raise HTTPException(
            status_code=400,
            detail="Evaluation workbook must be an .xlsx file."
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

    controls, entity, version = read_evaluation_workbook(
        evaluation_content
    )

    scope = clean(evaluation_scope).lower()

    if scope not in ("all", "selected"):
        raise HTTPException(
            status_code=400,
            detail="Scope must be 'all' or 'selected'."
        )

    if scope == "selected":
        selected = {
            item.strip()
            for item in re.split(
                r"[,;\n]+", selected_control_numbers
            )
            if item.strip()
        }

        if not selected:
            raise HTTPException(
                status_code=400,
                detail="Enter at least one Control Number."
            )

        known = {item["control"] for item in controls}
        unknown = selected - known

        if unknown:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Unknown Control Number(s): "
                    + ", ".join(sorted(unknown))
                )
            )

        controls = [
            item for item in controls
            if item["control"] in selected
        ]

    evidence = []
    total_size = 0
    seen_filenames = set()

    for uploaded in evidence_files:
        if not uploaded.filename:
            continue

        filename = safe_filename(uploaded.filename)

        if filename in seen_filenames:
            raise HTTPException(
                status_code=400,
                detail=f"Duplicate evidence filename: {filename}"
            )

        seen_filenames.add(filename)

        content = await uploaded.read()
        total_size += len(content)

        if len(content) > MAX_FILE_SIZE:
            raise HTTPException(
                status_code=413,
                detail=f"{filename} exceeds the 20 MB limit."
            )

        if content:
            evidence.append(
                extract_evidence(filename, content)
            )

    if total_size > MAX_TOTAL_SIZE:
        raise HTTPException(
            status_code=413,
            detail="Total evidence upload exceeds 100 MB."
        )

    if not evidence:
        raise HTTPException(
            status_code=400,
            detail="Upload at least one evidence document."
        )

    prompt = build_prompt(controls, evidence)

    try:
        logger.info(
            "Compliance evaluation started: %s controls, %s files",
            len(controls),
            len(evidence)
        )

        response = await generate_gemini_response(prompt)
        parsed = parse_ai_json(response)

        if not isinstance(parsed, dict):
            raise ValueError("AI returned an invalid response.")

        if not isinstance(parsed.get("results"), list):
            raise ValueError("AI response does not contain results.")

        file_bytes, filename = create_workbook(
            controls,
            evidence,
            parsed,
            entity,
            version
        )

        logger.info(
            "Compliance evaluation completed: %s",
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
                    f'attachment; filename="{filename}"; '
                    f"filename*=UTF-8''{encoded_filename}"
                ),
                "Content-Length": str(len(file_bytes)),
                "Cache-Control": "no-store",
            }
        )

    except HTTPException:
        raise

    except Exception as exc:
        logger.exception("Compliance evaluation failed")

        raise HTTPException(
            status_code=502,
            detail=(
                "Compliance evaluation failed. "
                "Check backend logs and try again."
            )
        ) from exc
