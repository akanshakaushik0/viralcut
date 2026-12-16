from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Optional

from app.models.schemas import (
    CaptionPosition,
    CaptionStyle,
    TranscriptSegment,
    WordTimestamp,
)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")


def _hex_to_ass_bgr(hex_color: str, alpha: int = 0) -> str:
    """Convert #RRGGBB to ASS &HAABBGGRR format."""
    cleaned = (hex_color or "#FFFFFF").strip().lstrip("#")
    if len(cleaned) != 6:
        cleaned = "FFFFFF"
    r = cleaned[0:2]
    g = cleaned[2:4]
    b = cleaned[4:6]
    return f"&H{alpha:02X}{b.upper()}{g.upper()}{r.upper()}"


def _format_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    secs = seconds % 60.0
    centis = int(round((secs - int(secs)) * 100))
    whole_secs = int(secs)
    if centis >= 100:
        whole_secs += 1
        centis = 0
    return f"{hours}:{minutes:02d}:{whole_secs:02d}.{centis:02d}"


def _format_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    hours = int(seconds // 3600)
    minutes = int((seconds % 3600) // 60)
    whole_secs = int(seconds % 60)
    millis = int(round((seconds - int(seconds)) * 1000))
    if millis >= 1000:
        whole_secs += 1
        millis = 0
    return f"{hours:02d}:{minutes:02d}:{whole_secs:02d},{millis:03d}"


def _escape_ass_text(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _contains_devanagari(segments: Iterable[TranscriptSegment]) -> bool:
    return any(_DEVANAGARI_RE.search(seg.text or "") for seg in segments)


class SubtitleService:
    """Generates animated word-highlighted ASS & SRT subtitles for English and Hindi."""

    def slice_segments_for_clip(
        self,
        transcript: List[TranscriptSegment],
        clip_start: float,
        clip_end: float,
        keywords: Optional[List[str]] = None,
    ) -> List[TranscriptSegment]:
        """Slice full-video transcript into relative [0, clip_duration] subtitle segments."""
        keyword_set = {k.strip().lower() for k in (keywords or []) if k.strip()}
        clip_duration = max(0.1, clip_end - clip_start)
        sliced: List[TranscriptSegment] = []

        for idx, seg in enumerate(transcript):
            if seg.end <= clip_start or seg.start >= clip_end:
                continue

            words: List[WordTimestamp] = []
            if seg.words:
                for w in seg.words:
                    if w.end <= clip_start or w.start >= clip_end:
                        continue
                    rel_start = max(0.0, round(w.start - clip_start, 3))
                    rel_end = min(clip_duration, round(w.end - clip_start, 3))
                    if rel_end <= rel_start:
                        rel_end = min(clip_duration, rel_start + 0.12)
                    clean_token = re.sub(r"[^\w\u0900-\u097F]", "", w.word.lower())
                    is_kw = w.is_keyword or (clean_token in keyword_set) or any(
                        kw in w.word.lower() for kw in keyword_set if len(kw) > 3
                    )
                    words.append(
                        WordTimestamp(
                            word=w.word,
                            start=rel_start,
                            end=rel_end,
                            is_keyword=is_kw,
                        )
                    )
            else:
                # Fallback: synthesize per-word timestamps evenly across the segment
                tokens = [t for t in seg.text.strip().split() if t]
                if tokens:
                    seg_rel_start = max(0.0, seg.start - clip_start)
                    seg_rel_end = min(clip_duration, seg.end - clip_start)
                    step = max(0.08, (seg_rel_end - seg_rel_start) / len(tokens))
                    for i, token in enumerate(tokens):
                        w_start = round(seg_rel_start + i * step, 3)
                        w_end = round(min(seg_rel_end, w_start + step), 3)
                        clean_token = re.sub(r"[^\w\u0900-\u097F]", "", token.lower())
                        words.append(
                            WordTimestamp(
                                word=token,
                                start=w_start,
                                end=max(w_start + 0.08, w_end),
                                is_keyword=(clean_token in keyword_set),
                            )
                        )

            if not words:
                continue

            sliced.append(
                TranscriptSegment(
                    id=len(sliced) + 1,
                    start=words[0].start,
                    end=words[-1].end,
                    text=" ".join(w.word for w in words),
                    words=words,
                )
            )

        return sliced

    def write_ass_and_srt(
        self,
        segments: List[TranscriptSegment],
        style: CaptionStyle,
        ass_path: Path,
        srt_path: Optional[Path] = None,
        canvas_width: int = 1080,
        canvas_height: int = 1920,
    ) -> Path:
        """Write animated ASS subtitle file with word-by-word karaoke highlighting."""
        font_name = style.font_family or "Montserrat"
        # Ensure Hindi Devanagari renders cleanly without missing glyph boxes on Windows/Linux
        if _contains_devanagari(segments) and font_name.lower() in {"montserrat", "impact", "bebas neue"}:
            font_name = "Nirmala UI"

        primary_ass = _hex_to_ass_bgr(style.primary_color)
        highlight_ass = _hex_to_ass_bgr(style.highlight_color)
        outline_ass = _hex_to_ass_bgr(style.outline_color)
        keyword_tint_ass = _hex_to_ass_bgr("#22D3EE")  # high-contrast electric cyan for keywords

        # Alignment & vertical margins scaled to canvas height (above Shorts bottom UI controls)
        is_landscape = canvas_width > canvas_height
        if style.position == CaptionPosition.TOP:
            alignment = 8
            margin_v = 90 if is_landscape else 280
        elif style.position == CaptionPosition.MIDDLE:
            alignment = 5
            margin_v = 20 if is_landscape else 40
        else:
            alignment = 2
            margin_v = 95 if is_landscape else 380

        header = "\n".join(
            [
                "[Script Info]",
                "Title: ViralCut AI Animated Captions",
                "ScriptType: v4.00+",
                "WrapStyle: 0",
                "ScaledBorderAndShadow: yes",
                f"PlayResX: {canvas_width}",
                f"PlayResY: {canvas_height}",
                "",
                "[V4+ Styles]",
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, "
                "Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
                f"Style: Default,{font_name},{style.font_size},{primary_ass},{highlight_ass},{outline_ass},"
                f"&HA0000000,-1,0,0,0,100,100,0,0,1,6,3,{alignment},70,70,{margin_v},1",
                "",
                "[Events]",
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
            ]
        )

        dialogue_lines: List[str] = []
        srt_lines: List[str] = []
        chunk_size = max(2, style.words_per_line)

        # Flatten all words and stitch dangling hyphen fragments (e.g. "co-" + "-workers")
        raw_words: List[WordTimestamp] = []
        for seg in segments:
            if seg.words:
                raw_words.extend(seg.words)
            else:
                tokens = [t for t in seg.text.split() if t]
                if tokens:
                    step = max(0.1, (seg.end - seg.start) / len(tokens))
                    for idx, tok in enumerate(tokens):
                        raw_words.append(
                            WordTimestamp(
                                word=tok,
                                start=seg.start + idx * step,
                                end=seg.start + (idx + 1) * step,
                            )
                        )

        all_words: List[WordTimestamp] = []
        for w in raw_words:
            tok = (w.word or "").strip()
            if not tok:
                continue
            if all_words and (tok.startswith("-") or all_words[-1].word.endswith("-")):
                prev = all_words[-1]
                joined = f"{prev.word}{tok}" if prev.word.endswith("-") and not tok.startswith("-") else f"{prev.word.rstrip('-')}-{tok.lstrip('-')}"
                all_words[-1] = WordTimestamp(
                    word=joined,
                    start=prev.start,
                    end=max(prev.end, w.end),
                    is_keyword=prev.is_keyword or w.is_keyword,
                )
            else:
                all_words.append(w)

        chunks: List[List[WordTimestamp]] = [
            all_words[i : i + chunk_size] for i in range(0, len(all_words), chunk_size)
        ]
        # Avoid a dangling 1-word orphan chunk at the very end (e.g. "-workers")
        if len(chunks) >= 2 and len(chunks[-1]) == 1 and len(chunks[-2]) >= 2:
            moved = chunks[-2].pop()
            chunks[-1].insert(0, moved)

        srt_idx = 1
        for chunk in chunks:
            if not chunk:
                continue

            chunk_start = chunk[0].start
            chunk_end = chunk[-1].end

            # SRT line for the chunk
            chunk_text = " ".join(
                w.word.upper() if style.uppercase else w.word for w in chunk
            )
            srt_lines.append(
                f"{srt_idx}\n{_format_srt_time(chunk_start)} --> {_format_srt_time(chunk_end)}\n{chunk_text}\n"
            )
            srt_idx += 1

            # Word-by-word animated highlight events in ASS
            for active_idx, active_word in enumerate(chunk):
                evt_start = active_word.start
                evt_end = chunk[active_idx + 1].start if active_idx + 1 < len(chunk) else chunk_end
                if evt_end <= evt_start:
                    evt_end = evt_start + 0.12

                parts: List[str] = []
                for j, word_obj in enumerate(chunk):
                    word_txt = word_obj.word.upper() if style.uppercase else word_obj.word
                    escaped = _escape_ass_text(word_txt)
                    if j == active_idx:
                        # Highlighted active word with punchy pop scale
                        parts.append(
                            f"{{\\c{highlight_ass}\\fscx114\\fscy114}}{escaped}{{\\c{primary_ass}\\fscx100\\fscy100}}"
                        )
                    elif word_obj.is_keyword:
                        parts.append(f"{{\\c{keyword_tint_ass}}}{escaped}{{\\c{primary_ass}}}")
                    else:
                        parts.append(escaped)

                rendered_line = " ".join(parts)
                dialogue_lines.append(
                    f"Dialogue: 0,{_format_ass_time(evt_start)},{_format_ass_time(evt_end)},Default,,0,0,0,,{rendered_line}"
                )

        ass_content = header + "\n" + "\n".join(dialogue_lines) + "\n"
        ass_path.parent.mkdir(parents=True, exist_ok=True)
        ass_path.write_text(ass_content, encoding="utf-8")

        if srt_path is not None:
            srt_path.parent.mkdir(parents=True, exist_ok=True)
            srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

        return ass_path
