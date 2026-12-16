from __future__ import annotations

import json
import logging
import re
from abc import ABC, abstractmethod
from typing import List, Optional

import httpx
from pydantic import BaseModel, Field

from app.core.config import Settings, get_settings
from app.core.exceptions import AIAnalysisError, MissingAPIKeyError
from app.models.schemas import (
    ClipCommentaryPlan,
    HighlightMoment,
    StoryPlan,
    StoryScene,
    SummaryBeat,
    SummaryPlan,
    TranscriptSegment,
    WordTimestamp,
)

logger = logging.getLogger(__name__)


class _AIHighlightEnvelope(BaseModel):
    highlights: List[HighlightMoment] = Field(default_factory=list)


class _ProofreadLinesEnvelope(BaseModel):
    lines: List[str] = Field(default_factory=list)


class _StorySceneDraft(BaseModel):
    index: int
    scene_title: str
    narration: str
    visual_description: str
    character_name: str = "Aarav"
    character_emotion: str = "focused"
    camera_motion: str = "zoom_in"
    mood: str = "cyber_purple"
    environment: str = "night_desk"
    pose: str = "talking_gesture"


class _StoryPlanDraft(BaseModel):
    title: str
    description: str
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    scenes: List[_StorySceneDraft] = Field(default_factory=list)


def _build_summary_prompt(transcript_text: str, video_duration: float, language: str) -> str:
    return f"""You are an expert YouTube Shorts editor creating a crisp 25-38 second (MAX 40 seconds) AI Summary Video of a {video_duration:.1f}s long-form video.
Language for narration: {language}. (If "hi", write natural conversational Hindi/Devanagari; otherwise write crisp engaging English.)

TASK:
1. Summarize the core message and biggest takeaways of the entire video into 3-4 tight spoken narration beats (total ~65-90 words so it reads aloud in ~28-38 seconds, never over 40 seconds).
2. For each beat, pick the most visually relevant timestamp window [visual_start_time, visual_end_time] (each 6-10 seconds long, within 0.0 to {video_duration:.2f}) from the transcript so the video editor can show matching footage while the AI voiceover speaks.
3. Provide a clear non-clickbait YouTube Shorts title, short description, 4-5 hashtags, and 3-5 keywords.

Return ONLY valid JSON:
{{
  "title": "...",
  "description": "...",
  "hashtags": ["#Shorts", "..."],
  "keywords": ["..."],
  "beats": [
    {{
      "narration": "...",
      "visual_start_time": 12.0,
      "visual_end_time": 22.0
    }}
  ]
}}

TRANSCRIPT:
{transcript_text}
"""


def _build_story_prompt(
    story_prompt: str,
    scene_count: int,
    language: str,
    character_name: str,
    character_style: str,
) -> str:
    return f"""You are a creative AI Video Director turning a user's story or scene outline into a complete multi-scene narrated video with a recurring face character.

USER STORY / SCENES INPUT:
{story_prompt}

SETTINGS:
- Target scenes: {scene_count} (if the user explicitly wrote scenes, preserve every scene in order and enhance narration/visuals without losing their plot!)
- Language: {language} (if "hi", write expressive conversational Hindi in Devanagari script for narration AND scene_title; if "en", write engaging English)
- Lead Character Name: {character_name}
- Visual Style: {character_style}

FOR EACH SCENE OUTPUT:
- index (1..N)
- scene_title (short 3-6 word label)
- narration (2-3 spoken sentences, vivid and well-paced for voiceover)
- visual_description (concise art direction describing character action, expression, lighting, and setting)
- character_name (usually "{character_name}" or another speaker if dialogue occurs)
- character_emotion: one of ["happy", "focused", "surprised", "determined", "excited", "serious"]
- camera_motion: one of ["zoom_in", "zoom_out", "pan_left", "pan_right"]
- mood: one of ["cyber_purple", "warm_sunset", "noir_dark", "emerald_tech", "golden_dawn"]
- environment: one of ["night_desk", "village_sunrise", "city_skyline", "stage_spotlight", "tech_lab", "farm_field", "stormy_road"]
- pose: one of ["talking_gesture", "typing_laptop", "walking_forward", "celebrating", "thinking_chin", "presenting_chart"]

Also include engaging YouTube title, description, 4-6 hashtags, and 4-6 keywords.
Return ONLY valid JSON matching the schema.
"""


