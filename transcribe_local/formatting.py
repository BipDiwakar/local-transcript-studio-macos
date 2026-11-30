from __future__ import annotations

import re
from typing import Any, Sequence


_SENTENCE_END_RE = re.compile(r"[.!?…。।][\"')\]”’]*$")
_HESITATION_RE = re.compile(r"(?:^|\s)\b(?:um+|uh+|erm+|hmm+|uh-huh|mm-hmm)\b[,\s]*", re.IGNORECASE)
_PARENTHETICAL_FILLER_RE = re.compile(r",\s*(?:you know|i mean)\s*,", re.IGNORECASE)
_STUTTER_RE = re.compile(r"\b(\w+)(\s+\1\b){2,}", re.IGNORECASE)


def _seg_fields(seg: Any) -> tuple[float, float, str]:
    if isinstance(seg, dict):
        return float(seg.get("start", 0.0)), float(seg.get("end", 0.0)), str(seg.get("text", "")).strip()
    return float(seg.start), float(seg.end), str(seg.text).strip()


def assemble_paragraphs(
    segments: Sequence[Any],
    *,
    pause_threshold: float = 1.8,
    hard_break_pause: float = 3.5,
    max_sentences_per_paragraph: int = 5,
) -> str:
    """Group timed speech segments into natural paragraphs using pauses and punctuation."""
    items = [_seg_fields(seg) for seg in segments]
    items = [(start, end, text) for start, end, text in items if text]
    if not items:
        return ""

    paragraphs: list[str] = []
    current_parts: list[str] = []
    sentence_count = 0
    prev_end = items[0][0]
    prev_text = ""

    for idx, (start, end, text) in enumerate(items):
        if idx > 0:
            gap = max(0.0, start - prev_end)
            prev_sentence_ended = bool(_SENTENCE_END_RE.search(prev_text))
            should_break = (
                gap >= hard_break_pause
                or (gap >= pause_threshold and prev_sentence_ended)
                or (sentence_count >= max_sentences_per_paragraph and prev_sentence_ended)
            )
            if should_break and current_parts:
                paragraphs.append(" ".join(current_parts))
                current_parts = []
                sentence_count = 0

        current_parts.append(text)
        sentence_count += len(re.findall(r"[.!?…。।]+(?:\s|$)", text))
        prev_end = end
        prev_text = text

    if current_parts:
        paragraphs.append(" ".join(current_parts))

    return "\n\n".join(paragraphs).strip()


def _clean_paragraph(paragraph: str) -> str:
    cleaned = _PARENTHETICAL_FILLER_RE.sub(",", paragraph)
    cleaned = _HESITATION_RE.sub(" ", cleaned)
    cleaned = _STUTTER_RE.sub(r"\1", cleaned)
    cleaned = re.sub(r"\s+([,.!?;:])", r"\1", cleaned)
    cleaned = re.sub(r"([.!?])([A-Za-z])", r"\1 \2", cleaned)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"^[,;\s]+", "", cleaned)
    return cleaned.strip()


def cleanup_transcript(text: str) -> str:
    """Remove unambiguous filler hesitations and stutters while preserving valid phrasing and paragraphs."""
    if not text.strip():
        return ""
    paragraphs = re.split(r"\n{2,}", text.strip())
    cleaned = [p for p in (_clean_paragraph(para) for para in paragraphs) if p]
    return "\n\n".join(cleaned)


def _capitalize_sentence_start(sentence: str) -> str:
    if not sentence:
        return sentence
    first = sentence[0]
    if first.islower():
        # Preserve camelCase/brand prefixes such as iOS or iPhone when lowercase i precedes uppercase.
        if len(sentence) > 1 and first == "i" and sentence[1].isupper():
            return sentence
        return first.upper() + sentence[1:]
    return sentence


