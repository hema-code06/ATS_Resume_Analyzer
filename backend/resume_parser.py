"""Resume file reading and formatting checks.

* raw_text_*        : text exactly as written (case and line breaks kept), used for
                      citations and the AI features
* clean_text        : lower-cased, simplified text used by the regex skill engine
* analyze_resume_formatting : page/word counts, images, tables, skill density, contact info
* detect_hidden_text: heuristic scan for white or tiny text (prompt-injection warning)
"""
import io
import re

import pdfplumber
import pytesseract
from docx import Document
from PIL import Image

from guardrails import find_hidden_chars

EMAIL_PATTERN = re.compile(r"[a-z0-9_.+-]+@[a-z0-9-]+\.[a-z0-9-.]+")
PHONE_PATTERN = re.compile(r"(\+?\d[\d\-\s\(\)]{8,}\d)")
IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")

UNSUPPORTED_MESSAGE = "Unsupported file format. Upload PDF, DOCX, JPG, or PNG only."


class UnreadableFile(ValueError):
    """The uploaded file is corrupted, password-protected or not a real PDF/DOCX/image.
    It is a ValueError on purpose: the API turns it into a clear 400 (client error)."""


def clean_text(text: str) -> str:
    """Lower-case, collapse whitespace and drop unusual symbols (used for skill detection)."""
    if not text:
        return ""

    text = text.lower()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[^\w\s\.\,\-\+\/\:\@\(\)]", "", text)

    return text.strip()


# raw text readers
def raw_text_from_pdf(file) -> str:
    try:
        file.seek(0)
        with pdfplumber.open(file) as pdf:
            return "\n".join(page.extract_text() or "" for page in pdf.pages)

    except Exception as e:
        raise UnreadableFile(
            "Could not read this PDF. It may be corrupted or password-protected."
        ) from e


def raw_text_from_docx(file) -> str:
    try:
        file.seek(0)
        doc = Document(file)
        return "\n".join(para.text for para in doc.paragraphs if para.text)

    except Exception as e:
        raise UnreadableFile(
            "Could not read this DOCX. It may be corrupted or password-protected."
        ) from e


def raw_text_from_image(file) -> str:
    try:
        file.seek(0)
        image = Image.open(io.BytesIO(file.read()))
        return pytesseract.image_to_string(image)

    except pytesseract.TesseractNotFoundError as e:
        raise RuntimeError(
            "Image resumes need the Tesseract OCR program, which is not installed on this "
            "server. Please upload a PDF or DOCX instead."
        ) from e

    except Exception as e:
        raise UnreadableFile("Could not read this image. Try a clearer JPG or PNG.") from e


def extract_resume_text_raw(file, filename: str) -> str:
    """Text with its original case and line breaks (used for citations and AI features)."""
    if not filename:
        raise ValueError("Filename is required")

    filename = filename.lower()

    if filename.endswith(".pdf"):
        return raw_text_from_pdf(file)

    if filename.endswith(".docx"):
        return raw_text_from_docx(file)

    if filename.endswith(IMAGE_EXTENSIONS):
        return raw_text_from_image(file)

    raise ValueError(UNSUPPORTED_MESSAGE)


def extract_resume_text(file, filename: str) -> str:
    """Cleaned (lower-case) text for the skill engine."""
    return clean_text(extract_resume_text_raw(file, filename))


# hidden text
def detect_hidden_text(file, filename: str):
    """Heuristic: white / tiny text in a PDF or DOCX. Returns an info dict or None.
    Never raises: this is an extra warning, not a required step."""
    filename = (filename or "").lower()
    try:
        if filename.endswith(".pdf"):
            file.seek(0)
            with pdfplumber.open(file) as pdf:
                chars = [c for page in pdf.pages for c in page.chars]
            return find_hidden_chars(chars)

        if filename.endswith(".docx"):
            file.seek(0)
            return find_hidden_docx_runs(Document(file))
    except Exception:
        return None
    return None