def _build_commentary_prompt(clip_title: str, clip_transcript: str, language: str) -> str:
    return f"""You are a YouTube Shorts commentary & educational creator making a clip transformative and engaging.
Language: {language} (If "hi", write natural conversational Hindi in Devanagari; otherwise write crisp English.)

CLIP TITLE: {clip_title}
CLIP TRANSCRIPT: {clip_transcript}

TASK:
1. intro_hook_text: Write a punchy 4-7 word hook banner summarizing the core lesson/insight (no misleading clickbait).
2. commentary_script: Write ONE razor-sharp 6-9 word spoken intro hook (strictly 2 to 3 seconds when read aloud) that sparks curiosity right before the speaker begins.

Return ONLY valid JSON:
{{
  "intro_hook_text": "...",
  "commentary_script": "..."
}}
"""


def _format_transcript_for_llm(segments: List[TranscriptSegment]) -> str:
    """Format timestamped transcript compactly; merge long livestreams into ~25s blocks."""
    if len(segments) <= 400:
        return "\n".join(f"[{seg.start:.1f}s-{seg.end:.1f}s] {seg.text}" for seg in segments)

    lines: List[str] = []
    block_start: Optional[float] = None
    block_end = 0.0
    block_texts: List[str] = []
    for seg in segments:
        txt = (seg.text or "").strip()
        if not txt:
            continue
        if block_start is None:
            block_start = seg.start
        block_end = seg.end
        block_texts.append(txt)
        if (block_end - block_start) >= 25.0 or len(block_texts) >= 6:
            lines.append(f"[{block_start:.1f}s-{block_end:.1f}s] {' '.join(block_texts)}")
            block_start = None
            block_texts = []
    if block_start is not None and block_texts:
        lines.append(f"[{block_start:.1f}s-{block_end:.1f}s] {' '.join(block_texts)}")
    return "\n".join(lines)


def _build_analysis_prompt(
    transcript_text: str,
    video_duration: float,
    target_clips: int,
    language: str,
) -> str:
    min_len = 15.0 if video_duration >= 20.0 else max(6.0, round(video_duration * 0.4, 1))
    max_len = 40.0 if video_duration >= 40.0 else max(min_len + 2.0, round(video_duration, 1))

    return f"""You are a senior viral YouTube Shorts producer and content strategist.
Analyze the timestamped transcript below (total video duration: {video_duration:.2f} seconds, language: {language}).

TASK:
Select up to {target_clips} (aim for 5-10 when video length allows, or the best non-overlapping moments if shorter) standalone, engaging moments suitable for YouTube Shorts.

SELECTION CRITERIA:
Prioritize moments containing:
1. Interesting statements or counter-intuitive hooks
2. Surprising facts or statistics
3. Strong, clear opinions
4. Emotional or high-energy moments
5. High educational value / actionable takeaways
6. Compelling storytelling arcs with a clear payoff

STRICT TIMESTAMP & BOUNDARY RULES:
- Target clip duration: {min_len:.0f}s to {max_len:.0f}s each (aim for a mix of punchy ~15s, ~30s, and max 40s clips; NEVER exceed {max_len:.0f}s).
- Start and end timestamps MUST align with natural sentence boundaries from the transcript timestamps.
- NEVER start mid-sentence or cut off abruptly before a thought completes.
- Avoid overlapping clips unless the source video is too short to extract distinct segments.

METADATA RULES (PER CLIP):
- title: Engaging, authentic YouTube Shorts title (under 75 chars). NO misleading clickbait.
- description: Concise 1-2 sentence YouTube Shorts description summarizing the value of the clip.
- hashtags: 4-6 relevant hashtags (e.g. ["#Shorts", "#AI", ...]).
- keywords: 3-6 important words/phrases actually spoken in that clip to emphasize in animated captions.
- viral_score: Integer 1-100 estimating engagement potential.
- reason_tags: 2-4 tags from ["Interesting Statement", "Surprising Fact", "Strong Opinion", "Emotional Moment", "Educational Value", "Storytelling"].
- hook_summary: 1 sentence explaining why this moment works as a Short.

OUTPUT FORMAT:
Return ONLY valid JSON matching this schema:
{{
  "highlights": [
    {{
      "start_time": 12.4,
      "end_time": 54.8,
      "viral_score": 91,
      "reason_tags": ["Educational Value", "Strong Opinion"],
      "hook_summary": "...",
      "title": "...",
      "description": "...",
      "hashtags": ["#Shorts", "..."],
      "keywords": ["word1", "word2"]
    }}
  ]
}}

TRANSCRIPT:
{transcript_text}
"""