def refine_transcript_format(text: str) -> str:
    """Clean hesitations, normalize sentence capitalization, and regroup overly fragmented lines."""
    cleaned = cleanup_transcript(text)
    if not cleaned:
        return ""

    raw_paragraphs = [p.strip() for p in re.split(r"\n{2,}", cleaned) if p.strip()]
    # If the transcript is shredded into many tiny single-sentence lines, merge into 4-sentence blocks.
    if len(raw_paragraphs) > 4 and all(len(p) < 180 for p in raw_paragraphs[:5]):
        merged_source = " ".join(raw_paragraphs)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", merged_source) if s.strip()]
        polished = [_capitalize_sentence_start(s) for s in sentences]
        return "\n\n".join(" ".join(polished[i : i + 4]) for i in range(0, len(polished), 4))

    formatted_paragraphs: list[str] = []
    for para in raw_paragraphs:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", para) if s.strip()]
        polished = [_capitalize_sentence_start(s) for s in sentences]
        formatted_paragraphs.append(" ".join(polished))
    return "\n\n".join(formatted_paragraphs)


def meeting_notes(text: str) -> str:
    """Extract concise local summary bullets and action items from transcript text."""
    stripped = text.strip()
    if not stripped:
        return "Summary\n- No transcript content yet.\n\nAction Items\n- None detected."

    sentences = re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", stripped))
    sentences = [s.strip() for s in sentences if len(s.strip()) > 20]

    action_patterns = (
        "need to",
        "should",
        "todo",
        "to do",
        "action",
        "follow up",
        "next step",
        "must",
        "make sure",
        "please",
        "let's",
        "let us",
        "will test",
        "will verify",
    )

    seen: set[str] = set()
    actions: list[str] = []
    summary: list[str] = []
    for sentence in sentences:
        norm = sentence.lower()
        if norm in seen:
            continue
        seen.add(norm)
        if any(pattern in norm for pattern in action_patterns):
            if len(actions) < 8:
                actions.append(sentence)
        elif len(summary) < 5:
            summary.append(sentence)

    if not summary:
        summary = sentences[:5] or [stripped[:220]]

    return (
        "Summary\n"
        + "\n".join(f"- {s}" for s in summary)
        + "\n\nAction Items\n"
        + ("\n".join(f"- {s}" for s in actions) if actions else "- Review transcript and assign action owners.")
    )


def reliability_warnings(text: str, detected_probability: float | None = None) -> list[str]:
    warnings: list[str] = []
    words = [w.lower().strip(".,!?;:\"'()") for w in text.split() if w.strip()]
    if 0 < len(words) < 12:
        warnings.append("Transcript is very short; verify audio volume or silence.")
    if len(words) > 80 and len(set(words)) / len(words) < 0.22:
        warnings.append("Transcript looks repetitive; consider retrying with a manual language or higher accuracy.")
    if detected_probability is not None and detected_probability < 0.65:
        warnings.append(
            f"Language auto-detection confidence was low ({detected_probability:.0%}). Select the spoken language explicitly if needed."
        )
    return warnings


def format_timestamp(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"


def _format_sub_time(seconds: float, *, decimal: str) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}{decimal}{ms:03d}"


def timestamped_text(segments: Sequence[Any]) -> str:
    lines = []
    for seg in segments:
        start, _, text = _seg_fields(seg)
        if text:
            lines.append(f"[{format_timestamp(start)}] {text}")
    return "\n\n".join(lines)


def segments_to_srt(segments: Sequence[Any]) -> str:
    blocks: list[str] = []
    idx = 1
    for seg in segments:
        start, end, text = _seg_fields(seg)
        if not text:
            continue
        end = max(end, start + 0.1)
        blocks.append(f"{idx}\n{_format_sub_time(start, decimal=',')} --> {_format_sub_time(end, decimal=',')}\n{text}")
        idx += 1
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def segments_to_vtt(segments: Sequence[Any]) -> str:
    blocks: list[str] = ["WEBVTT"]
    for seg in segments:
        start, end, text = _seg_fields(seg)
        if not text:
            continue
        end = max(end, start + 0.1)
        blocks.append(f"{_format_sub_time(start, decimal='.')} --> {_format_sub_time(end, decimal='.')}\n{text}")
    return "\n\n".join(blocks) + "\n"
