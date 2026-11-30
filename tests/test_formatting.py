from __future__ import annotations

from collections import namedtuple

from transcribe_local.formatting import (
    assemble_paragraphs,
    cleanup_transcript,
    format_timestamp,
    meeting_notes,
    refine_transcript_format,
    reliability_warnings,
    segments_to_srt,
    segments_to_vtt,
    timestamped_text,
)

TranscriptSegment = namedtuple("TranscriptSegment", "start end text")


def test_assemble_paragraphs_joins_short_pauses_and_breaks_on_long_pauses():
    segments = [
        TranscriptSegment(0.0, 2.5, "Today we are reviewing the demo"),
        TranscriptSegment(2.7, 5.0, "release and every API metric."),
        TranscriptSegment(7.4, 10.0, "It looks like the audio is clear."),
        TranscriptSegment(10.3, 12.0, "We would like to keep this phrasing."),
    ]
    text = assemble_paragraphs(segments)
    paragraphs = text.split("\n\n")
    assert len(paragraphs) == 2
    assert paragraphs[0] == "Today we are reviewing the demo release and every API metric."
    assert paragraphs[1] == "It looks like the audio is clear. We would like to keep this phrasing."


def test_cleanup_preserves_valid_like_and_removes_fillers():
    raw = "Um, it looks like, uh, we would like to test, erm, API metrics.\n\nYeah, yeah, yeah, we should ship."
    cleaned = cleanup_transcript(raw)
    assert "looks like" in cleaned
    assert "would like to test" in cleaned
    assert "Um" not in cleaned
    assert "uh" not in cleaned.lower().split()
    assert "erm" not in cleaned.lower().split()
    assert "\n\n" in cleaned


def test_refine_transcript_format_preserves_acronyms_and_regroups_shredded_lines():
    shredded = "\n\n".join(
        [
            "good morning everyone.",
            "iOS support is ready.",
            "API metrics look solid.",
            "we will test Sweden.",
            "let us export PDF now.",
        ]
    )
    refined = refine_transcript_format(shredded)
    assert refined.startswith("Good morning everyone. iOS support is ready.")
    assert len(refined.split("\n\n")) == 2


def test_meeting_notes_extracts_summary_and_actions():
    text = (
        "Today we reviewed the roadmap for Local Transcript Studio. "
        "We need to verify PDF exports before Friday. "
        "Please test Nepali and English recordings on M1."
    )
    notes = meeting_notes(text)
    assert "Summary" in notes
    assert "Action Items" in notes
    assert "verify PDF exports" in notes


def test_subtitle_formats_and_timestamps():
    segments = [
        {"start": 1.25, "end": 4.5, "text": "Hello world."},
        {"start": 65.0, "end": 70.125, "text": "Second line."},
    ]
    assert format_timestamp(65.0) == "01:05"
    assert "[01:05] Second line." in timestamped_text(segments)
    srt = segments_to_srt(segments)
    assert "00:00:01,250 --> 00:00:04,500" in srt
    vtt = segments_to_vtt(segments)
    assert vtt.startswith("WEBVTT")
    assert "00:01:05.000 --> 00:01:10.125" in vtt


def test_reliability_warnings():
    assert reliability_warnings("Too short")
    assert reliability_warnings("word " * 100)
    assert reliability_warnings("This is a normal transcript with enough distinct words to pass cleanly.", 0.4)