def _snap_to_sentence_boundaries(
    moments: List[HighlightMoment],
    segments: List[TranscriptSegment],
    video_duration: float,
) -> List[HighlightMoment]:
    """Refine LLM timestamps onto exact transcript segment boundaries so clips never start/end mid-word."""
    if not segments:
        return moments

    refined: List[HighlightMoment] = []
    for m in moments:
        start = max(0.0, min(m.start_time, video_duration - 2.0))
        end = min(video_duration, max(m.end_time, start + 5.0))

        # Snap start to nearest segment start within 2.5s
        best_start_seg = min(segments, key=lambda s: abs(s.start - start))
        if abs(best_start_seg.start - start) <= 3.0:
            start = best_start_seg.start

        # Snap end to nearest segment end within 3.5s
        best_end_seg = min(segments, key=lambda s: abs(s.end - end))
        if abs(best_end_seg.end - end) <= 4.0 and best_end_seg.end > start + 4.0:
            end = best_end_seg.end

        # Enforce 15s min (when video >= 20s) and hard 40s max cap on sentence boundaries
        if video_duration >= 20.0 and (end - start) < 15.0:
            ext_candidates = [s for s in segments if start + 15.0 <= s.end <= min(video_duration, start + 38.0)]
            if ext_candidates:
                end = ext_candidates[0].end
            else:
                end = min(video_duration, start + 30.0)

        if (end - start) > 40.0:
            capped_target = start + 40.0
            candidate_segs = [s for s in segments if start + 15.0 <= s.end <= capped_target]
            if candidate_segs:
                end = candidate_segs[-1].end
            else:
                end = min(video_duration, start + 40.0)

        m.start_time = round(max(0.0, start), 2)
        m.end_time = round(min(video_duration, end), 2)
        if m.end_time - m.start_time >= 3.0:
            refined.append(m)

    refined.sort(key=lambda x: x.viral_score, reverse=True)
    return refined


def _extract_json_block(raw_text: str) -> dict:
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    return json.loads(cleaned)


def _build_visual_highlights_prompt(
    video_title: str,
    video_duration: float,
    candidate_windows: List[dict],
    target_clips: int,
    language: str,
) -> str:
    windows_txt = "\n".join(
        f"- Window {i + 1}: {w['start_time']:.2f}s -> {w['end_time']:.2f}s (visual_motion_score={w.get('activity_score', 50)})"
        for i, w in enumerate(candidate_windows)
    )
    return f"""You are an expert YouTube Shorts producer creating {target_clips} engaging 9:16 Shorts from a video that has no spoken audio track (visual/gameplay/silent footage).
Video Title / Topic: {video_title}
Total Duration: {video_duration:.1f}s
Output Language: {language} (If "hi", write natural Hindi/Hinglish titles & hooks; otherwise crisp English.)

CANDIDATE HIGH-ACTION WINDOWS:
{windows_txt}

TASK:
Select the best {target_clips} windows (15s, 30s, or MAX 40s each — never exceed 40s per clip) and write:
- Non-clickbait, high-curiosity YouTube Shorts titles tailored to "{video_title}"
- Short description, 4-5 hashtags (#Shorts, etc.), 3-5 keywords
- Crisp hook_summary describing the visual highlight
- viral_score (70-98) and reason_tags (e.g. ["High Action", "Visual Hook", "Story Moment"])

Return ONLY valid JSON matching the highlights schema:
{{
  "highlights": [
    {{
      "start_time": 12.0,
      "end_time": 42.0,
      "viral_score": 90,
      "reason_tags": ["High Action", "Visual Hook"],
      "hook_summary": "...",
      "title": "...",
      "description": "...",
      "hashtags": ["#Shorts", "..."],
      "keywords": ["..."]
    }}
  ]
}}
"""


