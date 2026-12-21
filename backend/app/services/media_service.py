from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape
import os
import re
from pypdf import PdfReader
from docx import Document
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from pptx.util import Inches, Pt
from reportlab.lib.pagesizes import A4
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer

MAX_FILE_SIZE = 20 * 1024 * 1024

SUPPORTED_INPUTS = {".pdf", ".docx", ".xlsx", ".pptx", ".txt", ".csv"}
SUPPORTED_OUTPUTS = {"pdf", "docx", "xlsx", "pptx"}

def extract_document(filename: str, content: bytes) -> dict:
    if len(content) > MAX_FILE_SIZE:
        raise ValueError("File exceeds the 20 MB limit.")

    extension = Path(filename).suffix.lower()
    if extension not in SUPPORTED_INPUTS:
        raise ValueError("Unsupported file format.")

    text_parts = []

    if extension == ".pdf":
        reader = PdfReader(BytesIO(content))
        if reader.is_encrypted:
            raise ValueError("Encrypted PDF files are not supported.")
        for page_number, page in enumerate(reader.pages, 1):
            text_parts.append(f"[Page {page_number}]\n{page.extract_text() or ''}")

    elif extension == ".docx":
        document = Document(BytesIO(content))
        text_parts.extend(p.text for p in document.paragraphs if p.text.strip())
        for table in document.tables:
            for row in table.rows:
                text_parts.append(" | ".join(cell.text for cell in row.cells))

    elif extension == ".xlsx":
        workbook = load_workbook(BytesIO(content), read_only=True, data_only=True)
        for sheet in workbook.worksheets:
            text_parts.append(f"[Sheet: {sheet.title}]")
            for row in sheet.iter_rows(values_only=True):
                values = [str(value) if value is not None else "" for value in row]
                if any(values):
                    text_parts.append(" | ".join(values))
        workbook.close()

    elif extension == ".pptx":
        presentation = Presentation(BytesIO(content))
        for index, slide in enumerate(presentation.slides, 1):
            text_parts.append(f"[Slide {index}]")
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False):
                    value = shape.text.strip()
                    if value:
                        text_parts.append(value)
                if getattr(shape, "has_table", False):
                    for row in shape.table.rows:
                        text_parts.append(" | ".join(cell.text for cell in row.cells))

    else:
        text_parts.append(content.decode("utf-8-sig", errors="replace"))

    extracted = "\n".join(text_parts).strip()
    if not extracted:
        extracted = "No readable text was found in this file."

    return {
        "filename": Path(filename).name,
        "format": extension.lstrip("."),
        "characters": len(extracted),
        "text": extracted[:200000],
        "truncated": len(extracted) > 200000,
    }


def _pdf_font_name():
    candidates = [
        os.getenv("AINOVA_PDF_FONT", ""),
        r"C:\Windows\Fonts\tahoma.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed.ttf",
    ]
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            try:
                pdfmetrics.registerFont(TTFont("AINovaUnicode", candidate))
                return "AINovaUnicode"
            except Exception:
                continue
    return "Helvetica"


def _pdf_text(value: str) -> str:
    if re.search(r"[\u0600-\u06FF]", value):
        try:
            import arabic_reshaper
            from bidi.algorithm import get_display
            return get_display(arabic_reshaper.reshape(value))
        except ImportError:
            return value
    return value


def create_document(title: str, content: str, output_format: str) -> tuple[bytes, str, str]:
    output_format = output_format.lower().strip()
    if output_format not in SUPPORTED_OUTPUTS:
        raise ValueError("Supported output formats: pdf, docx, xlsx, pptx.")

    title = title.strip()[:180] or "AI Nova Document"
    content = content[:200000]
    buffer = BytesIO()

    if output_format == "pdf":
        document = SimpleDocTemplate(
            buffer, pagesize=A4,
            rightMargin=20 * mm, leftMargin=20 * mm,
            topMargin=20 * mm, bottomMargin=20 * mm
        )
        styles = getSampleStyleSheet()
        font_name = _pdf_font_name()
        title_style = ParagraphStyle(
            "NovaTitle", parent=styles["Title"], alignment=TA_RIGHT,
            fontName=font_name, fontSize=18, leading=26, spaceAfter=16,
            wordWrap="RTL"
        )
        body_style = ParagraphStyle(
            "NovaBody", parent=styles["BodyText"], alignment=TA_RIGHT,
            fontName=font_name, fontSize=10, leading=17, spaceAfter=7,
            wordWrap="RTL"
        )
        story = [Paragraph(escape(_pdf_text(title)), title_style), Spacer(1, 5)]
        for line in content.splitlines():
            if line.strip():
                story.append(Paragraph(escape(_pdf_text(line)), body_style))
            else:
                story.append(Spacer(1, 5))
        document.build(story)
        mime = "application/pdf"

    elif output_format == "docx":
        document = Document()
        document.add_heading(title, 0)
        for line in content.splitlines():
            document.add_paragraph(line)
        document.save(buffer)
        mime = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    elif output_format == "xlsx":
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = "AI Nova"
        sheet.append([title])
        for line in content.splitlines():
            sheet.append([line])
        sheet.column_dimensions["A"].width = 90
        workbook.save(buffer)
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

    else:
        presentation = Presentation()
        slides = content.split("\n---\n")
        for index, slide_text in enumerate(slides):
            layout = presentation.slide_layouts[0] if index == 0 else presentation.slide_layouts[1]
            slide = presentation.slides.add_slide(layout)
            lines = slide_text.splitlines()
            slide_title = title if index == 0 else (lines[0][:200] if lines else f"Slide {index + 1}")
            slide.shapes.title.text = slide_title
            body = "\n".join(lines[1:] if index == 0 else lines[1:])
            if slide.placeholders and len(slide.placeholders) > 1:
                slide.placeholders[1].text = body
        presentation.save(buffer)
        mime = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

    buffer.seek(0)
    return buffer.getvalue(), mime, output_format
