from __future__ import annotations

from datetime import datetime
from io import BytesIO

from docx import Document

from transcribe_local.exporters import docx_bytes, pdf_bytes, srt_bytes, txt_bytes, vtt_bytes


def test_txt_and_docx_exports():
    now = datetime(2026, 11, 29, 15, 0)
    txt = txt_bytes("Meeting & Review", "English", "Paragraph one.\n\nParagraph two.", now).decode("utf-8")
    assert "Title: Meeting & Review" in txt
    assert "Paragraph one." in txt

    raw_docx = docx_bytes("Meeting & Review", "English", "Paragraph one.\n\nParagraph two.", now)
    doc = Document(BytesIO(raw_docx))
    texts = [p.text for p in doc.paragraphs if p.text]
    assert "Meeting & Review" in texts
    assert "Paragraph one." in texts
    assert "Paragraph two." in texts


def test_pdf_export_escapes_xml_and_handles_unicode():
    now = datetime(2026, 11, 29, 15, 0)
    raw_pdf = pdf_bytes(
        "Q&A <Draft> & Notes",
        "Nepali / English",
        "Hello <team> & welcome.\n\nनमस्ते सबैलाई। यो परीक्षण हो।",
        now,
    )
    assert raw_pdf.startswith(b"%PDF")
    assert len(raw_pdf) > 500


def test_srt_and_vtt_bytes():
    segs = [{"start": 0.0, "end": 2.0, "text": "Line one"}]
    assert b"Line one" in srt_bytes(segs)
    assert b"WEBVTT" in vtt_bytes(segs)
    assert b"Fallback" in srt_bytes([], "Fallback")
    assert b"Fallback" in vtt_bytes([], "Fallback")