def _fallback_visual_highlights(
    video_title: str,
    video_duration: float,
    candidate_windows: List[dict],
    target_clips: int,
) -> List[HighlightMoment]:
    clean_title = re.sub(r"\.f\d{2,4}$", "", video_title or "Highlight Video", flags=re.IGNORECASE).strip()
    base_words = [w for w in re.split(r"[^a-zA-Z0-9]+", clean_title.lower()) if len(w) > 3][:4] or ["shorts", "viral", "highlights"]
    ranked = sorted(candidate_windows, key=lambda w: w.get("activity_score", 0.0), reverse=True)
    selected = ranked[: max(1, target_clips)]
    moments: List[HighlightMoment] = []
    for idx, win in enumerate(selected, start=1):
        st = max(0.0, float(win["start_time"]))
        en = min(video_duration, st + 40.0, max(st + 3.0, float(win["end_time"])))
        if video_duration >= 20.0 and (en - st) < 15.0:
            en = min(video_duration, st + 15.0)
        moments.append(
            HighlightMoment(
                start_time=round(st, 2),
                end_time=round(en, 2),
                viral_score=max(76, 94 - idx * 2),
                reason_tags=["High Motion", "Visual Highlight"],
                hook_summary=f"Peak visual action segment #{idx} from {clean_title}.",
                title=f"{clean_title[:58]} — Part {idx}" if len(selected) > 1 else clean_title[:70],
                description=f"High-action moment #{idx} extracted from {clean_title}.",
                hashtags=["#Shorts", "#Highlights", "#ViralCutAI"],
                keywords=base_words,
            )
        )
    return moments


def _build_proofread_prompt(segments: List[TranscriptSegment], context_title: str, language: str) -> str:
    numbered = "\n".join(f"{i + 1}. {s.text.strip()}" for i, s in enumerate(segments))
    return f"""Fix Whisper speech-to-text spelling mistakes, misheard proper nouns (character names, movie/game titles, creator names), and punctuation for YouTube Shorts captions.
Video context: {context_title}
Language: {language}

RULES:
- Return the EXACT same number of lines ({len(segments)}) in the exact same order.
- Only fix clear transcription errors, capitalization, hyphenation, and missing punctuation — do NOT rewrite, summarize, or drop spoken words.
- Keep each line concise and natural for on-screen Shorts captions.

INPUT LINES:
{numbered}

Return ONLY valid JSON: {{"lines": ["...", ...]}}
"""


def _apply_proofread_lines(
    segments: List[TranscriptSegment],
    corrected_lines: List[str],
    keywords: Optional[List[str]] = None,
) -> List[TranscriptSegment]:
    if not segments or len(corrected_lines) != len(segments):
        return segments

    kw_set = {k.strip().lower() for k in (keywords or []) if k.strip()}
    updated: List[TranscriptSegment] = []
    for seg, raw_line in zip(segments, corrected_lines):
        clean_line = " ".join((raw_line or "").split()).strip()
        if not clean_line:
            updated.append(seg)
            continue

        new_tokens = clean_line.split()
        old_words = seg.words
        if old_words and len(new_tokens) == len(old_words):
            new_words = [
                WordTimestamp(
                    word=tok,
                    start=ow.start,
                    end=ow.end,
                    is_keyword=ow.is_keyword or (re.sub(r"[^\w\u0900-\u097F]", "", tok.lower()) in kw_set),
                )
                for tok, ow in zip(new_tokens, old_words)
            ]
        elif old_words:
            t0, t1 = old_words[0].start, old_words[-1].end
            span = max(0.2, t1 - t0)
            step = span / max(1, len(new_tokens))
            new_words = [
                WordTimestamp(
                    word=tok,
                    start=round(t0 + idx * step, 3),
                    end=round(min(t1, t0 + (idx + 1) * step), 3),
                    is_keyword=(re.sub(r"[^\w\u0900-\u097F]", "", tok.lower()) in kw_set),
                )
                for idx, tok in enumerate(new_tokens)
            ]
        else:
            new_words = []

        updated.append(
            TranscriptSegment(
                id=seg.id,
                start=seg.start,
                end=seg.end,
                text=clean_line,
                words=new_words,
            )
        )
    return updated


