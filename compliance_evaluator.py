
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
from fastapi.responses import StreamingResponse, JSONResponse

from openpyxl import load_workbook, Workbook
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

from pypdf import PdfReader
from docx import Document
from pptx import Presentation
from PIL import Image
import pytesseract
import fitz

from gemini_service import generate_framework_ai_response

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
    framework_version = "N/A"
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

            criticality_col = find_column(headers, ["Criticality", "Priority", "Risk Level"])
            version_col = find_column(
                headers, ["Framework Version", "Version"]
            )
            if version_col is None:
                version_col = next(
                    (index for index, header in enumerate(headers)
                     if normalize(header).endswith("version")),
                    None,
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
                criticality = (
                    data_row[criticality_col]
                    if criticality_col is not None and criticality_col < len(data_row) else "medium"
                )
                if not clean(rule) and not clean(operation):
                    continue

                priority = clean(criticality).lower()
                if priority not in {"critical", "high", "medium", "low"}:
                    priority = "medium"
                controls.append({
                    "control": clean(control),
                    "version": clean(version) or "N/A",
                    "rule": clean(rule) or "N/A",
                    "operation": clean(operation) or "N/A",
                    "criticality": priority,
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
            normalized_row = {normalize(value) for value in values}
            if normalized_row.intersection({
                "controlnumber", "controlno", "rulerequirement", "operationrequirement"
            }):
                continue

            for index, value in enumerate(values):
                if index + 1 >= len(values):
                    continue

                key = normalize(value)

                if key in (
                    "organizationname", "parentorganizationname",
                    "subsidiaryname", "entityname", "companyname", "subsidiary"
                ) and values[index + 1]:
                    entity = values[index + 1]

                if key == "version" or key.endswith("version"):
                    if values[index + 1]:
                        framework_version = values[index + 1]

        if entity != "Entity" and framework_version != "N/A":
            break

    if framework_version == "N/A" and controls:
        versions = {
            item["version"] for item in controls
            if item.get("version") and item["version"] != "N/A"
        }
        if len(versions) == 1:
            framework_version = next(iter(versions))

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

    return controls, entity, framework_version


def extract_pdf(content):
    reader = PdfReader(io.BytesIO(content))
    parts = []
    pdf_for_ocr = None
    for number, page in enumerate(reader.pages, start=1):
        parts.append(f"[Page {number}]")
        page_text = page.extract_text() or ""
        if not page_text.strip():
            try:
                if pdf_for_ocr is None:
                    pdf_for_ocr = fitz.open(stream=content, filetype="pdf")
                pixmap = pdf_for_ocr[number - 1].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
                image = Image.open(io.BytesIO(pixmap.tobytes("png")))
                page_text = pytesseract.image_to_string(image)
            except Exception:
                logger.exception("OCR failed for PDF page %s", number)
        parts.append(page_text)
    if pdf_for_ocr is not None:
        pdf_for_ocr.close()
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
        elif extension in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
            image = Image.open(io.BytesIO(content)).convert("RGB")
            ocr_text = pytesseract.image_to_string(image)
            if len(ocr_text.strip()) < 5:
                return {
                    "filename": filename,
                    "text": "",
                    "readability": "Not Reviewable",
                    "note": "No sufficiently readable text could be extracted from the image; human visual review is required.",
                }
            text = "[Image / Screenshot OCR]\n" + ocr_text
        else:
            return {
                "filename": filename,
                "text": "",
                "readability": "Not Reviewable",
                "note": "Unsupported file type or image requiring OCR.",
            }

        readable_content = re.sub(r"\[Page \d+\]", "", text).strip()
        if not readable_content:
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


def split_requirement_points(value):
    """Keep numbered/bulleted requirement points separate; unnumbered text is one point."""
    text = clean(value)
    if not text or text.upper() in {"N/A", "NOT APPLICABLE"}:
        return []
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    numbered = []
    for line in lines:
        match = re.match(r"^(?:\(?\d+\)?[.)]|[-•])\s*(.+)$", line)
        if match:
            numbered.append(match.group(1).strip())
        elif numbered:
            numbered[-1] += " " + line
    if numbered:
        return numbered
    return [text]


def build_prompt(controls, evidence, module1_report_text="", entity="Entity"):
    control_data = []
    for control in controls:
        control_data.append({
            **control,
            "rule_points": split_requirement_points(control.get("rule")),
            "operation_points": split_requirement_points(control.get("operation")),
        })

    evidence_data = [
        {
            "filename": item["filename"],
            "readability": item["readability"],
            "note": item["note"],
            "content": item["text"],
        }
        for item in evidence
    ]

    return f"""
You are the ATSG GRC Compliance Evaluation Engine for VIGILANT.
Subsidiary / entity being evaluated: {entity}
Evaluate only the supplied controls and uploaded evidence. The original evaluation workbook is read-only.

NON-NEGOTIABLE:
- Preserve control number, version, Rule Requirement and Operation Requirement exactly; do not rewrite them.
- Assess Rule (documented requirements) and Operation (actual execution) independently.
- Each requirement point must have exactly one assessment point, in the same order and with the same numbering. Do not merge, skip or add points.
- A policy, procedure, template or blank form may support Rule but is not proof that an activity occurred.
- Use only uploaded evidence. Never invent a document, quotation, page, section, sheet, row, cell, slide, paragraph, date, activity or reference.
- Absence of evidence is not proof that the activity never occurred; state that it could not be confirmed from submitted evidence.
- Distinguish missing evidence from ambiguity, conflict or unreadability. Use HUMAN REVIEW REQUIRED only when human judgment is genuinely needed, not merely because evidence is missing.
- Only map a file when its actual contents specifically support that requirement. Filename similarity alone is insufficient. A file may support multiple controls only if its content independently supports each.
- Return only the exact uploaded filename for submitted_documents.

STATUSES (exact): CONFIRMED, PARTIALLY CONFIRMED, NOT CONFIRMED, HUMAN REVIEW REQUIRED.
A section status is CONFIRMED only if every applicable point is fully confirmed; PARTIALLY CONFIRMED if at least one point is confirmed/partial and another is not; NOT CONFIRMED if none is confirmed; HUMAN REVIEW REQUIRED if a point cannot be reliably concluded due to ambiguity, conflict, unreadability or interpretation uncertainty.

WRITING STYLE:
- Neutral, professional, specific, evidence-based and auditor-ready.
- Positive: "1. Confirmed from the submitted [document] that [specific fact]. This demonstrates [why it meets the point]. Reference: [verifiable reference]."
- Partial: state what is confirmed, what remains unconfirmed, why, and exactly what evidence is needed.
- Negative Rule: "1. We are unable to confirm that [documented requirement] because [specific evidence gap]. To confirm this requirement, [specific document/information] is required."
- Negative Operation: "1. We could not confirm that [activity] was performed because [specific execution evidence gap]. To confirm this requirement, [specific record/report/log/approval] is required."
- Every positive point must include a reference. Use detailed references only when visible in extracted content. If no precise location is available, reference filename only. Do not fabricate references.
- Keep each point separate and prefix with its exact sequence number using the format "1)".
- For the operation comment, use exactly: "Evaluation result:-\n[Standard Evaluation - Operation]" followed by numbered findings using "1)". For the rule comment, use exactly: "Evaluation result:-\n[Standard Evaluation - Rule]" followed by numbered findings using "1)". Use the supplied confidentiality evaluation example only as a writing-style example, never as evidence or as a finding for another control.

AI PROPOSED FEEDBACK must contain exactly these four headings in this order: [Overview], [Completion criteria], [Rule criteria], [Operational criteria]. For each negative, partial or human-review finding, specify what is missing, why, and the exact action/evidence needed. If all applicable points in a section are confirmed or N/A, use "No feedback" for that section. Do not use "No feedback" for missing or insufficient evidence. If there is no supporting evidence at all for the control, use the subsidiary/entity name and state under all four sections that it has not met the evaluation criteria because no supporting evidence was provided.

Return ONLY valid JSON in this schema:
{{
 "results": [
  {{
   "control": "exact control number",
   "submitted_documents": ["exact filename"],
   "rule": {{
    "status": "NOT CONFIRMED",
    "points": [{{"number": 1, "status": "NOT CONFIRMED", "comment": "Point-wise detailed assessment", "references": [{{"filename":"exact filename","location":"Page 1 / Sheet...","quote":"exact quote"}}], "missing_evidence":"specific missing evidence", "reason":"why it is required", "ambiguous_file":"", "ambiguity":""}}]
   }},
   "operation": {{
    "status": "NOT CONFIRMED",
    "points": [{{"number": 1, "status": "NOT CONFIRMED", "comment": "Point-wise detailed assessment", "references": [], "missing_evidence":"specific missing evidence", "reason":"why it is required", "ambiguous_file":"", "ambiguity":""}}]
   }},
   "review_notes": "Only useful reviewer notes, otherwise N/A",
   "proposed_feedback": {{"overview":"...","completion_criteria":"...","rule_criteria":"...","operational_criteria":"..."}}
  }}
 ]
}}

CONTROLS (rule_points and operation_points are the required one-to-one assessment points):
{json.dumps(control_data, ensure_ascii=False)}

MODULE 1 EVIDENCE COMPLETENESS REPORT (OPTIONAL CONTEXT ONLY; NOT PRIMARY EVIDENCE):
{module1_report_text[:30000] if module1_report_text else "Not provided"}

UPLOADED EVIDENCE:
{json.dumps(evidence_data, ensure_ascii=False)}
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

        # Filename-only references are permitted when no granular location
        # can be established from the submitted evidence.
        if not location and not quote_text:
            valid.append({"filename": filename, "location": "", "quote": ""})
            continue
        if not location or not quote_text:
            continue

        # Do not accept quotations or locations absent from extracted content.
        if quote_text.casefold() not in source_text.casefold():
            continue
        if normalize(location) not in normalize(source_text):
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
    file_lookup = {item["filename"]: item for item in evidence}
    ai_results = {}
    for item in parsed.get("results", []):
        if isinstance(item, dict):
            control_number = clean(item.get("control"))
            if control_number and control_number not in ai_results:
                ai_results[control_number] = item

    wb = Workbook()
    ws = wb.active
    ws.title = "Human Review"
    ws.append(OUTPUT_COLUMNS)
    human_rows, missing_rows, ambiguous_rows = [], [], []

    def normalize_points(section, required_points, file_lookup):
        if not isinstance(section, dict):
            section = {}
        raw_points = section.get("points")
        if not isinstance(raw_points, list):
            raw_points = []
        by_number = {}
        for item in raw_points:
            if isinstance(item, dict):
                try:
                    number = int(item.get("number"))
                except (TypeError, ValueError):
                    continue
                by_number[number] = item
        normalized = []
        for index, requirement in enumerate(required_points, start=1):
            point = by_number.get(index, {})
            status = safe_status(point.get("status")) if point else "HUMAN REVIEW REQUIRED"
            refs = validate_references(point.get("references", []), file_lookup)
            comment = clean(point.get("comment"))
            if not comment:
                comment = (f"{index}. Human review is required because the AI did not return a reliable point-wise assessment for this requirement.")
                status = "HUMAN REVIEW REQUIRED"
            else:
                comment = re.sub(r"^\s*\d+[.)]\s*", "", comment)
                comment = f"{index}) {comment}"
            if refs:
                comment += "\nReference: " + "; ".join(
                    (f'{ref["filename"]}, {ref["location"]}' if ref["location"] else ref["filename"]) for ref in refs
                )
            normalized.append({
                "number": index, "requirement": requirement, "status": status,
                "comment": comment, "reviewer_comment": clean(point.get("reviewer_comment")), "references": refs,
                "missing_evidence": clean(point.get("missing_evidence")),
                "reason": clean(point.get("reason")),
                "ambiguous_file": clean(point.get("ambiguous_file")),
                "ambiguity": clean(point.get("ambiguity")),
            })
        return normalized

    def aggregate_status(points, section, required_text):
        if not required_text or clean(required_text).upper() in {"N/A", "NOT APPLICABLE"}:
            return "CONFIRMED"
        if not points:
            return "CONFIRMED"
        statuses = [point["status"] for point in points]
        if "HUMAN REVIEW REQUIRED" in statuses:
            return "HUMAN REVIEW REQUIRED"
        if all(status == "CONFIRMED" for status in statuses):
            return "CONFIRMED"
        if all(status == "NOT CONFIRMED" for status in statuses):
            return "NOT CONFIRMED"
        return "PARTIALLY CONFIRMED"

    for control in controls:
        result = ai_results.get(control["control"], {})
        rule_required = split_requirement_points(control["rule"])
        operation_required = split_requirement_points(control["operation"])
        rule = result.get("rule", {}) if isinstance(result.get("rule", {}), dict) else {}
        operation = result.get("operation", {}) if isinstance(result.get("operation", {}), dict) else {}
        rule_points = normalize_points(rule, rule_required, file_lookup)
        operation_points = normalize_points(operation, operation_required, file_lookup)

        if not result:
            rule_points = [{"number": i, "requirement": req, "status": "HUMAN REVIEW REQUIRED", "comment": f"{i}. Human review is required because the AI did not return this control.", "reviewer_comment": "", "references": [], "missing_evidence": "Assessment result for this point", "reason": "The model omitted this control", "ambiguous_file": "", "ambiguity": ""} for i, req in enumerate(rule_required, 1)]
            operation_points = [{"number": i, "requirement": req, "status": "HUMAN REVIEW REQUIRED", "comment": f"{i}. Human review is required because the AI did not return this control.", "reviewer_comment": "", "references": [], "missing_evidence": "Assessment result for this point", "reason": "The model omitted this control", "ambiguous_file": "", "ambiguity": ""} for i, req in enumerate(operation_required, 1)]

        rule_status = aggregate_status(rule_points, rule, control["rule"])
        operation_status = aggregate_status(operation_points, operation, control["operation"])
        if not rule_required:
            rule_status = "CONFIRMED"
            rule_comment = "N/A - requirement is explicitly marked Not Applicable; no assessment performed."
        else:
            rule_comment = "Evaluation result:-\n[Standard Evaluation - Rule]\n" + "\n\n".join(p["comment"] for p in rule_points)
        if not operation_required:
            operation_status = "CONFIRMED"
            operation_comment = "N/A - requirement is explicitly marked Not Applicable; no assessment performed."
        else:
            operation_comment = "Evaluation result:-\n[Standard Evaluation - Operation]\n" + "\n\n".join(p["comment"] for p in operation_points)

        submitted = result.get("submitted_documents", [])
        if not isinstance(submitted, list):
            submitted = []
        # Include only exact, uploaded filenames named by the evaluator.
        submitted = list(dict.fromkeys(name for name in submitted if isinstance(name, str) and name in file_lookup))
        feedback = safe_feedback(result.get("proposed_feedback"))
        notes = clean(result.get("review_notes")) or "N/A"
        rule_reviewer_comment = "\n".join(
            f'{point["number"]}) {point["reviewer_comment"]}'
            for point in rule_points if point.get("reviewer_comment")
        )
        operation_reviewer_comment = "\n".join(
            f'{point["number"]}) {point["reviewer_comment"]}'
            for point in operation_points if point.get("reviewer_comment")
        )
        ws.append([
            control["version"] or version, control["control"], control["rule"], control["operation"],
            ", ".join(submitted) if submitted else "None", rule_comment, rule_reviewer_comment, operation_comment, operation_reviewer_comment,
            rule_status, operation_status, notes, feedback,
        ])

        for area, points in (("Rule", rule_points), ("Operation", operation_points)):
            for point in points:
                if point["status"] == "HUMAN REVIEW REQUIRED":
                    human_rows.append([control["control"], area, point["comment"], "; ".join(f'{r["filename"]} — {r["location"]}' for r in point["references"]) or "N/A"])
                if point["status"] in ("NOT CONFIRMED", "PARTIALLY CONFIRMED") or point["missing_evidence"]:
                    missing_rows.append([control["control"], area, point["number"], point["missing_evidence"] or "Specific requirement element is not demonstrated", point["reason"] or "The submitted evidence does not demonstrate this requirement point."])
                if point["ambiguous_file"] or point["ambiguity"]:
                    ambiguous_rows.append([control["control"], area, point["number"], point["ambiguous_file"] or "N/A", point["ambiguity"] or "Evidence requires human interpretation.", "A reliable conclusion cannot be made from the available evidence alone."])

    header_fill = PatternFill("solid", fgColor="17365D")
    status_colors = {"CONFIRMED": "C6EFCE", "PARTIALLY CONFIRMED": "FFEB9C", "NOT CONFIRMED": "FFC7CE", "HUMAN REVIEW REQUIRED": "D9E1F2"}
    widths = [15, 18, 42, 42, 38, 60, 35, 60, 35, 24, 26, 45, 65]
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    ws.row_dimensions[1].height = 42
    for i, width in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = width
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for row_number in range(2, ws.max_row + 1):
        for column in (10, 11):
            ws.cell(row_number, column).fill = PatternFill("solid", fgColor=status_colors[ws.cell(row_number, column).value])

    summary = wb.create_sheet("Summary")
    summary.append(["Compliance Evaluation Summary"])
    summary.append(["Assessment Status", "Rule Count", "Operation Count"])
    for status in STATUSES:
        summary.append([status, sum(1 for row in ws.iter_rows(min_row=2, values_only=True) if row[9] == status), sum(1 for row in ws.iter_rows(min_row=2, values_only=True) if row[10] == status)])
    summary.append([])
    summary.append(["Total Controls", len(controls)])

    def add_table_sheet(title, headers, rows):
        sheet = wb.create_sheet(title)
        sheet.append(headers)
        for item in rows:
            sheet.append(item)
        for cell in sheet[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill
            cell.alignment = Alignment(wrap_text=True, vertical="center")
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = Alignment(vertical="top", wrap_text=True)
        for col in range(1, len(headers) + 1):
            sheet.column_dimensions[get_column_letter(col)].width = 34 if col < 4 else 55
        if not rows:
            sheet.append(["No records identified."])

    add_table_sheet("Controls for Human Review", ["Control Number", "Assessment Area", "Reason human review is required", "Relevant evidence/reference"], human_rows)
    add_table_sheet("Missing Evidence", ["Control Number", "Assessment Area", "Requirement Point", "Missing Information/Evidence", "Reason it is required"], missing_rows)
    add_table_sheet("Ambiguous Evidence", ["Control Number", "Assessment Area", "Requirement Point", "File Name", "What is unclear", "Why human interpretation may be required"], ambiguous_rows)

    for row in summary.iter_rows():
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    summary.column_dimensions["A"].width = 42
    summary.column_dimensions["B"].width = 22
    summary.column_dimensions["C"].width = 24
    for row_number in (1, 2):
        for cell in summary[row_number]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = header_fill

    output = io.BytesIO()
    wb.save(output)
    result = output.getvalue()
    check = load_workbook(io.BytesIO(result), read_only=True, data_only=True)
    expected_sheets = ["Human Review", "Summary", "Controls for Human Review", "Missing Evidence", "Ambiguous Evidence"]
    if check.sheetnames != expected_sheets:
        check.close()
        raise HTTPException(status_code=500, detail="Generated workbook sheet validation failed.")
    check_ws = check["Human Review"]
    if check_ws.max_row != len(controls) + 1 or check_ws.max_column != 13:
        check.close()
        raise HTTPException(status_code=500, detail="Generated workbook control count or column count is incorrect.")
    check.close()

    safe_entity = re.sub(r"[^A-Za-z0-9_-]+", "_", entity).strip("_") or "Entity"
    safe_version = re.sub(r"[^A-Za-z0-9_-]+", "_", version).strip("_") or "Version"
    safe_version = re.sub(r"^ATSG[_-]*", "", safe_version, flags=re.IGNORECASE) or "Version"
    filename = f"ATSG_{safe_version}_{safe_entity}_Human_Review_Workbook.xlsx"
    return result, filename


@router.post("/controls-preview")
async def preview_evaluation_controls(evaluation_file: UploadFile = File(...)):
    """Read an uploaded control workbook and return its controls for selection."""
    if not evaluation_file.filename or not evaluation_file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Upload a valid .xlsx evaluation workbook.")
    content = await evaluation_file.read()
    if len(content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Evaluation workbook exceeds the 20 MB limit.")
    controls, entity, version = read_evaluation_workbook(content)
    return {"entity": entity, "version": version, "count": len(controls), "controls": controls}


@router.post("/source-workbook")
async def create_selected_control_workbook(controls_json: str = Form(...)):
    """Create an in-memory source workbook for the evaluator; no intermediate file is downloaded."""
    try:
        controls = json.loads(controls_json)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Selected controls must be valid JSON.") from exc
    if not isinstance(controls, list) or not controls:
        raise HTTPException(status_code=400, detail="Select at least one control.")
    wb = Workbook()
    ws = wb.active
    ws.title = "Evaluation Controls"
    ws.append(["Framework Version", "Control Number", "Rule Requirement", "Operation Requirement", "Criticality"])
    seen = set()
    for index, item in enumerate(controls, start=1):
        if not isinstance(item, dict):
            continue
        control_no = clean(item.get("control") or item.get("control_number") or item.get("reference") or f"CTRL-{index:03d}")
        if not control_no or control_no in seen:
            continue
        seen.add(control_no)
        rule = clean(item.get("rule") or item.get("statement") or item.get("requirement") or item.get("description"))
        operation = clean(item.get("operation") or item.get("operation_text") or item.get("implementation_guidance"))
        if not rule and not operation:
            continue
        priority = clean(item.get("criticality") or item.get("priority") or "medium").lower()
        if priority not in {"critical", "high", "medium", "low"}:
            priority = "medium"
        ws.append([clean(item.get("version") or item.get("framework_version") or "N/A"), control_no, rule, operation, priority])
    if ws.max_row <= 1:
        raise HTTPException(status_code=422, detail="No selected controls contain a rule or operation requirement.")
    stream = io.BytesIO()
    wb.save(stream)
    stream.seek(0)
    headers = {"Content-Disposition": 'attachment; filename="VIGILANT_Selected_Controls.xlsx"'}
    return StreamingResponse(stream, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers=headers)


@router.post("/evaluate")
async def evaluate_compliance(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(default=[]),
    evaluation_scope: str = Form("all"),
    selected_control_numbers: str = Form(""),
    module1_report: UploadFile | None = File(None),
    response_format: str = Form("xlsx"),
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
    unknown = []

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
        unknown = sorted(selected - known)
        selected_valid = selected & known
        if not selected_valid:
            raise HTTPException(
                status_code=400,
                detail="None of the requested Control Numbers exist in the Evaluation Sheet."
            )
        controls = [item for item in controls if item["control"] in selected_valid]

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

    module1_report_text = ""
    if module1_report is not None and module1_report.filename:
        if not module1_report.filename.lower().endswith(".xlsx"):
            raise HTTPException(status_code=400, detail="Module 1 report must be an .xlsx file.")
        report_bytes = await module1_report.read()
        if len(report_bytes) > MAX_FILE_SIZE:
            raise HTTPException(status_code=413, detail="Module 1 report exceeds the 20 MB limit.")
        module1_report_text = extract_xlsx(report_bytes)

    try:
        logger.info(
            "Compliance evaluation started: %s controls, %s files",
            len(controls),
            len(evidence)
        )

        if not evidence:
            no_evidence_results = []
            for control in controls:
                rule_points = split_requirement_points(control.get("rule"))
                operation_points = split_requirement_points(control.get("operation"))
                rule_feedback = "\n".join(
                    f"{index}) {entity} has not met the evaluation criteria as no supporting evidence was provided."
                    for index, _ in enumerate(rule_points, 1)
                ) or "No feedback"
                operation_feedback = "\n".join(
                    f"{index}) {entity} has not met the evaluation criteria as no supporting evidence was provided."
                    for index, _ in enumerate(operation_points, 1)
                ) or "No feedback"
                no_evidence_results.append({
                    "control": control["control"],
                    "submitted_documents": [],
                    "rule": {"status": "NOT CONFIRMED", "points": [
                        {"number": index, "status": "NOT CONFIRMED", "comment": f"We are unable to confirm that {point} because no supporting evidence was provided. To confirm this requirement, relevant documented evidence is required.", "references": [], "missing_evidence": "Supporting evidence for the documented requirement", "reason": "No supporting evidence was provided.", "ambiguous_file": "", "ambiguity": ""}
                        for index, point in enumerate(rule_points, 1)
                    ]},
                    "operation": {"status": "NOT CONFIRMED", "points": [
                        {"number": index, "status": "NOT CONFIRMED", "comment": f"We could not confirm that {point} was performed because no supporting evidence was provided. To confirm this requirement, relevant execution records or other operational evidence are required.", "references": [], "missing_evidence": "Operational evidence demonstrating execution", "reason": "No supporting evidence was provided.", "ambiguous_file": "", "ambiguity": ""}
                        for index, point in enumerate(operation_points, 1)
                    ]},
                    "review_notes": "No supporting evidence was provided.",
                    "proposed_feedback": {
                        "overview": f"{entity} has not met the evaluation criteria as no supporting evidence was provided.",
                        "completion_criteria": f"{entity} has not met the evaluation criteria as no supporting evidence was provided.",
                        "rule_criteria": rule_feedback,
                        "operational_criteria": operation_feedback,
                    },
                })
            parsed = {"results": no_evidence_results}
        else:
            # Start with small batches. If Groq still reaches its completion
            # limit, recursively split that batch until each control fits.
            async def evaluate_control_batch(batch):
                control_prompt = build_prompt(
                    batch, evidence, module1_report_text, entity
                )
                control_labels = [clean(item.get("control")) for item in batch]
                try:
                    response = await generate_framework_ai_response(control_prompt)
                    control_parsed = parse_ai_json(response)
                    if not isinstance(control_parsed, dict) or not isinstance(control_parsed.get("results"), list):
                        raise ValueError(
                            f"AI response for controls {', '.join(control_labels)} did not contain a results array."
                        )
                    returned = {
                        clean(item.get("control")): item
                        for item in control_parsed["results"]
                        if isinstance(item, dict) and clean(item.get("control"))
                    }
                    missing = [label for label in control_labels if label not in returned]
                    if missing:
                        raise ValueError(
                            f"AI response omitted requested controls: {', '.join(missing)}."
                        )
                    return [returned[label] for label in control_labels]
                except Exception as batch_error:
                    if "truncat" in str(batch_error).lower() and len(batch) > 1:
                        midpoint = max(1, len(batch) // 2)
                        logger.warning(
                            "AI output truncated for %s controls; retrying as smaller batches.",
                            len(batch),
                        )
                        left = await evaluate_control_batch(batch[:midpoint])
                        right = await evaluate_control_batch(batch[midpoint:])
                        return left + right
                    raise

            combined_results = []
            batch_size = 2
            for offset in range(0, len(controls), batch_size):
                batch = controls[offset:offset + batch_size]
                logger.info(
                    "Evaluating compliance controls %s-%s of %s",
                    offset + 1,
                    offset + len(batch),
                    len(controls),
                )
                combined_results.extend(await evaluate_control_batch(batch))
            parsed = {"results": combined_results}

        if not isinstance(parsed, dict):
            raise ValueError("AI returned an invalid response.")

        if not isinstance(parsed.get("results"), list):
            raise ValueError("AI response does not contain results.")

        if clean(response_format).lower() == "json":
            return JSONResponse({
                "entity": entity,
                "version": version,
                "controls": controls,
                "results": parsed.get("results", []),
                "evidence_files": [item["filename"] for item in evidence],
                "unknown_control_numbers": unknown if scope == "selected" else [],
            })
        if clean(response_format).lower() != "xlsx":
            raise HTTPException(status_code=400, detail="response_format must be json or xlsx.")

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
                **({"X-Unknown-Control-Numbers": ", ".join(unknown)} if scope == "selected" and unknown else {}),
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


@router.post("/final-workbook")
async def create_final_review_workbook(
    evaluation_file: UploadFile = File(...),
    review_results: str = Form(...),
    evidence_files: list[UploadFile] = File(default=[]),
):
    """Create the single final ATSG workbook after all on-screen human review is saved."""
    if not evaluation_file.filename or not evaluation_file.filename.lower().endswith(".xlsx"):
        raise HTTPException(status_code=400, detail="Evaluation workbook must be an .xlsx file.")
    evaluation_content = await evaluation_file.read()
    if len(evaluation_content) > MAX_FILE_SIZE:
        raise HTTPException(status_code=413, detail="Evaluation workbook exceeds the 20 MB limit.")
    controls, entity, version = read_evaluation_workbook(evaluation_content)
    try:
        parsed = json.loads(review_results)
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Review results must be valid JSON.") from exc
    if not isinstance(parsed, dict) or not isinstance(parsed.get("results"), list):
        raise HTTPException(status_code=400, detail="Review results must contain a results array.")

    evidence = []
    total_size = 0
    seen = set()
    for uploaded in evidence_files:
        if not uploaded.filename:
            continue
        filename = safe_filename(uploaded.filename)
        if filename in seen:
            raise HTTPException(status_code=400, detail=f"Duplicate evidence filename: {filename}")
        seen.add(filename)
        content = await uploaded.read()
        total_size += len(content)
        if len(content) > MAX_FILE_SIZE or total_size > MAX_TOTAL_SIZE:
            raise HTTPException(status_code=413, detail="Evidence upload exceeds the configured size limit.")
        if content:
            evidence.append(extract_evidence(filename, content))

    valid_controls = {item["control"] for item in controls}
    returned_controls = {clean(item.get("control")) for item in parsed["results"] if isinstance(item, dict)}
    unknown_results = returned_controls - valid_controls
    if unknown_results:
        raise HTTPException(status_code=400, detail="Review results contain unknown controls: " + ", ".join(sorted(unknown_results)))
    if not returned_controls:
        raise HTTPException(status_code=400, detail="No reviewed controls were submitted for final export.")
    # Selected-control assessments intentionally export only the controls that were evaluated.
    controls = [item for item in controls if item["control"] in returned_controls]

    file_bytes, filename = create_workbook(controls, evidence, parsed, entity, version)
    encoded_filename = quote(filename)
    return StreamingResponse(
        io.BytesIO(file_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"; filename*=UTF-8''{encoded_filename}',
            "Content-Length": str(len(file_bytes)),
            "Cache-Control": "no-store",
        },
    )
