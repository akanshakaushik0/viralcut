from __future__ import annotations

import logging
import threading
import uuid
from pathlib import Path
from typing import Optional

from app.core.config import Settings, get_settings
from app.core.exceptions import (
    FFmpegProcessingError,
    TranscriptionError,
    VideoExportError,
    ViralCutError,
)
from app.models.schemas import (
    CaptionStyle,
    ClipMetadata,
    EditClipRequest,
    FramingMode,
    ProcessingStage,
    ProjectRecord,
    utc_now_iso,
)
from app.services.ai_analyzer import get_ai_provider
from app.services.face_tracking_service import FaceTrackingService
from app.services.ffmpeg_service import FFmpegService
from app.services.storage_service import StorageService, cleanup_retired_file
from app.services.subtitle_service import SubtitleService
from app.services.transcription_service import get_transcription_provider

logger = logging.getLogger(__name__)


class PipelineService:
    """Orchestrates end-to-end video -> Shorts generation and clip re-rendering."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.storage = StorageService(self.settings)
        self.ffmpeg = FFmpegService()
        self.face_tracker = FaceTrackingService()
        self.subtitles = SubtitleService()

    def _update_stage(
        self,
        project: ProjectRecord,
        stage: ProcessingStage,
        progress: int,
        message: str,
        error: Optional[str] = None,
    ) -> ProjectRecord:
        project.stage = stage
        project.progress = progress
        project.status_message = message
        project.error_message = error
        return self.storage.save_project(project)

    def start_background_processing(self, project_id: str) -> None:
        thread = threading.Thread(
            target=self.run_pipeline,
            args=(project_id,),
            daemon=True,
            name=f"pipeline-{project_id[:8]}",
        )
        thread.start()

    def run_pipeline(self, project_id: str) -> ProjectRecord:
        project = self.storage.get_project(project_id)
        if not project.video_info:
            return self._update_stage(
                project,
                ProcessingStage.FAILED,
                0,
                "Missing video metadata",
                error="No source video found on this project.",
            )

        video_path = self.settings.uploads_dir / project.video_info.filename
        audio_path = self.settings.audio_dir / f"{project.id}.wav"

        try:
            self.storage.ensure_sufficient_storage()

            # Validate AI key BEFORE expensive transcription so user gets immediate actionable feedback
            ai_provider = get_ai_provider(self.settings)

            highlights = None
            if project.transcript:
                segments = project.transcript
                detected_lang = project.detected_language or (
                    "en" if project.language == "auto" else project.language
                )
                logger.info(
                    "Reusing saved transcript (%d segments) for project %s",
                    len(segments),
                    project_id,
                )
                self._update_stage(
                    project,
                    ProcessingStage.ANALYZING_HIGHLIGHTS,
                    55,
                    f"Analyzing transcript with {ai_provider.provider_name.title()} AI to find {project.target_clips} viral moments...",
                )
                highlights = ai_provider.detect_highlights(
                    segments=segments,
                    video_duration=project.video_info.duration,
                    target_clips=project.target_clips,
                    language=detected_lang,
                )
            elif project.video_info.has_audio:
                try:
                    # Step 1: Extract audio
                    self._update_stage(
                        project,
                        ProcessingStage.EXTRACTING_AUDIO,
                        15,
                        "Extracting 16kHz audio track with FFmpeg...",
                    )
                    self.ffmpeg.extract_audio(video_path, audio_path)

                    # Step 2: Transcribe with Whisper
                    self._update_stage(
                        project,
                        ProcessingStage.TRANSCRIBING,
                        35,
                        f"Transcribing speech ({project.language}) using Whisper ({self.settings.whisper_model})...",
                    )
                    transcriber = get_transcription_provider(self.settings)
                    segments, detected_lang, full_text = transcriber.transcribe(audio_path, language=project.language)
                    project.transcript = segments
                    project.detected_language = detected_lang
                    project.full_transcript_text = full_text
                    self.storage.save_project(project)

                    # Step 3: Analyze transcript with Gemini AI
                    self._update_stage(
                        project,
                        ProcessingStage.ANALYZING_HIGHLIGHTS,
                        55,
                        f"Analyzing transcript with {ai_provider.provider_name.title()} AI to find {project.target_clips} viral moments...",
                    )
                    highlights = ai_provider.detect_highlights(
                        segments=segments,
                        video_duration=project.video_info.duration,
                        target_clips=project.target_clips,
                        language=detected_lang,
                    )
                except (FFmpegProcessingError, TranscriptionError) as speech_exc:
                    logger.warning(
                        "Audio/speech unavailable for %s (%s); falling back to visual AI analysis.",
                        project_id,
                        speech_exc.message,
                    )
                    highlights = None

            if highlights is None:
                # Video-only / non-speech audio fallback: visual motion analysis + AI highlights
                segments = []
                detected_lang = "en" if project.language == "auto" else project.language
                project.transcript = []
                project.detected_language = detected_lang
                project.full_transcript_text = ""
                self.storage.save_project(project)

                self._update_stage(
                    project,
                    ProcessingStage.ANALYZING_HIGHLIGHTS,
                    55,
                    f"No spoken transcript — scanning visual action scenes with {ai_provider.provider_name.title()} AI...",
                )
                candidate_windows = self.ffmpeg.detect_visual_activity_windows(
                    video_path=video_path,
                    video_duration=project.video_info.duration,
                    target_clips=project.target_clips,
                )
                highlights = ai_provider.detect_visual_highlights(
                    video_title=project.name,
                    video_duration=project.video_info.duration,
                    candidate_windows=candidate_windows,
                    target_clips=project.target_clips,
                    language=detected_lang,
                )

            # Step 4: Detect static corner watermarks once and generate 9:16 vertical clips
            from app.services.ffmpeg_service import create_hook_banner_png, detect_corner_watermarks

            if project.video_info.watermark_boxes is None:
                project.video_info.watermark_boxes = detect_corner_watermarks(video_path)

            project.clips = []
            last_clip_exc: Optional[ViralCutError] = None
            total = len(highlights)
            vid_dur = max(1.5, float(project.video_info.duration))
            for idx, moment in enumerate(highlights, start=1):
                moment.start_time = round(max(0.0, min(float(moment.start_time), max(0.0, vid_dur - 1.5))), 2)
                moment.end_time = round(min(vid_dur, max(moment.start_time + 1.2, float(moment.end_time))), 2)
                pct = 60 + int((idx - 1) / max(1, total) * 36)
                self._update_stage(
                    project,
                    ProcessingStage.GENERATING_CLIPS,
                    pct,
                    f"Rendering clip {idx}/{total}: '{moment.title}' (9:16 + animated captions)...",
                )
                clip_id = f"clip_{idx}_{uuid.uuid4().hex[:6]}"
                raw_segments = self.subtitles.slice_segments_for_clip(
                    transcript=segments,
                    clip_start=moment.start_time,
                    clip_end=moment.end_time,
                    keywords=moment.keywords,
                )
                # Rule 5: Trim >0.65s leading/trailing silence so clips hook immediately (keep >= 15s when video allows, max 40s)
                min_trim_len = 15.0 if vid_dur >= 20.0 else 6.0
                if raw_segments and raw_segments[0].start > 0.65:
                    lead_trim = round(raw_segments[0].start - 0.15, 2)
                    if moment.end_time - (moment.start_time + lead_trim) >= min_trim_len:
                        moment.start_time = round(moment.start_time + lead_trim, 2)
                if raw_segments and (moment.end_time - moment.start_time) - raw_segments[-1].end > 0.85:
                    new_end = round(moment.start_time + raw_segments[-1].end + 0.25, 2)
                    if new_end - moment.start_time >= min_trim_len:
                        moment.end_time = new_end
                if moment.end_time - moment.start_time > 40.0:
                    cap_end = round(moment.start_time + 40.0, 2)
                    if segments:
                        fit_segs = [s for s in segments if moment.start_time + min_trim_len <= s.end <= cap_end]
                        if fit_segs:
                            cap_end = round(fit_segs[-1].end + 0.15, 2)
                    moment.end_time = min(vid_dur, cap_end)

                clip_segments = self.subtitles.slice_segments_for_clip(
                    transcript=segments,
                    clip_start=moment.start_time,
                    clip_end=moment.end_time,
                    keywords=moment.keywords,
                )
                if clip_segments:
                    clip_segments = ai_provider.proofread_segments(
                        segments=clip_segments,
                        context_title=f"{project.name} | {moment.title}",
                        language=detected_lang,
                        keywords=moment.keywords,
                    )
                default_style = CaptionStyle()
                ass_filename = f"{project.id}_{clip_id}.ass"
                ass_path = self.settings.subtitles_dir / ass_filename
                srt_path = ass_path.with_suffix(".srt")
                self.subtitles.write_ass_and_srt(clip_segments, default_style, ass_path, srt_path)

                smart_mode, focus_x, left_x, right_x = self.face_tracker.detect_smart_layout(
                    video_path=video_path,
                    start_time=moment.start_time,
                    end_time=moment.end_time,
                )

                clip_filename = f"{project.id}_{clip_id}.mp4"
                clip_path = self.settings.clips_dir / clip_filename
                hook_png = create_hook_banner_png(
                    moment.title,
                    self.settings.temp_dir / f"{project.id}_{clip_id}_hook.png",
                    y_pos=125 if smart_mode == FramingMode.FIT_BLUR else 110,
                )
                hook_dur = None if smart_mode == FramingMode.FIT_BLUR else 4.5
                try:
                    self.ffmpeg.render_vertical_clip(
                        source_video=video_path,
                        output_clip=clip_path,
                        start_time=moment.start_time,
                        end_time=moment.end_time,
                        source_width=project.video_info.width,
                        source_height=project.video_info.height,
                        focus_x=focus_x,
                        ass_subtitle_path=ass_path if clip_segments else None,
                        framing_mode=smart_mode,
                        hook_banner_png=hook_png,
                        watermark_boxes=project.video_info.watermark_boxes,
                        split_left_x=left_x,
                        split_right_x=right_x,
                        micro_zoom=True,
                        include_bgm=not project.auto_copyright_safe,
                        has_audio=project.video_info.has_audio,
                        hook_duration=hook_dur,
                    )
                except ViralCutError as clip_exc:
                    last_clip_exc = clip_exc
                    logger.warning("Skipping clip %d/%d (%s): %s", idx, total, moment.title, clip_exc.detail or clip_exc.message)
                    continue
                finally:
                    if hook_png is not None:
                        hook_png.unlink(missing_ok=True)

                clip_meta = ClipMetadata(
                    id=clip_id,
                    index=len(project.clips) + 1,
                    title=moment.title,
                    description=moment.description,
                    hashtags=moment.hashtags,
                    keywords=moment.keywords,
                    viral_score=moment.viral_score,
                    reason_tags=moment.reason_tags,
                    hook_summary=moment.hook_summary,
                    start_time=moment.start_time,
                    end_time=moment.end_time,
                    duration=round(moment.end_time - moment.start_time, 2),
                    framing_mode=smart_mode,
                    custom_focus_x=focus_x,
                    split_left_x=left_x,
                    split_right_x=right_x,
                    caption_style=default_style,
                    subtitle_segments=clip_segments,
                    video_filename=clip_filename,
                    subtitle_filename=ass_filename,
                    status="ready",
                )
                if project.auto_copyright_safe:
                    try:
                        from app.services.transformative_service import TransformativeClipService

                        tf_svc = TransformativeClipService(self.settings)
                        clip_meta.transformative = tf_svc.generate_auto_plan(project, clip_meta)
                        tf_svc.render_transformative_clip(project, clip_meta)
                    except Exception as exc:
                        logger.warning("Auto copyright-safe polish skipped for clip %s: %s", clip_id, exc)
                project.clips.append(clip_meta)
                self.storage.save_project(project)

            if not project.clips:
                raise last_clip_exc or VideoExportError("FFmpeg failed while rendering all clips.")

            # Step 5: Generate Full Ready Short & AI Summary Short
            from app.services.master_shorts_service import MasterShortsService

            master_svc = MasterShortsService(self.settings)
            project.master_shorts = []

            self._update_stage(
                project,
                ProcessingStage.GENERATING_CLIPS,
                94,
                "Building Full Shorts Ready compilation...",
            )
            try:
                full_short = master_svc.build_full_ready_short(project, video_path)
                if full_short:
                    project.master_shorts.append(full_short)
                    self.storage.save_project(project)
            except Exception as exc:
                logger.warning("Full Ready Short generation skipped: %s", exc)

            self._update_stage(
                project,
                ProcessingStage.GENERATING_CLIPS,
                97,
                "Generating AI-narrated Short Summary video...",
            )
            try:
                summary_short = master_svc.build_summary_short(project, video_path, ai_provider)
                if summary_short:
                    project.master_shorts.append(summary_short)
                    self.storage.save_project(project)
            except Exception as exc:
                logger.warning("AI Summary Short generation skipped: %s", exc)

            self.storage.cleanup_temp_files(project_id=project.id)
            return self._update_stage(
                project,
                ProcessingStage.COMPLETED,
                100,
                f"Successfully generated {len(project.clips)} Shorts + {len(project.master_shorts)} Master Shorts!",
            )

        except ViralCutError as exc:
            logger.warning("Pipeline domain error for %s: %s", project_id, exc.message)
            self.storage.cleanup_temp_files(project_id=project.id)
            detail_msg = (exc.detail or "").strip()
            full_error = f"{exc.message} ({detail_msg[-260:]})" if detail_msg else exc.message
            return self._update_stage(
                project,
                ProcessingStage.FAILED,
                project.progress,
                "Processing failed",
                error=full_error,
            )
        except Exception as exc:
            logger.exception("Unexpected pipeline failure for %s", project_id)
            self.storage.cleanup_temp_files(project_id=project.id)
            return self._update_stage(
                project,
                ProcessingStage.FAILED,
                project.progress,
                "Processing failed",
                error=f"Unexpected error during video processing: {exc}",
            )

    def update_and_regenerate_clip(
        self,
        project_id: str,
        clip_id: str,
        edit: EditClipRequest,
        rerender_video: bool = True,
    ) -> ClipMetadata:
        project = self.storage.get_project(project_id)
        if not project.video_info:
            raise ViralCutError("Original source video is missing for this project.")

        target_clip: Optional[ClipMetadata] = next(
            (c for c in project.clips if c.id == clip_id), None
        )
        if not target_clip:
            raise ViralCutError(f"Clip '{clip_id}' not found.")

        trim_changed = False
        if edit.title is not None:
            target_clip.title = edit.title.strip() or target_clip.title
        if edit.description is not None:
            target_clip.description = edit.description.strip()
        if edit.hashtags is not None:
            target_clip.hashtags = edit.hashtags
        if edit.keywords is not None:
            target_clip.keywords = edit.keywords

        if edit.start_time is not None and abs(edit.start_time - target_clip.start_time) > 0.01:
            target_clip.start_time = round(max(0.0, edit.start_time), 2)
            trim_changed = True
        if edit.end_time is not None and abs(edit.end_time - target_clip.end_time) > 0.01:
            target_clip.end_time = round(min(project.video_info.duration, edit.end_time), 2)
            trim_changed = True

        if target_clip.end_time <= target_clip.start_time + 1.0:
            raise ViralCutError("Clip end time must be at least 1 second after start time.")
        target_clip.duration = round(target_clip.end_time - target_clip.start_time, 2)

        if edit.framing_mode is not None:
            target_clip.framing_mode = edit.framing_mode
        if edit.custom_focus_x is not None:
            target_clip.custom_focus_x = edit.custom_focus_x
        if edit.transition_style is not None:
            target_clip.transition_style = edit.transition_style
        if edit.music_preset is not None:
            target_clip.music_preset = edit.music_preset
        if edit.music_volume is not None:
            target_clip.music_volume = edit.music_volume
        if edit.caption_style is not None:
            target_clip.caption_style = edit.caption_style
        if edit.transformative is not None:
            target_clip.transformative = edit.transformative

        if edit.subtitle_segments is not None:
            target_clip.subtitle_segments = edit.subtitle_segments
        elif trim_changed and project.transcript:
            target_clip.subtitle_segments = self.subtitles.slice_segments_for_clip(
                transcript=project.transcript,
                clip_start=target_clip.start_time,
                clip_end=target_clip.end_time,
                keywords=target_clip.keywords,
            )

        if rerender_video:
            self.storage.ensure_sufficient_storage()
            if target_clip.transformative.enabled:
                from app.services.transformative_service import TransformativeClipService

                TransformativeClipService(self.settings).render_transformative_clip(
                    project, target_clip
                )
            else:
                self._render_standalone_clip(project, target_clip)

        target_clip.updated_at = utc_now_iso()
        target_clip.status = "ready"
        target_clip.error_message = None
        self.storage.save_project(project)
        return target_clip

    def _resolve_custom_music_path(self, clip: ClipMetadata) -> Optional[Path]:
        if clip.music_preset == "custom" and clip.custom_music_filename:
            candidate = self.settings.audio_dir / clip.custom_music_filename
            if candidate.exists():
                return candidate
        return None

    def _render_standalone_clip(self, project: ProjectRecord, clip: ClipMetadata) -> None:
        """Render a single non-transformative clip into a fresh versioned MP4 and retire the old file."""
        if not project.video_info:
            raise ViralCutError("Project video information is missing.")
        video_path = self.settings.uploads_dir / project.video_info.filename
        ass_path = self.settings.subtitles_dir / clip.subtitle_filename
        srt_path = ass_path.with_suffix(".srt")
        self.subtitles.write_ass_and_srt(
            clip.subtitle_segments,
            clip.caption_style,
            ass_path,
            srt_path,
        )

        focus_x = self.face_tracker.compute_focus_x(
            video_path=video_path,
            start_time=clip.start_time,
            end_time=clip.end_time,
            framing_mode=clip.framing_mode,
            custom_focus_x=clip.custom_focus_x,
        )
        clip.custom_focus_x = focus_x

        from app.services.ffmpeg_service import create_hook_banner_png, detect_corner_watermarks

        if project.video_info.watermark_boxes is None:
            project.video_info.watermark_boxes = detect_corner_watermarks(video_path)

        old_filename = clip.video_filename
        new_filename = f"{project.id}_{clip.id}_{uuid.uuid4().hex[:5]}.mp4"
        new_path = self.settings.clips_dir / new_filename

        hook_png = create_hook_banner_png(
            clip.title,
            self.settings.temp_dir / f"{project.id}_{clip.id}_hook.png",
            y_pos=125 if clip.framing_mode == FramingMode.FIT_BLUR else 110,
        )
        hook_dur = None if clip.framing_mode == FramingMode.FIT_BLUR else 4.5
        try:
            self.ffmpeg.render_vertical_clip(
                source_video=video_path,
                output_clip=new_path,
                start_time=clip.start_time,
                end_time=clip.end_time,
                source_width=project.video_info.width,
                source_height=project.video_info.height,
                focus_x=focus_x,
                ass_subtitle_path=ass_path if clip.subtitle_segments else None,
                framing_mode=clip.framing_mode,
                hook_banner_png=hook_png,
                watermark_boxes=project.video_info.watermark_boxes,
                split_left_x=clip.split_left_x,
                split_right_x=clip.split_right_x,
                micro_zoom=True,
                include_bgm=clip.music_preset != "none",
                transition_style=clip.transition_style,
                music_preset=clip.music_preset,
                music_volume=clip.music_volume,
                custom_music_path=self._resolve_custom_music_path(clip),
                has_audio=project.video_info.has_audio,
                hook_duration=hook_dur,
            )
            clip.video_filename = new_filename
            if old_filename and old_filename != new_filename:
                cleanup_retired_file(self.settings.clips_dir / old_filename)
        finally:
            if hook_png is not None:
                hook_png.unlink(missing_ok=True)

    def make_project_full_screen(self, project_id: str) -> ProjectRecord:
        """Convert all clips and full compilation master short in a project to FIT_BLUR (uncropped full screen)."""
        project = self.storage.get_project(project_id)
        if not project.video_info:
            raise ViralCutError("Project video information is missing.")
        video_path = self.settings.uploads_dir / project.video_info.filename
        if not video_path.exists():
            raise ViralCutError("Original uploaded source video no longer exists on disk.")

        self.storage.ensure_sufficient_storage()
        from app.services.ffmpeg_service import detect_corner_watermarks

        if project.video_info.watermark_boxes is None:
            project.video_info.watermark_boxes = detect_corner_watermarks(video_path)

        for clip in project.clips:
            clip.framing_mode = FramingMode.FIT_BLUR
            clip.custom_focus_x = 0.5
            if clip.transformative.enabled:
                from app.services.transformative_service import TransformativeClipService

                TransformativeClipService(self.settings).render_transformative_clip(project, clip)
            else:
                self._render_standalone_clip(project, clip)
            clip.updated_at = utc_now_iso()
            clip.status = "ready"

        # Upgrade Full Ready Short master if present
        if project.master_shorts:
            from app.services.master_shorts_service import MasterShortsService

            master_svc = MasterShortsService(self.settings)
            new_masters = []
            for m in project.master_shorts:
                if m.kind == "full_ready_short":
                    rebuilt = master_svc.build_full_ready_short(project, video_path)
                    if rebuilt:
                        if m.transformative.enabled:
                            rebuilt.transformative = m.transformative
                            from app.services.transformative_service import TransformativeClipService

                            TransformativeClipService(self.settings).render_transformative_master_short(
                                project, rebuilt
                            )
                        rebuilt.updated_at = utc_now_iso()
                        new_masters.append(rebuilt)
                    else:
                        new_masters.append(m)
                else:
                    new_masters.append(m)
            project.master_shorts = new_masters

        self.storage.save_project(project)
        return project

    def optimize_project_viral_rules(self, project_id: str) -> ProjectRecord:
        """Apply all 5 viral editing rules across every clip in an existing project."""
        project = self.storage.get_project(project_id)
        if not project.video_info:
            raise ViralCutError("Project video information is missing.")
        video_path = self.settings.uploads_dir / project.video_info.filename
        if not video_path.exists():
            raise ViralCutError("Original uploaded source video no longer exists on disk.")

        self.storage.ensure_sufficient_storage()
        from app.services.ffmpeg_service import detect_corner_watermarks

        if project.video_info.watermark_boxes is None:
            project.video_info.watermark_boxes = detect_corner_watermarks(video_path)

        for clip in project.clips:
            smart_mode, focus_x, left_x, right_x = self.face_tracker.detect_smart_layout(
                video_path=video_path,
                start_time=clip.start_time,
                end_time=clip.end_time,
                custom_focus_x=clip.custom_focus_x,
            )
            clip.framing_mode = smart_mode
            clip.custom_focus_x = focus_x
            clip.split_left_x = left_x
            clip.split_right_x = right_x
            clip.caption_style.words_per_line = 3
            clip.caption_style.font_size = max(66, clip.caption_style.font_size)

            if clip.transformative.enabled:
                from app.services.transformative_service import TransformativeClipService

                words = clip.transformative.commentary_text.strip().split()
                if len(words) > 10:
                    clip.transformative.commentary_text = " ".join(words[:10])
                TransformativeClipService(self.settings).render_transformative_clip(project, clip)
            else:
                self._render_standalone_clip(project, clip)
            clip.updated_at = utc_now_iso()
            clip.status = "ready"

        self.storage.save_project(project)
        return project