class BaseAIProvider(ABC):
    """Modular AI provider interface so Gemini, OpenAI, Claude, or local LLMs can be swapped easily."""

    provider_name: str = "base"

    @abstractmethod
    def detect_highlights(
        self,
        segments: List[TranscriptSegment],
        video_duration: float,
        target_clips: int,
        language: str,
    ) -> List[HighlightMoment]:
        """Analyze transcript and return engaging clip moments."""

    @abstractmethod
    def generate_summary_plan(
        self,
        segments: List[TranscriptSegment],
        video_duration: float,
        language: str,
    ) -> SummaryPlan:
        """Create a narrated short summary plan paired with visual timestamps."""

    @abstractmethod
    def plan_story_scenes(
        self,
        story_prompt: str,
        scene_count: int,
        language: str,
        character_name: str,
        character_style: str,
    ) -> StoryPlan:
        """Convert user story or scene outline into structured multi-scene storyboard."""

    @abstractmethod
    def generate_clip_commentary(
        self,
        clip_title: str,
        clip_transcript: str,
        language: str,
    ) -> ClipCommentaryPlan:
        """Generate transformative intro hook banner and spoken commentary script for a clip."""

    def detect_visual_highlights(
        self,
        video_title: str,
        video_duration: float,
        candidate_windows: List[dict],
        target_clips: int,
        language: str,
    ) -> List[HighlightMoment]:
        """Generate engaging clip metadata for silent/no-audio videos from visual motion windows."""
        return _fallback_visual_highlights(video_title, video_duration, candidate_windows, target_clips)

    def proofread_segments(
        self,
        segments: List[TranscriptSegment],
        context_title: str,
        language: str,
        keywords: Optional[List[str]] = None,
    ) -> List[TranscriptSegment]:
        """Clean Whisper spelling/proper-noun errors while keeping timestamps aligned."""
        return segments

    @abstractmethod
    def health_check(self) -> str:
        """Verify API key & connectivity."""


