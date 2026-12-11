from __future__ import annotations

from datetime import datetime
from io import BytesIO
from pathlib import Path
from typing import Any, Sequence
from xml.sax.saxutils import escape

from .formatting import segments_to_srt, segments_to_vtt


_UNICODE_FONT_CANDIDATES = (
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
    Path("/Library/Fonts/Arial Unicode.ttf"),
)
_REGISTERED_FONT_NAME: str | None = None


def _pdf_font_name() -> str:
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    global _REGISTERED_FONT_NAME
    if _REGISTERED_FONT_NAME is not None:
        return _REGISTERED_FONT_NAME

    for candidate in _UNICODE_FONT_CANDIDATES:
        if candidate.exists():
            try:
                pdfmetrics.registerFont(TTFont("StudioUnicode", str(candidate)))
                _REGISTERED_FONT_NAME = "StudioUnicode"
                return _REGISTERED_FONT_NAME
            except Exception:
                continue

    _REGISTERED_FONT_NAME = "Helvetica"
    return _REGISTERED_FONT_NAME


def build_export_header(filename: str, language: str, created_at: datetime) -> str:
    return (
        f"Title: {filename}\n"
        f"Selected language: {language}\n"
        f"Date/time: {created_at.strftime('%Y-%m-%d %H:%M')}\n"
    )


def txt_bytes(filename: str, language: str, text: str, created_at: datetime) -> bytes:
    content = f"{build_export_header(filename, language, created_at)}\nTranscription:\n\n{text}\n"
    return content.encode("utf-8")


def docx_bytes(filename: str, language: str, text: str, created_at: datetime) -> bytes:
    from docx import Document

    document = Document()
    document.add_heading(filename, level=1)
    document.add_paragraph(f"Selected language: {language}")
    document.add_paragraph(f"Date/time: {created_at.strftime('%Y-%m-%d %H:%M')}")
    document.add_heading("Transcription", level=2)
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()] or [text]
    for paragraph in paragraphs:
        document.add_paragraph(paragraph)

    output = BytesIO()
    document.save(output)
    output.seek(0)
    return output.read()


def pdf_bytes(filename: str, language: str, text: str, created_at: datetime) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

    output = BytesIO()
    doc = SimpleDocTemplate(
        output,
        pagesize=A4,
        rightMargin=44,
        leftMargin=44,
        topMargin=44,
        bottomMargin=44,
    )
    font_name = _pdf_font_name()
    base_styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        "StudioTitle",
        parent=base_styles["Title"],
        fontName=font_name,
        fontSize=18,
        leading=23,
        alignment=0,
        spaceAfter=8,
    )
    meta_style = ParagraphStyle(
        "StudioMeta",
        parent=base_styles["Normal"],
        fontName=font_name,
        fontSize=9.5,
        leading=13,
        textColor=colors.HexColor("#555555"),
    )
    heading_style = ParagraphStyle(
        "StudioHeading",
        parent=base_styles["Heading2"],
        fontName=font_name,
        fontSize=13,
        leading=17,
        spaceBefore=12,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "StudioBody",
        parent=base_styles["BodyText"],
        fontName=font_name,
        fontSize=10.5,
        leading=15.5,
        spaceAfter=6,
    )

    story = [
        Paragraph(escape(filename), title_style),
        Paragraph(f"Selected language: {escape(language)}", meta_style),
        Paragraph(f"Date/time: {created_at.strftime('%Y-%m-%d %H:%M')}", meta_style),
        Spacer(1, 10),
        HRFlowable(width="100%", thickness=0.6, color=colors.HexColor("#CCCCCC")),
        Paragraph("Transcription", heading_style),
    ]

    paragraphs = [part.strip() for part in text.split("\n") if part.strip()] or [" "]
    for paragraph in paragraphs:
        story.append(Paragraph(escape(paragraph), body_style))
        story.append(Spacer(1, 4))

    doc.build(story)
    output.seek(0)
    return output.read()


def srt_bytes(segments: Sequence[Any], fallback_text: str = "") -> bytes:
    content = segments_to_srt(segments)
    if not content and fallback_text.strip():
        content = f"1\n00:00:00,000 --> 00:00:10,000\n{fallback_text.strip()}\n"
    return content.encode("utf-8")


def vtt_bytes(segments: Sequence[Any], fallback_text: str = "") -> bytes:
    content = segments_to_vtt(segments)
    if len(content.strip()) <= len("WEBVTT") and fallback_text.strip():
        content = f"WEBVTT\n\n00:00:00.000 --> 00:00:10.000\n{fallback_text.strip()}\n"
    return content.encode("utf-8")