def find_hidden_docx_runs(doc, min_chars: int = 20):
    """Count characters in DOCX runs that are hidden, white or smaller than 2 pt.
    Returns None below `min_chars` (a few characters are not worth a warning)."""
    hidden_chars, sample = 0, []
    for para in doc.paragraphs:
        for run in para.runs:
            text = run.text or ""
            if not text.strip():
                continue
            font = run.font
            is_hidden = bool(font.hidden)
            try:
                rgb = font.color.rgb if font.color is not None else None
                if rgb is not None and str(rgb).upper() == "FFFFFF":
                    is_hidden = True
            except Exception:
                pass  
            if font.size is not None and font.size.pt < 2:
                is_hidden = True
            if is_hidden:
                hidden_chars += len(text.strip())
                if len(sample) < 80:
                    sample.append(text.strip())
    if hidden_chars < min_chars:
        return None
    return {"white_chars": hidden_chars, "tiny_chars": 0, "sample": " ".join(sample)[:80]}


# formatting check
def detect_contact_info(text: str) -> dict:
    return {
        "has_email": bool(EMAIL_PATTERN.search(text)),
        "has_phone": bool(PHONE_PATTERN.search(text)),
    }


def analyze_pdf_structure(file) -> dict:
    file.seek(0)
    with pdfplumber.open(file) as pdf:
        page_count = len(pdf.pages)
        has_images = any(len(page.images) > 0 for page in pdf.pages)
        has_tables = any(len(page.extract_tables()) > 0 for page in pdf.pages)
        word_count = sum(
            len((page.extract_text() or "").split()) for page in pdf.pages
        )

    return {
        "page_count": page_count,
        "word_count": word_count,
        "has_images": has_images,
        "has_tables": has_tables,
    }


def analyze_docx_structure(file) -> dict:
    file.seek(0)
    doc = Document(file)

    word_count = sum(len(p.text.split()) for p in doc.paragraphs if p.text)
    has_tables = len(doc.tables) > 0
    has_images = len(doc.inline_shapes) > 0

    return {
        "page_count": None, 
        "word_count": word_count,
        "has_images": has_images,
        "has_tables": has_tables,
    }


def analyze_resume_formatting(file, filename: str, text: str, skill_count: int) -> dict:
    """Structural checks that commonly break real ATS parsers, plus warnings and a verdict."""
    filename = filename.lower()
    is_image_resume = filename.endswith(IMAGE_EXTENSIONS)

    if filename.endswith(".pdf"):
        result = analyze_pdf_structure(file)
    elif filename.endswith(".docx"):
        result = analyze_docx_structure(file)
    elif is_image_resume:
        result = {
            "page_count": 1,
            "word_count": len(text.split()),
            "has_images": True,
            "has_tables": False,
        }
    else:
        raise ValueError(UNSUPPORTED_MESSAGE)

    result["contact_info"] = detect_contact_info(text)

    # Skill density
    density_pct = round((skill_count / result["word_count"]) * 100, 1) if result["word_count"] else 0.0
    if density_pct >= 6:
        density_label = "Strong"
    elif density_pct >= 3:
        density_label = "Moderate"
    else:
        density_label = "Low"

    result["skill_density"] = {
        "percentage": density_pct,
        "label": density_label,
        "skills_found": skill_count,
        "word_count": result["word_count"],
    }

    warnings = []

    if is_image_resume:
        warnings.append(
            "This resume was submitted as an image file. Most real ATS systems cannot "
            "extract any text from image-based resumes at all - strongly consider "
            "submitting as PDF or DOCX instead."
        )
    elif result["has_images"]:
        warnings.append(
            "Contains embedded images or graphics - many ATS systems can't read text inside images."
        )
    if result["has_tables"]:
        warnings.append(
            "Contains tables - some ATS parsers scramble or drop table content."
        )
    if result["page_count"] and result["page_count"] > 2:
        warnings.append(
            f"{result['page_count']} pages - most ATS/recruiter screens favor 1-2 pages."
        )
    if result["word_count"] < 150:
        warnings.append(
            "Very little extractable text - the resume may be too sparse or mostly image-based."
        )
    if density_pct < 3:
        warnings.append(
            "Low skill keyword density - consider naming more specific tools and technologies."
        )
    if not result["contact_info"]["has_email"]:
        warnings.append("No email address detected.")
    if not result["contact_info"]["has_phone"]:
        warnings.append("No phone number detected.")

    result["warnings"] = warnings
    result["is_ats_friendly"] = len(warnings) == 0

    return result