class GeminiAIProvider(BaseAIProvider):
    """Google Gemini API provider using the official google-genai SDK."""

    provider_name = "gemini"
    _FALLBACK_MODELS = (
        "gemini-3.6-flash",
        "gemini-3.5-flash",
        "gemini-3.1-flash-lite",
        "gemini-3.8-flash",
        "gemini-3.7-flash",
    )

    def __init__(self, api_key: str, model: str = "gemini-3.6-flash") -> None:
        if not api_key or api_key == "your_gemini_api_key_here":
            raise MissingAPIKeyError(
                "GEMINI_API_KEY is missing. Please add your free Gemini API key to backend/.env "
                "(get one at https://aistudio.google.com/apikey)."
            )
        self.api_key = api_key
        self.model = model

    def _client(self):
        from google import genai
        from google.genai import types

        return genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(
                timeout=90_000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )

    def _json_config(self, schema, temperature: float):
        from google.genai import types

        return types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=schema,
            temperature=temperature,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        )

    def _candidate_models(self) -> List[str]:
        seen: set[str] = set()
        ordered: List[str] = []
        for m in (self.model, *self._FALLBACK_MODELS):
            if m and m not in seen:
                seen.add(m)
                ordered.append(m)
        return ordered

    def _generate_with_fallback(self, contents: str, config):
        from google.genai import types

        client = self._client()
        last_exc: Optional[Exception] = None
        for model_name in self._candidate_models():
            try:
                resp = client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
                return resp, model_name
            except Exception as exc:
                err_str = str(exc)
                # If a model rejects thinking_budget=0, retry once on same model without thinking_config
                if "thinking" in err_str.lower() and getattr(config, "thinking_config", None) is not None:
                    try:
                        plain_cfg = types.GenerateContentConfig(
                            response_mime_type=config.response_mime_type,
                            response_schema=config.response_schema,
                            temperature=config.temperature,
                            max_output_tokens=config.max_output_tokens,
                        )
                        resp = client.models.generate_content(
                            model=model_name,
                            contents=contents,
                            config=plain_cfg,
                        )
                        return resp, model_name
                    except Exception as inner_exc:
                        exc = inner_exc
                        err_str = str(inner_exc)

                # Retry next candidate on transient 503/504/429 overload, timeout, or 404 deprecated model
                if any(
                    code in err_str
                    for code in (
                        "503",
                        "504",
                        "500",
                        "UNAVAILABLE",
                        "DEADLINE_EXCEEDED",
                        "INTERNAL",
                        "404",
                        "NOT_FOUND",
                        "429",
                        "RESOURCE_EXHAUSTED",
                        "timeout",
                        "Timeout",
                    )
                ):
                    logger.warning("Gemini model '%s' unavailable (%s); trying fallback", model_name, err_str[:120])
                    last_exc = exc
                    continue
                raise
        raise last_exc or AIAnalysisError("No available Gemini models responded.")

    def health_check(self) -> str:
        try:
            from google.genai import types

            resp, used_model = self._generate_with_fallback(
                contents="Reply with OK",
                config=types.GenerateContentConfig(max_output_tokens=10),
            )
            return f"Gemini connected ({used_model}): {(resp.text or 'OK').strip()}"
        except Exception as exc:
            raise AIAnalysisError(f"Gemini API check failed: {exc}") from exc

    def detect_highlights(
        self,
        segments: List[TranscriptSegment],
        video_duration: float,
        target_clips: int,
        language: str,
    ) -> List[HighlightMoment]:
        from google.genai import types

        transcript_text = _format_transcript_for_llm(segments)
        prompt = _build_analysis_prompt(transcript_text, video_duration, target_clips, language)

        try:
            response, used_model = self._generate_with_fallback(
                contents=prompt,
                config=self._json_config(_AIHighlightEnvelope, 0.35),
            )
            logger.info("Gemini highlight analysis completed with model=%s", used_model)
            raw = response.text or ""
            if not raw:
                raise AIAnalysisError("Gemini returned an empty response during highlight analysis.")
            parsed = _AIHighlightEnvelope.model_validate(_extract_json_block(raw))
            if not parsed.highlights:
                raise AIAnalysisError("Gemini did not identify any highlight clips in the transcript.")
            return _snap_to_sentence_boundaries(parsed.highlights, segments, video_duration)
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            logger.exception("Gemini highlight analysis failed")
            raise AIAnalysisError(f"Gemini AI analysis failed: {exc}") from exc

    def detect_visual_highlights(
        self,
        video_title: str,
        video_duration: float,
        candidate_windows: List[dict],
        target_clips: int,
        language: str,
    ) -> List[HighlightMoment]:
        prompt = _build_visual_highlights_prompt(
            video_title, video_duration, candidate_windows, target_clips, language
        )
        try:
            response, _ = self._generate_with_fallback(
                contents=prompt,
                config=self._json_config(_AIHighlightEnvelope, 0.4),
            )
            parsed = _AIHighlightEnvelope.model_validate(_extract_json_block(response.text or ""))
            valid: List[HighlightMoment] = []
            for m in parsed.highlights:
                m.start_time = round(max(0.0, min(m.start_time, max(0.0, video_duration - 3.0))), 2)
                m.end_time = round(min(video_duration, m.start_time + 40.0, max(m.start_time + 3.0, m.end_time)), 2)
                if m.end_time - m.start_time >= 3.0:
                    valid.append(m)
            if valid:
                valid.sort(key=lambda x: x.viral_score, reverse=True)
                return valid[:target_clips]
        except Exception as exc:
            logger.warning("Gemini visual highlight generation fallback triggered: %s", exc)
        return _fallback_visual_highlights(video_title, video_duration, candidate_windows, target_clips)

    def proofread_segments(
        self,
        segments: List[TranscriptSegment],
        context_title: str,
        language: str,
        keywords: Optional[List[str]] = None,
    ) -> List[TranscriptSegment]:
        if not segments or len(segments) > 35:
            return segments
        prompt = _build_proofread_prompt(segments, context_title, language)
        try:
            response, _ = self._generate_with_fallback(
                contents=prompt,
                config=self._json_config(_ProofreadLinesEnvelope, 0.1),
            )
            parsed = _ProofreadLinesEnvelope.model_validate(_extract_json_block(response.text or ""))
            return _apply_proofread_lines(segments, parsed.lines, keywords=keywords)
        except Exception as exc:
            logger.debug("Caption proofread skipped cleanly: %s", exc)
            return segments

    def generate_summary_plan(
        self,
        segments: List[TranscriptSegment],
        video_duration: float,
        language: str,
    ) -> SummaryPlan:
        from google.genai import types

        transcript_text = _format_transcript_for_llm(segments)
        prompt = _build_summary_prompt(transcript_text, video_duration, language)
        try:
            response, _ = self._generate_with_fallback(
                contents=prompt,
                config=self._json_config(SummaryPlan, 0.4),
            )
            plan = SummaryPlan.model_validate(_extract_json_block(response.text or ""))
            if not plan.beats:
                raise AIAnalysisError("Gemini did not return summary beats.")
            for b in plan.beats:
                b.visual_start_time = round(max(0.0, min(b.visual_start_time, max(0.0, video_duration - 3.0))), 2)
                b.visual_end_time = round(min(video_duration, max(b.visual_start_time + 3.0, b.visual_end_time)), 2)
            return plan
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"Gemini summary generation failed: {exc}") from exc

    def plan_story_scenes(
        self,
        story_prompt: str,
        scene_count: int,
        language: str,
        character_name: str,
        character_style: str,
    ) -> StoryPlan:
        from google.genai import types

        prompt = _build_story_prompt(story_prompt, scene_count, language, character_name, character_style)
        try:
            response, _ = self._generate_with_fallback(
                contents=prompt,
                config=self._json_config(_StoryPlanDraft, 0.55),
            )
            draft = _StoryPlanDraft.model_validate(_extract_json_block(response.text or ""))
            if not draft.scenes:
                raise AIAnalysisError("Gemini did not return any story scenes.")
            return _draft_to_story_plan(draft)
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"Gemini story planning failed: {exc}") from exc

    def generate_clip_commentary(
        self,
        clip_title: str,
        clip_transcript: str,
        language: str,
    ) -> ClipCommentaryPlan:
        from google.genai import types

        prompt = _build_commentary_prompt(clip_title, clip_transcript, language)
        try:
            response, _ = self._generate_with_fallback(
                contents=prompt,
                config=self._json_config(ClipCommentaryPlan, 0.45),
            )
            plan = ClipCommentaryPlan.model_validate(_extract_json_block(response.text or ""))
            if not plan.commentary_script.strip():
                raise AIAnalysisError("Gemini returned an empty commentary script.")
            return plan
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"Gemini commentary generation failed: {exc}") from exc


