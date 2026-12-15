
import io
import json
import logging
import os
import re
import statistics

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

import pytesseract
import fitz

from PIL import Image, ImageOps, ImageEnhance
from pytesseract import Output

from gemini_service import generate_gemini_response


router = APIRouter(
    prefix="/api/v1/evidence",
    tags=["Evidence Checker"]
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------
# FILE CONFIGURATION
# ---------------------------------------------------------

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
# OCR CONFIGURATION
# ---------------------------------------------------------

TESSERACT_LANG = os.getenv(
    "TESSERACT_LANG",
    "eng+hin+por+jpn+fra+deu+spa"
)

OCR_MIN_CONFIDENCE = int(
    os.getenv("OCR_MIN_CONFIDENCE", "35")
)

OCR_DPI = int(
    os.getenv("OCR_DPI", "200")
)

MAX_OCR_PDF_PAGES = int(
    os.getenv("MAX_OCR_PDF_PAGES", "100")
)

WINDOWS_TESSERACT_PATH = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe"
)

CUSTOM_TESSERACT_PATH = os.getenv("TESSERACT_CMD")

if CUSTOM_TESSERACT_PATH:
    pytesseract.pytesseract.tesseract_cmd = (
        CUSTOM_TESSERACT_PATH
    )

elif os.path.exists(WINDOWS_TESSERACT_PATH):
    pytesseract.pytesseract.tesseract_cmd = (
        WINDOWS_TESSERACT_PATH
    )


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
                "ocr_confidence": None,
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
                "ocr_confidence": None,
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
    header_row = None

    for row in worksheet.iter_rows(
        min_row=1,
        max_row=min(15, worksheet.max_row)
    ):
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

    if header_row is None:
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

    for row_number in range(
        header_row + 1,
        worksheet.max_row + 1
    ):
        control = worksheet.cell(
            row_number,
            control_col
        ).value

        rule = worksheet.cell(
            row_number,
            rule_col
        ).value

        operation = worksheet.cell(
            row_number,
            operation_col
        ).value

        if control is None:
            continue

        controls.append({
            "row_index": len(controls) + 1,
            "control": str(control),
            "version": (
                worksheet.cell(
                    row_number,
                    version_col
                ).value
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

    for row in worksheet.iter_rows(
        min_row=1,
        max_row=min(10, worksheet.max_row)
    ):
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
# OCR IMAGE PREPROCESSING
# ---------------------------------------------------------

def preprocess_image(image):
    """
    Prepare an image for OCR.
    The uploaded original is not modified.
    """

    image = ImageOps.exif_transpose(image)
    image = image.convert("RGB")
    image = ImageOps.grayscale(image)
    image = ImageOps.autocontrast(image)
    image = ImageEnhance.Contrast(image).enhance(1.5)

    return image


# ---------------------------------------------------------
# OCR TEXT EXTRACTION
# ---------------------------------------------------------

def perform_ocr(image):
    """
    Extract text using configured Tesseract languages.

    Returns:
        extracted text
        average OCR confidence
    """

    processed = preprocess_image(image)

    config = "--oem 3 --psm 3"

    data = pytesseract.image_to_data(
        processed,
        lang=TESSERACT_LANG,
        config=config,
        output_type=Output.DICT
    )

    words = []
    confidence_values = []

    for index, word in enumerate(data["text"]):
        word = word.strip()

        if not word:
            continue

        try:
            confidence = float(data["conf"][index])

        except (ValueError, TypeError):
            confidence = -1

        if confidence >= 0:
            words.append(word)
            confidence_values.append(confidence)

    extracted_text = " ".join(words).strip()

    average_confidence = (
        round(statistics.mean(confidence_values), 2)
        if confidence_values else 0
    )

    return extracted_text, average_confidence


# ---------------------------------------------------------
# IMAGE OCR
# ---------------------------------------------------------

def extract_image_ocr(content):
    """
    OCR for PNG, JPG, JPEG, WEBP and BMP files.
    """

    try:
        with Image.open(io.BytesIO(content)) as image:
            text, confidence = perform_ocr(image)

    except pytesseract.TesseractNotFoundError:
        return {
            "text": "",
            "language": "Unknown",
            "readability": "Not Reviewable",
            "ocr_confidence": None,
            "note": (
                "Tesseract OCR engine is not installed "
                "or is not accessible."
            )
        }

    except pytesseract.TesseractError as exc:
        return {
            "text": "",
            "language": "Unknown",
            "readability": "Not Reviewable",
            "ocr_confidence": None,
            "note": (
                "OCR could not run. Check the installed "
                f"language data and Tesseract configuration: {str(exc)}"
            )
        }

    if not text:
        return {
            "text": "",
            "language": "Unknown",
            "readability": "Blank",
            "ocr_confidence": confidence,
            "note": "No readable text was detected by OCR."
        }

    if confidence < OCR_MIN_CONFIDENCE:
        readability = "Not Reviewable"

        note = (
            f"Low OCR confidence ({confidence}%). "
            "Human review is required."
        )

    else:
        readability = "Text Extracted"

        note = (
            "Text extracted using OCR. "
            f"Average OCR confidence: {confidence}%."
        )

    return {
        "text": text[:30000],
        "language": "Not Yet Determined",
        "readability": readability,
        "ocr_confidence": confidence,
        "note": note
    }


# ---------------------------------------------------------
# PDF TEXT EXTRACTION + SCANNED PDF OCR
# ---------------------------------------------------------

def extract_pdf(content):
    """
    Extract embedded PDF text first.

    If a page has no extractable text, OCR is attempted.

    OCR is limited to MAX_OCR_PDF_PAGES pages per document.
    """

    try:
        pdf_reader = PdfReader(io.BytesIO(content))

        pdf_document = fitz.open(
            stream=content,
            filetype="pdf"
        )

    except Exception as exc:
        raise ValueError(
            f"Could not open PDF: {str(exc)}"
        )

    extracted_pages = []
    confidence_values = []
    ocr_pages = []
    skipped_pages = []
    ocr_processed_count = 0
    ocr_error = None

    try:
        for page_number, page in enumerate(pdf_document):

            page_text = ""

            try:
                if page_number < len(pdf_reader.pages):
                    page_text = (
                        pdf_reader.pages[page_number].extract_text()
                        or ""
                    ).strip()

            except Exception:
                page_text = ""

            if page_text:
                extracted_pages.append(page_text)
                continue

            if ocr_processed_count >= MAX_OCR_PDF_PAGES:
                skipped_pages.append(page_number + 1)
                extracted_pages.append("")
                continue

            ocr_processed_count += 1

            try:
                pixmap = page.get_pixmap(
                    dpi=OCR_DPI,
                    alpha=False
                )

                image = Image.open(
                    io.BytesIO(
                        pixmap.tobytes("png")
                    )
                )

                ocr_text, confidence = perform_ocr(image)

                if ocr_text:
                    extracted_pages.append(ocr_text)
                    confidence_values.append(confidence)
                    ocr_pages.append(page_number + 1)

                else:
                    extracted_pages.append("")

            except (
                pytesseract.TesseractNotFoundError,
                pytesseract.TesseractError
            ) as exc:

                ocr_error = str(exc)
                extracted_pages.append("")

            except Exception as exc:

                logger.exception(
                    "OCR failed on PDF page %s",
                    page_number + 1
                )

                ocr_error = str(exc)
                extracted_pages.append("")

    finally:
        pdf_document.close()

    full_text = "\n\n".join(
        text
        for text in extracted_pages
        if text
    ).strip()

    average_confidence = (
        round(statistics.mean(confidence_values), 2)
        if confidence_values else None
    )

    notes = []

    if ocr_pages:
        notes.append(
            f"OCR processed {len(ocr_pages)} scanned page(s)."
        )

        notes.append(
            f"Average OCR confidence: {average_confidence}%."
        )

    if skipped_pages:
        notes.append(
            f"OCR page limit reached. "
            f"{len(skipped_pages)} page(s) were not OCR-processed."
        )

    if ocr_error:
        notes.append(
            f"Some pages could not be OCR-processed: {ocr_error}"
        )

    if not notes:
        notes.append(
            "Text extracted directly from PDF."
        )

    return {
        "text": full_text[:30000],
        "ocr_confidence": average_confidence,
        "ocr_pages": ocr_pages,
        "skipped_ocr_pages": skipped_pages,
        "note": " ".join(notes)
    }


# ---------------------------------------------------------
# DOCX EXTRACTION
# ---------------------------------------------------------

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
                " | ".join(
                    cell.text
                    for cell in row.cells
                )
            )

    return "\n".join(paragraphs)


# ---------------------------------------------------------
# PPTX EXTRACTION
# ---------------------------------------------------------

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
                        " | ".join(
                            cell.text
                            for cell in row.cells
                        )
                    )

    return "\n".join(parts)


# ---------------------------------------------------------
# XLSX EXTRACTION
# ---------------------------------------------------------

def extract_xlsx(content):
    workbook = load_workbook(
        io.BytesIO(content),
        data_only=True
    )

    parts = []

    for worksheet in workbook.worksheets:

        parts.append(
            f"Sheet: {worksheet.title}"
        )

        for row_number, row in enumerate(worksheet.iter_rows(values_only=True), start=1):

            values = [
                str(value).strip()
                for value in row
                if value is not None and str(value).strip()
            ]

            if values:
                # Preserve sheet and row provenance so framework ingestion can
                # map extracted requirements back to their exact source rows.
                parts.append(
                    f"Row {row_number}: " + " | ".join(values)
                )

    return "\n".join(parts)


# ---------------------------------------------------------
# MAIN EVIDENCE EXTRACTION
# ---------------------------------------------------------

def extract_evidence(filename, content):
    extension = Path(filename).suffix.lower()

    try:

        if extension in IMAGE_EXTENSIONS:
            return extract_image_ocr(content)

        if extension == ".pdf":

            pdf_result = extract_pdf(content)

            text = pdf_result["text"]

            if not text:
                readability = "Not Reviewable"

            elif (
                pdf_result["ocr_confidence"] is not None
                and pdf_result["ocr_confidence"] < OCR_MIN_CONFIDENCE
            ):
                readability = "Not Reviewable"

            elif pdf_result["skipped_ocr_pages"]:
                readability = "Not Reviewable"

            elif "could not be OCR-processed" in pdf_result["note"]:
                readability = "Not Reviewable"

            else:
                readability = "Text Extracted"

            if not text and not pdf_result["note"]:
                readability = "Blank"

            return {
                "text": text,
                "language": "Not Yet Determined",
                "readability": readability,
                "ocr_confidence": pdf_result["ocr_confidence"],
                "note": pdf_result["note"],
                "ocr_pages": pdf_result["ocr_pages"],
                "skipped_ocr_pages": pdf_result["skipped_ocr_pages"]
            }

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
                "ocr_confidence": None,
                "note": "Unsupported file format."
            }

        if not text.strip():
            return {
                "text": "",
                "language": "Unknown",
                "readability": "Blank",
                "ocr_confidence": None,
                "note": "No readable text was extracted."
            }

        return {
            "text": text[:30000],
            "language": "Not Yet Determined",
            "readability": "Text Extracted",
            "ocr_confidence": None,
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
            "ocr_confidence": None,
            "note": str(exc)
        }


