import logging
import re
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from courses.models import Material

logger = logging.getLogger(__name__)

MAX_PDF_SIZE_BYTES = 8 * 1024 * 1024
MAX_PDF_PAGES = 20
MAX_PDF_TEXT_CHARS = 5000
MAX_CANDIDATE_MATERIALS = 10
MAX_SELECTED_MATERIALS = 3
MAX_CONTEXT_CHARS = 12000

TOKEN_PATTERN = re.compile(r'\b[a-z0-9]{4,}\b')


def extract_pdf_text(material):
    if Path(material.file.name).suffix.lower() != '.pdf':
        return ''

    try:
        if material.file.size > MAX_PDF_SIZE_BYTES:
            logger.info('Skipping oversized course material %s for AI context.', material.pk)
            return ''

        with material.file.open('rb') as pdf_file:
            reader = PdfReader(pdf_file, strict=False)
            if reader.is_encrypted:
                logger.info('Skipping encrypted course material %s for AI context.', material.pk)
                return ''

            page_text = [
                page.extract_text() or ''
                for page in reader.pages[:MAX_PDF_PAGES]
            ]
    except (OSError, PdfReadError, ValueError):
        logger.warning('Could not extract text from course material %s.', material.pk)
        return ''

    return '\n'.join(page_text).strip()[:MAX_PDF_TEXT_CHARS]


def build_student_course_context(student, question):
    materials = Material.objects.filter(
        course__enrollments__student=student,
    ).select_related('course').order_by('-uploaded_at')[:MAX_CANDIDATE_MATERIALS]

    question_tokens = set(TOKEN_PATTERN.findall(question.casefold()))
    candidates = []
    for material in materials:
        text = extract_pdf_text(material)
        if not text:
            continue

        title_tokens = set(TOKEN_PATTERN.findall(material.title.casefold()))
        text_tokens = set(TOKEN_PATTERN.findall(text.casefold()))
        score = len(question_tokens & title_tokens) * 3 + len(question_tokens & text_tokens)
        candidates.append((score, material, text))

    if not candidates:
        return ''

    candidates.sort(key=lambda candidate: candidate[0], reverse=True)
    relevant = [candidate for candidate in candidates if candidate[0] > 0]
    selected = (relevant or candidates)[:MAX_SELECTED_MATERIALS]

    excerpts = []
    remaining_chars = MAX_CONTEXT_CHARS
    for _, material, text in selected:
        header = f"Course: {material.course.title}\nMaterial: {material.title}\n"
        if remaining_chars <= len(header):
            break
        excerpt = f"{header}{text[:remaining_chars - len(header)]}"
        excerpts.append(excerpt)
        remaining_chars -= len(excerpt)
        if remaining_chars <= 0:
            break

    return '\n\n'.join(excerpts)