def _draft_to_story_plan(draft: _StoryPlanDraft) -> StoryPlan:
    import uuid

    scenes: List[StoryScene] = []
    for i, item in enumerate(draft.scenes, start=1):
        scenes.append(
            StoryScene(
                id=f"scene_{i}_{uuid.uuid4().hex[:5]}",
                index=i,
                scene_title=item.scene_title,
                narration=item.narration,
                visual_description=item.visual_description,
                character_name=item.character_name or "Aarav",
                character_emotion=item.character_emotion or "focused",
                camera_motion=item.camera_motion or "zoom_in",
                mood=item.mood or "cyber_purple",
                environment=item.environment or "auto",
                pose=item.pose or "talking_gesture",
            )
        )
    return StoryPlan(
        title=draft.title,
        description=draft.description,
        hashtags=draft.hashtags,
        keywords=draft.keywords,
        scenes=scenes,
    )


class OpenAIProvider(BaseAIProvider):
    """Optional OpenAI Chat Completions provider demonstrating multi-provider modularity."""

    provider_name = "openai"

    def __init__(self, api_key: str, model: str = "gpt-4o-mini") -> None:
        if not api_key:
            raise MissingAPIKeyError(
                "OPENAI_API_KEY is missing. Set GEMINI_API_KEY and AI_PROVIDER=gemini for free-tier usage, "
                "or provide OPENAI_API_KEY in backend/.env."
            )
        self.api_key = api_key
        self.model = model

    def health_check(self) -> str:
        try:
            resp = httpx.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=15.0,
            )
            if resp.status_code >= 400:
                raise AIAnalysisError(f"OpenAI returned HTTP {resp.status_code}")
            return f"OpenAI connected ({self.model})"
        except AIAnalysisError:
            raise
        except Exception as exc:
            raise AIAnalysisError(f"OpenAI connection check failed: {exc}") from exc

    def _chat_json(self, prompt: str) -> dict:
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": self.model,
                "response_format": {"type": "json_object"},
                "temperature": 0.4,
                "messages": [
                    {"role": "system", "content": "You output strict JSON only."},
                    {"role": "user", "content": prompt},
                ],
            },
            timeout=120.0,
        )
        if resp.status_code >= 400:
            raise AIAnalysisError(f"OpenAI API error HTTP {resp.status_code}: {resp.text[:300]}")
        content = resp.json()["choices"][0]["message"]["content"]
        return _extract_json_block(content)

    def detect_highlights(
        self,
        segments: List[TranscriptSegment],
        video_duration: float,
        target_clips: int,
        language: str,
    ) -> List[HighlightMoment]:
        transcript_text = _format_transcript_for_llm(segments)
        prompt = _build_analysis_prompt(transcript_text, video_duration, target_clips, language)
        try:
            parsed = _AIHighlightEnvelope.model_validate(self._chat_json(prompt))
            if not parsed.highlights:
                raise AIAnalysisError("OpenAI did not return any highlight segments.")
            return _snap_to_sentence_boundaries(parsed.highlights, segments, video_duration)
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"OpenAI highlight analysis failed: {exc}") from exc

    def detect_visual_highlights(
        self,
        video_title: str,
        video_duration: float,
        candidate_windows: List[dict],
        target_clips: int,
        language: str,
    ) -> List[HighlightMoment]:
        prompt = _build_visual_highlights_prompt(
            video_title, video_duration, candidate_windows, target_clips, language
        )
        try:
            parsed = _AIHighlightEnvelope.model_validate(self._chat_json(prompt))
            if parsed.highlights:
                for m in parsed.highlights:
                    m.start_time = round(max(0.0, min(m.start_time, max(0.0, video_duration - 3.0))), 2)
                    m.end_time = round(min(video_duration, m.start_time + 40.0, max(m.start_time + 3.0, m.end_time)), 2)
                return parsed.highlights[:target_clips]
        except Exception as exc:
            logger.warning("OpenAI visual highlight generation fallback triggered: %s", exc)
        return _fallback_visual_highlights(video_title, video_duration, candidate_windows, target_clips)

    def proofread_segments(
        self,
        segments: List[TranscriptSegment],
        context_title: str,
        language: str,
        keywords: Optional[List[str]] = None,
    ) -> List[TranscriptSegment]:
        if not segments or len(segments) > 35:
            return segments
        prompt = _build_proofread_prompt(segments, context_title, language)
        try:
            parsed = _ProofreadLinesEnvelope.model_validate(self._chat_json(prompt))
            return _apply_proofread_lines(segments, parsed.lines, keywords=keywords)
        except Exception as exc:
            logger.debug("OpenAI caption proofread skipped cleanly: %s", exc)
            return segments

    def generate_summary_plan(
        self,
        segments: List[TranscriptSegment],
        video_duration: float,
        language: str,
    ) -> SummaryPlan:
        transcript_text = _format_transcript_for_llm(segments)
        prompt = _build_summary_prompt(transcript_text, video_duration, language)
        try:
            plan = SummaryPlan.model_validate(self._chat_json(prompt))
            if not plan.beats:
                raise AIAnalysisError("OpenAI did not return summary beats.")
            return plan
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"OpenAI summary generation failed: {exc}") from exc

    def plan_story_scenes(
        self,
        story_prompt: str,
        scene_count: int,
        language: str,
        character_name: str,
        character_style: str,
    ) -> StoryPlan:
        prompt = _build_story_prompt(story_prompt, scene_count, language, character_name, character_style)
        try:
            draft = _StoryPlanDraft.model_validate(self._chat_json(prompt))
            if not draft.scenes:
                raise AIAnalysisError("OpenAI did not return any story scenes.")
            return _draft_to_story_plan(draft)
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"OpenAI story planning failed: {exc}") from exc

    def generate_clip_commentary(
        self,
        clip_title: str,
        clip_transcript: str,
        language: str,
    ) -> ClipCommentaryPlan:
        prompt = _build_commentary_prompt(clip_title, clip_transcript, language)
        try:
            plan = ClipCommentaryPlan.model_validate(self._chat_json(prompt))
            if not plan.commentary_script.strip():
                raise AIAnalysisError("OpenAI returned an empty commentary script.")
            return plan
        except (MissingAPIKeyError, AIAnalysisError):
            raise
        except Exception as exc:
            raise AIAnalysisError(f"OpenAI commentary generation failed: {exc}") from exc


def get_ai_provider(settings: Optional[Settings] = None) -> BaseAIProvider:
    cfg = settings or get_settings()
    provider = cfg.ai_provider.strip().lower()
    if provider == "openai":
        return OpenAIProvider(api_key=cfg.openai_api_key, model=cfg.openai_model)
    if provider == "gemini":
        return GeminiAIProvider(api_key=cfg.gemini_api_key, model=cfg.gemini_model)
    raise AIAnalysisError(f"Unsupported AI_PROVIDER '{cfg.ai_provider}'. Supported: gemini, openai.")