# ---------------------------------------------------------
# AI RESPONSE PARSING
# ---------------------------------------------------------

def parse_ai_json(response):

    if isinstance(response, dict):
        return response

    if not isinstance(response, str):
        raise ValueError(
            "AI response was not text or JSON."
        )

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
        return json.loads(
            cleaned[start:end + 1]
        )

    raise ValueError(
        "Could not parse JSON from AI response."
    )


# ---------------------------------------------------------
# LANGUAGE INSPECTION
# ---------------------------------------------------------

def build_language_prompt(evidence_data):

    evidence_summary = []

    for item in evidence_data:

        evidence_summary.append({
            "filename": item["filename"],
            "readable_text": item["text"][:5000],
            "readability": item["readability"],
            "ocr_confidence": item.get("ocr_confidence"),
            "ocr_note": item.get("note", "")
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
- If the file is unreadable or blank, use "Unknown".
- If text was extracted through OCR, identify its language from the extracted text.
- Low OCR confidence does not mean the language is automatically Unknown.
- If multiple languages are present, identify the primary language and mention other languages in the language field.
- English-only content should have is_non_english=false.
- Unknown language should have is_non_english=false.

Documents:

{json.dumps(evidence_summary, ensure_ascii=False)}
"""


# IMPORTANT: This function is asynchronous because
# generate_gemini_response() is asynchronous.
async def inspect_languages(evidence_data):

    files = []

    readable_items = [
        item
        for item in evidence_data
        if item["text"].strip()
        and item["readability"] not in [
            "Blank",
            "Corrupted - Not Readable"
        ]
    ]

    ai_files = {}

    if readable_items:

        prompt = build_language_prompt(
            readable_items
        )

        try:

            # FIX: Await the asynchronous AI function.
            response = await generate_gemini_response(prompt)

            result = parse_ai_json(response)

            for item in result.get("files", []):

                filename = item.get("filename")

                if filename:
                    ai_files[filename] = item

        except Exception:

            logger.exception(
                "Language inspection failed."
            )

    for item in evidence_data:

        detected = ai_files.get(
            item["filename"],
            {}
        )

        if item["readability"] in [
            "Blank",
            "Corrupted - Not Readable"
        ] or not item["text"].strip():

            language = "Unknown"
            non_english = False
            confidence = "Low"

        else:

            language = detected.get(
                "language",
                "Unknown"
            )

            non_english = bool(
                detected.get(
                    "is_non_english",
                    False
                )
            )

            confidence = detected.get(
                "confidence",
                "Low"
            )

        raw_language=str(language or "Unknown")
        low_language=raw_language.lower()
        if "japanese" in low_language or "日本語" in raw_language: language="Japanese"
        elif "chinese" in low_language or "中文" in raw_language: language="Chinese"
        elif "english" in low_language: language="English"
        elif "," in raw_language or "/" in raw_language or "mixed" in low_language: language="Mixed"
        elif raw_language.lower() in ("unknown", "not yet determined", ""): language="Other"
        else: language="Other"
        non_english = bool(non_english or language in ("Japanese", "Chinese", "Mixed", "Other"))
        files.append({
            "filename": item["filename"],
            "language": language,
            "is_non_english": non_english,
            "confidence": confidence,
            "readability": item["readability"],
            "ocr_confidence": item.get("ocr_confidence")
        })

    return files


# ---------------------------------------------------------
# MODULE 01 LANGUAGE INSPECTION ENDPOINT
# ---------------------------------------------------------

@router.post("/inspect")
async def inspect_evidence_languages(
    evaluation_file: UploadFile = File(...),
    evidence_files: list[UploadFile] = File(default=[])
):
    """
    Stage 1:
    Inspect evidence languages before completeness review.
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
                "readability": "Not Reviewable",
                "ocr_confidence": None,
                "note": "Unsupported file format."
            })

            continue

        extracted = extract_evidence(
            upload.filename,
            content
        )

        evidence_data.append({
            "filename": upload.filename,
            **extracted
        })

    # FIX: Await asynchronous language inspection.
    language_results = await inspect_languages(
        evidence_data
    )

    non_english_files = [
        item
        for item in language_results
        if item["is_non_english"]
    ]

    return JSONResponse({

        "success": True,

        "files": language_results,

        "non_english_detected": (
            len(non_english_files) > 0
        ),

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

            "ocr_confidence": item.get("ocr_confidence"),

            "note": item["note"],

            "ocr_pages": item.get("ocr_pages", []),

            "skipped_ocr_pages": item.get(
                "skipped_ocr_pages",
                []
            )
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
- Identify evidence relevant to the Rule Requirement and Operation Requirement independently.
- Review every uploaded file against every control by content, regardless of filename/control number.
- Return rule_files and operation_files only for directly relevant evidence.
- Also return rule_potential_files and operation_potential_files for plausible but unverified content matches; these must never count as submitted evidence.
- If a requirement is explicitly N/A or Not Applicable, return its status as Not Applicable. Never infer N/A.
- Use only exact uploaded filenames.
- Summarize what the submitted evidence appears to contain.
- Identify missing evidence or information.
- Do not treat a filename alone as proof of evidence content.
- Do not treat OCR text as proof of document authenticity.
- OCR confidence is an indicator of text extraction quality, not evidence validity.
- If relevant evidence cannot be reliably reviewed, use Not Reviewable.

Allowed evidence statuses:

- Submitted
- Missing
- Not Reviewable
- Not Applicable

Allowed sufficiency levels:

- Submitted
- Partial
- Missing
- Not Reviewable

Readability values in the workbook:
- Clear and Readable
- Blurry
- Partially Visible
- Cropped
- Blank
- Corrupted - Not Readable

If an image has no OCR text, mark its readability as Not Reviewable.
Do not assume its contents.

If OCR has low confidence, treat the extracted content cautiously
and identify it as requiring human review.

If a scanned PDF contains pages that were not OCR-processed,
do not assume those pages contain no evidence.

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
      "rule_potential_files": ["exact filename"],
      "operation_potential_files": ["exact filename"],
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


# ---------------------------------------------------------
# AI RESULT NORMALIZATION
# ---------------------------------------------------------

def normalize_filename_list(
    value,
    valid_filenames
):

    if not isinstance(value, list):
        return []

    return [
        filename
        for filename in value
        if isinstance(filename, str)
        and filename in valid_filenames
    ]


def normalize_status(
    value,
    allowed,
    default
):

    if value in allowed:
        return value

    return default


def normalize_ai_results(
    ai_result,
    controls,
    evidence_data
):

    valid_filenames = {
        item["filename"]
        for item in evidence_data
    }

    returned = ai_result.get(
        "results",
        []
    )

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

            by_control.setdefault(
                str(control),
                []
            ).append(result)

    normalized = []

    for control in controls:

        result = by_row.get(
            str(control["row_index"])
        )

        if result is None:

            matches = by_control.get(
                control["control"],
                []
            )

            if matches:
                result = matches.pop(0)

        if result is None:
            result = {}

        rule_files = normalize_filename_list(result.get("rule_files", []), valid_filenames)
        operation_files = normalize_filename_list(result.get("operation_files", []), valid_filenames)
        rule_potential = normalize_filename_list(result.get("rule_potential_files", []), valid_filenames)
        operation_potential = normalize_filename_list(result.get("operation_potential_files", []), valid_filenames)
        rule_na = str(control.get("rule") or "").strip().lower() in ("n/a", "not applicable")
        operation_na = str(control.get("operation") or "").strip().lower() in ("n/a", "not applicable")
        rule_status = "Not Applicable" if rule_na else normalize_status(result.get("rule_status"), ["Submitted", "Missing", "Not Reviewable", "Not Applicable"], "Missing")
        operation_status = "Not Applicable" if operation_na else normalize_status(result.get("operation_status"), ["Submitted", "Missing", "Not Reviewable", "Not Applicable"], "Missing")
        if not rule_files and rule_status == "Submitted": rule_status = "Missing"
        if not operation_files and operation_status == "Submitted": operation_status = "Missing"
        applicable = [x for x in (rule_status, operation_status) if x != "Not Applicable"]
        if not applicable:
            sufficiency = "Submitted"
        elif any(x == "Not Reviewable" for x in applicable):
            sufficiency = "Not Reviewable"
        elif all(x == "Submitted" for x in applicable):
            sufficiency = "Submitted"
        elif any(x == "Submitted" for x in applicable):
            sufficiency = "Partial"
        else:
            sufficiency = "Missing"

        normalized.append({

            **control,

            "rule_files": rule_files,

            "operation_files": operation_files,
            "rule_potential_files": rule_potential,
            "operation_potential_files": operation_potential,

            "evidence_summary": str(
                result.get(
                    "evidence_summary",
                    ""
                )
            ),

            "rule_status": rule_status,

            "operation_status": operation_status,

            "sufficiency": sufficiency,

            "missing_evidence": str(
                result.get(
                    "missing_evidence",
                    ""
                )
            )
        })

    return normalized


# ---------------------------------------------------------
# EXCEL REPORT GENERATION
# ---------------------------------------------------------

def module1_readability(item):
    value=str(item.get("readability") or "").lower()
    if value in ("blank",): return "Blank"
    if value in ("corrupted - not readable", "corrupted", "not reviewable"):
        if item.get("ocr_confidence") is not None and item.get("ocr_confidence",0) < OCR_MIN_CONFIDENCE: return "Blurry"
        return "Corrupted - Not Readable" if "corrupt" in value else "Blurry"
    if value in ("blurry", "cropped", "partially visible"): return value.title()
    if item.get("ocr_confidence") is not None and item.get("ocr_confidence",0) < OCR_MIN_CONFIDENCE: return "Blurry"
    return "Clear and Readable" if item.get("text", "").strip() else "Blank"

def create_review_workbook(
    controls,
    normalized_results,
    evidence_data,
    language_results
):

    workbook = Workbook()

    worksheet = workbook.active
    worksheet.title = "Evidence Completeness Review"

    summary_sheet = workbook.create_sheet(
        "Summary"
    )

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

        filenames = list(dict.fromkeys(result["rule_files"] + result["operation_files"]))
        potential_files = list(dict.fromkeys(result.get("rule_potential_files", []) + result.get("operation_potential_files", [])))
        submitted_files = "; ".join(filenames) if filenames else "None"
        if potential_files:
            submitted_files += "\nOther Potential Supporting Evidence:\n" + "; ".join(p for p in potential_files if p not in filenames)

        related_names = list(dict.fromkeys(filenames + potential_files))
        related_items = [evidence_by_name[name] for name in related_names if name in evidence_by_name]

        related_languages = [
            language_by_name.get(name, {}).get(
                "language",
                "Unknown"
            )
            for name in filenames
        ]

        languages = (
            "; ".join(dict.fromkeys(related_languages))
            if related_languages
            else "N/A"
        )

        readability_values = [module1_readability(item) for item in related_items]
        if not related_items: readability = "N/A"
        elif "Corrupted - Not Readable" in readability_values: readability = "Corrupted - Not Readable"
        elif "Blurry" in readability_values: readability = "Blurry"
        elif "Cropped" in readability_values: readability = "Cropped"
        elif "Partially Visible" in readability_values: readability = "Partially Visible"
        elif "Blank" in readability_values: readability = "Blank"
        else: readability = "Clear and Readable"

        missing = result["missing_evidence"] or ""
        if result["rule_status"] == "Not Applicable" and result["operation_status"] == "Not Applicable":
            missing = "Both requirements Not Applicable"
        elif not missing:
            missing_parts=[]
            if result["rule_status"] == "Missing": missing_parts.append("Rule evidence")
            if result["operation_status"] == "Missing": missing_parts.append("Operation evidence")
            if result["rule_status"] == "Not Reviewable": missing_parts.append("Rule evidence is not reviewable")
            if result["operation_status"] == "Not Reviewable": missing_parts.append("Operation evidence is not reviewable")
            missing = "; ".join(missing_parts) if missing_parts else "N/A"

        worksheet.append([

            result["control"],

            (
                result["version"] if result["version"] is not None else "N/A"
            ),

            (
                result["rule"] if result["rule"] is not None else "N/A"
            ),

            result["rule_status"],

            (
                result["operation"] if result["operation"] is not None else "N/A"
            ),

            result["operation_status"],

            submitted_files,

            result["evidence_summary"] or ("No evidence submitted" if not related_items else "; ".join(f"{item['filename']}: {item.get('note') or 'Evidence file submitted.'}" for item in related_items)),

            languages,

            readability,

            result["sufficiency"],

            missing
        ])

    # -----------------------------------------------------
    # SUMMARY SHEET
    # -----------------------------------------------------

    summary_sheet.append([
        "Evidence Completeness Review Summary"
    ])

    summary_sheet.append([
        "Generated Date",
        str(date.today())
    ])

    summary_sheet.append([
        "Total Controls",
        len(normalized_results)
    ])

    summary_sheet.append([
        "Controls with Rule Evidence",
        sum(
            1
            for item in normalized_results
            if item["rule_status"] == "Submitted"
        )
    ])

    summary_sheet.append([
        "Controls with Operation Evidence",
        sum(
            1
            for item in normalized_results
            if item["operation_status"] == "Submitted"
        )
    ])

    summary_sheet.append([
        "Controls with Missing Evidence",
        sum(
            1
            for item in normalized_results
            if (
                item["rule_status"] == "Missing"
                or item["operation_status"] == "Missing"
            )
        )
    ])

    summary_sheet.append([
        "Controls Requiring Review",
        sum(
            1
            for item in normalized_results
            if (
                item["rule_status"] == "Not Reviewable"
                or item["operation_status"] == "Not Reviewable"
            )
        )
    ])

    summary_sheet.append([])

    summary_sheet.append([
        "Uploaded Evidence Files"
    ])

    summary_sheet.append([
        "Filename",
        "Language",
        "Readability"
    ])

    for item in evidence_data:

        language = language_by_name.get(
            item["filename"],
            {}
        ).get(
            "language",
            "Unknown"
        )

        summary_sheet.append([

            item["filename"],

            language,

            module1_readability(item)
        ])

    summary_sheet.append([])
    summary_sheet.append(["Files Not in English or Not Readable"])
    summary_sheet.append(["Filename", "Language", "Readability"])
    for item in evidence_data:
        lang=language_by_name.get(item["filename"],{}).get("language","Other")
        readable=module1_readability(item)
        if lang != "English" or readable != "Clear and Readable":
            summary_sheet.append([item["filename"],lang,readable])

    # -----------------------------------------------------
    # FORMATTING
    # -----------------------------------------------------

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

    for sheet in [
        worksheet,
        summary_sheet
    ]:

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

    for index, width in enumerate(
        widths,
        start=1
    ):

        worksheet.column_dimensions[
            get_column_letter(index)
        ].width = width

    for column in range(1, 4):

        summary_sheet.column_dimensions[
            get_column_letter(column)
        ].width = 38

    sufficiency_colors = {"Submitted":"C6EFCE", "Partial":"FFEB9C", "Missing":"FFC7CE", "Not Reviewable":"D9D9D9"}
    for row_number in range(2, worksheet.max_row + 1):
        value = worksheet.cell(row_number, 11).value
        if value in sufficiency_colors:
            worksheet.cell(row_number, 11).fill = PatternFill("solid", fgColor=sufficiency_colors[value])

    # Summary includes the exact sufficiency-level counts required by the module.
    summary_sheet.append([])
    summary_sheet.append(["Sufficiency Level", "Control Count"])
    for level in ["Submitted", "Partial", "Missing", "Not Reviewable"]:
        summary_sheet.append([level, sum(1 for item in normalized_results if item["sufficiency"] == level)])

    output = io.BytesIO()

    workbook.save(output)
    output.seek(0)
    # Re-open and validate exact sheet structure, control count, 12 columns and non-empty cells.
    check=load_workbook(output, read_only=True, data_only=True)
    if check.sheetnames != ["Evidence Completeness Review", "Summary"]:
        raise HTTPException(status_code=500, detail="Evidence Completeness Review validation failed: unexpected sheet structure.")
    check_ws=check["Evidence Completeness Review"]
    if check_ws.max_row != len(controls)+1 or check_ws.max_column != 12:
        raise HTTPException(status_code=500, detail="Evidence Completeness Review validation failed: control count or column count mismatch.")
    for row in check_ws.iter_rows(min_row=2, values_only=True):
        if any(value is None or str(value).strip()=="" for value in row):
            raise HTTPException(status_code=500, detail="Evidence Completeness Review validation failed: an output cell is empty.")
    check.close()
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

    translation_choice: str = Form("not_required"),
    response_format: str = Form("xlsx"),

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

    # FIX: Await asynchronous language inspection.
    language_results = await inspect_languages(
        evidence_data
    )

    non_english_detected = any(
        item["is_non_english"]
        for item in language_results
    )

    if (
        non_english_detected
        and translation_choice == "not_required"
    ):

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

        # FIX: Await the asynchronous AI response.
        response = await generate_gemini_response(
            prompt
        )

        ai_result = parse_ai_json(
            response
        )

        if not isinstance(ai_result, dict):
            raise ValueError(
                "AI response JSON must be an object."
            )

        if not isinstance(ai_result.get("results"), list):
            raise ValueError(
                "AI response JSON does not contain a valid results list."
            )

    except Exception as exc:

        logger.exception(
            "Evidence completeness analysis failed."
        )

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

    if str(response_format).strip().lower() == "json":
        return JSONResponse({
            "entity": entity,
            "controls_checked": len(normalized_results),
            "submitted": sum(1 for x in normalized_results if x.get("sufficiency") == "Submitted"),
            "partial": sum(1 for x in normalized_results if x.get("sufficiency") == "Partial"),
            "missing": sum(1 for x in normalized_results if x.get("sufficiency") == "Missing"),
            "not_reviewable": sum(1 for x in normalized_results if x.get("sufficiency") == "Not Reviewable"),
            "results": normalized_results,
            "languages": language_results,
        })
    if str(response_format).strip().lower() != "xlsx":
        raise HTTPException(status_code=400, detail="response_format must be json or xlsx.")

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
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Controls-Checked": str(len(normalized_results)),
            "X-Submitted": str(sum(1 for x in normalized_results if x.get("sufficiency") == "Submitted")),
            "X-Partial": str(sum(1 for x in normalized_results if x.get("sufficiency") == "Partial")),
            "X-Missing": str(sum(1 for x in normalized_results if x.get("sufficiency") == "Missing")),
            "X-Not-Reviewable": str(sum(1 for x in normalized_results if x.get("sufficiency") == "Not Reviewable")),
        }

    )
