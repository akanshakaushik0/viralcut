from __future__ import annotations

import logging
import subprocess
import uuid
from pathlib import Path
from typing import List, Optional

from app.core.config import Settings, get_settings
from app.core.exceptions import VideoExportError
from app.models.schemas import (
    CaptionStyle,
    FramingMode,
    MasterShort,
    ProjectRecord,
    TranscriptSegment,
    TransformativeSettings,
    WordTimestamp,
)
from app.services.ai_analyzer import BaseAIProvider
from app.services.face_tracking_service import FaceTrackingService
from app.services.ffmpeg_service import FFmpegService
from app.services.music_service import synthesize_transition_sfx, synthesize_trending_bgm
from app.services.subtitle_service import SubtitleService
from app.services.tts_service import TTSService

logger = logging.getLogger(__name__)


class MasterShortsService:
    """
    Generates two featured master Shorts alongside individual clips:
    1. Full Ready Short: Cohesive compilation of the top engaging moments across the video.
    2. Short Summary Video: AI-narrated 40-55s summary synced with matching visual scenes.
    """

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.ffmpeg = FFmpegService()
        self.face_tracker = FaceTrackingService()
        self.subtitles = SubtitleService()
        self.tts = TTSService()

    def _concat_mp4_segments(
        self,
        segment_paths: List[Path],
        output_mp4: Path,
        segment_durations: Optional[List[float]] = None,
        crossfade_sec: float = 0.35,
        add_transition_sfx: bool = False,
    ) -> Path:
        if len(segment_paths) == 1:
            output_mp4.parent.mkdir(parents=True, exist_ok=True)
            output_mp4.write_bytes(segment_paths[0].read_bytes())
            return output_mp4

        # Use smooth FFmpeg xfade + acrossfade transitions + optional whoosh SFX when segment durations are known
        if (
            segment_durations
            and len(segment_durations) == len(segment_paths)
            and crossfade_sec > 0.0
            and all(d >= max(1.8, crossfade_sec * 3.0) for d in segment_durations)
        ):
            inputs: List[str] = []
            for p in segment_paths:
                inputs.extend(["-i", str(p.resolve())])

            sfx_wav: Optional[Path] = None
            sfx_idx: Optional[int] = None
            if add_transition_sfx:
                try:
                    sfx_wav = self.settings.temp_dir / f"master_sfx_{uuid.uuid4().hex[:6]}.wav"
                    synthesize_transition_sfx(sfx_wav)
                    if sfx_wav.exists():
                        inputs.extend(["-i", str(sfx_wav.resolve())])
                        sfx_idx = len(segment_paths)
                except Exception:
                    sfx_wav = None
                    sfx_idx = None

            filter_parts: List[str] = []
            for idx in range(len(segment_paths)):
                filter_parts.append(
                    f"[{idx}:v]fps=30,setpts=PTS-STARTPTS,setsar=1,settb=AVTB[xv{idx}];"
                    f"[{idx}:a]asetpts=PTS-STARTPTS,aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo[xa{idx}]"
                )

            cur_v = "[xv0]"
            cur_a = "[xa0]"
            running_dur = segment_durations[0]
            cut_offsets: List[float] = []
            for idx in range(1, len(segment_paths)):
                offset = max(0.2, running_dur - crossfade_sec)
                cut_offsets.append(offset)
                nxt_v = f"[xvo{idx}]"
                nxt_a = f"[xao{idx}]"
                filter_parts.append(
                    f"{cur_v}[xv{idx}]xfade=transition=smoothleft:duration={crossfade_sec:.3f}:offset={offset:.3f}{nxt_v}"
                )
                filter_parts.append(
                    f"{cur_a}[xa{idx}]acrossfade=d={crossfade_sec:.3f}:c1=tri:c2=tri{nxt_a}"
                )
                cur_v = nxt_v
                cur_a = nxt_a
                running_dur = offset + segment_durations[idx]

            if sfx_idx is not None and cut_offsets:
                sfx_labels: List[str] = []
                if len(cut_offsets) > 1:
                    split_out = "".join(f"[sfxs{i}]" for i in range(len(cut_offsets)))
                    filter_parts.append(f"[{sfx_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit={len(cut_offsets)}{split_out}")
                else:
                    filter_parts.append(f"[{sfx_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[sfxs0]")
                for i, cut_t in enumerate(cut_offsets):
                    delay_ms = max(0, int(round(max(0.0, cut_t - 0.12) * 1000)))
                    lbl = f"[sfx{i}]"
                    filter_parts.append(f"[sfxs{i}]adelay={delay_ms}|{delay_ms},volume=0.45{lbl}")
                    sfx_labels.append(lbl)
                filter_parts.append(f"{cur_a}{''.join(sfx_labels)}amix=inputs={1 + len(sfx_labels)}:duration=first[aout_sfx]")
                cur_a = "[aout_sfx]"

            cmd = [
                self.ffmpeg.ffmpeg_exe,
                "-y",
                *inputs,
                "-filter_complex",
                ";".join(filter_parts),
                "-map",
                cur_v,
                "-map",
                cur_a,
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-profile:v",
                "high",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                str(output_mp4.resolve()),
            ]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
                if proc.returncode == 0 and output_mp4.exists() and output_mp4.stat().st_size > 5000:
                    return output_mp4
                logger.warning("Master xfade fallback to concat: %s", (proc.stderr or "")[-250:])
            finally:
                if sfx_wav is not None:
                    sfx_wav.unlink(missing_ok=True)

        list_file = self.settings.temp_dir / f"concat_{uuid.uuid4().hex[:8]}.txt"
        lines = [f"file '{p.resolve().as_posix()}'" for p in segment_paths]
        list_file.write_text("\n".join(lines), encoding="utf-8")

        try:
            cmd = [
                self.ffmpeg.ffmpeg_exe,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(list_file),
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-profile:v",
                "high",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                str(output_mp4.resolve()),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0 or not output_mp4.exists():
                raise VideoExportError(
                    "Failed to assemble master Short video.",
                    detail=(proc.stderr or "")[-600:],
                )
            return output_mp4
        finally:
            list_file.unlink(missing_ok=True)

    def _burn_subtitles_and_mix_audio(
        self,
        visual_video: Path,
        voiceover_wav: Path,
        ass_path: Path,
        output_mp4: Path,
        bgm_wav: Optional[Path] = None,
    ) -> Path:
        """Mix crisp summary voiceover with clean royalty-free ambient music (zero original speech overlap)."""
        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        cwd = str(ass_path.parent)
        inputs = [
            "-i",
            str(visual_video.resolve()),
            "-i",
            str(voiceover_wav.resolve()),
        ]
        if bgm_wav is not None and bgm_wav.exists():
            inputs.extend(["-i", str(bgm_wav.resolve())])
            filter_complex = (
                "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.80[vo];"
                "[2:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.14[bgm];"
                "[vo][bgm]amix=inputs=2:duration=first[aout]"
            )
        else:
            filter_complex = "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.0[aout]"

        cmd = [
            self.ffmpeg.ffmpeg_exe,
            "-y",
            *inputs,
            "-filter_complex",
            filter_complex,
            "-vf",
            f"ass={ass_path.name}",
            "-map",
            "0:v:0",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "21",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "48000",
            "-shortest",
            "-movflags",
            "+faststart",
            str(output_mp4.resolve()),
        ]
        proc = subprocess.run(
            cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        if proc.returncode != 0 or not output_mp4.exists():
            # Retry cleanly without ASS subtitle filter if libass is missing
            cmd_no_ass = [arg for i, arg in enumerate(cmd) if arg != "-vf" and (i == 0 or cmd[i - 1] != "-vf")]
            cmd_no_ass = [*cmd_no_ass[:-1], "-c:v", "copy", str(output_mp4.resolve())]
            proc = subprocess.run(
                cmd_no_ass, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
            )
        if proc.returncode != 0 or not output_mp4.exists():
            raise VideoExportError(
                "Failed to mix summary voiceover and burn subtitles.",
                detail=(proc.stderr or "")[-600:],
            )
        return output_mp4

    def build_full_ready_short(self, project: ProjectRecord, source_video: Path) -> Optional[MasterShort]:
        """Build a ready-to-publish <=40s cohesive 9:16 compilation Short with hook banner, BGM, and complete sentences."""
        if not project.clips or not project.video_info:
            return None

        ranked = sorted(project.clips, key=lambda c: c.viral_score, reverse=True)
        selected = ranked[:3]
        selected.sort(key=lambda c: c.start_time)

        max_total = 39.0
        per_clip_budget = max(9.0, min(14.5, max_total / max(1, len(selected))))

        temp_parts: List[Path] = []
        part_durations: List[float] = []
        combined_segments: List[TranscriptSegment] = []
        offset = 0.0
        total_dur = 0.0
        all_keywords: List[str] = []
        fade_overlap = 0.35

        from app.services.ffmpeg_service import create_hook_banner_png

        try:
            for idx, clip in enumerate(selected, start=1):
                if total_dur >= max_total - 4.0:
                    break
                remaining_budget = max_total - total_dur
                raw_target_dur = min(clip.duration, per_clip_budget, remaining_budget)
                if raw_target_dur < 3.0:
                    continue
                seg_start = clip.start_time
                max_seg_end = min(clip.end_time, seg_start + remaining_budget, project.video_info.duration)
                target_end = min(max_seg_end, seg_start + raw_target_dur)

                # Snap segment cut to a completed sentence so it never stops mid-word (e.g. "-workers")
                seg_end = round(target_end, 2)
                if project.transcript:
                    candidates = [
                        s
                        for s in project.transcript
                        if seg_start + 4.0 <= s.end <= min(max_seg_end, target_end + 1.8)
                    ]
                    if candidates:
                        punct_done = [
                            s for s in candidates if (s.text or "").strip().endswith((".", "!", "?"))
                        ]
                        chosen_seg = punct_done[-1] if punct_done else candidates[-1]
                        seg_end = round(min(max_seg_end, chosen_seg.end + 0.15), 2)

                seg_dur = round(seg_end - seg_start, 2)
                if seg_dur < 3.0:
                    continue

                part_path = self.settings.temp_dir / f"{project.id}_fullpart_{idx}.mp4"
                smart_mode, focus_x, left_x, right_x = self.face_tracker.detect_smart_layout(
                    source_video, seg_start, seg_end
                )
                hook_png = None
                hook_dur = None
                if idx == 1:
                    hook_png = create_hook_banner_png(
                        clip.title,
                        self.settings.temp_dir / f"{project.id}_full_hook.png",
                        y_pos=125 if smart_mode == FramingMode.FIT_BLUR else 110,
                    )
                    hook_dur = None if smart_mode == FramingMode.FIT_BLUR else min(4.5, seg_dur)

                try:
                    self.ffmpeg.render_vertical_clip(
                        source_video=source_video,
                        output_clip=part_path,
                        start_time=seg_start,
                        end_time=seg_end,
                        source_width=project.video_info.width,
                        source_height=project.video_info.height,
                        focus_x=focus_x,
                        ass_subtitle_path=None,
                        framing_mode=smart_mode,
                        hook_banner_png=hook_png,
                        crf=14,
                        watermark_boxes=project.video_info.watermark_boxes,
                        split_left_x=left_x,
                        split_right_x=right_x,
                        include_bgm=True,
                        music_volume=0.18,
                        has_audio=project.video_info.has_audio,
                        hook_duration=hook_dur,
                    )
                finally:
                    if hook_png is not None:
                        hook_png.unlink(missing_ok=True)

                temp_parts.append(part_path)
                part_durations.append(seg_dur)

                if clip.subtitle_segments:
                    clip_rel_end = round(seg_end - clip.start_time, 3)
                    sliced = self.subtitles.slice_segments_for_clip(
                        clip.subtitle_segments, 0.0, clip_rel_end, keywords=clip.keywords
                    )
                else:
                    sliced = self.subtitles.slice_segments_for_clip(
                        project.transcript, seg_start, seg_end, keywords=clip.keywords
                    )
                for s in sliced:
                    shifted_words = [
                        WordTimestamp(
                            word=w.word,
                            start=round(w.start + offset, 3),
                            end=round(w.end + offset, 3),
                            is_keyword=w.is_keyword,
                        )
                        for w in s.words
                    ]
                    combined_segments.append(
                        TranscriptSegment(
                            id=len(combined_segments) + 1,
                            start=round(s.start + offset, 3),
                            end=round(s.end + offset, 3),
                            text=s.text,
                            words=shifted_words,
                        )
                    )

                all_keywords.extend(clip.keywords)
                offset += max(0.5, seg_dur - fade_overlap)
                total_dur = offset

            if not temp_parts:
                return None

            raw_concat = self.settings.temp_dir / f"{project.id}_full_raw.mp4"
            self._concat_mp4_segments(
                temp_parts,
                raw_concat,
                segment_durations=part_durations,
                crossfade_sec=fade_overlap,
                add_transition_sfx=True,
            )

            master_id = f"master_full_{uuid.uuid4().hex[:6]}"
            style = CaptionStyle()
            ass_filename = f"{project.id}_{master_id}.ass"
            ass_path = self.settings.subtitles_dir / ass_filename
            self.subtitles.write_ass_and_srt(
                combined_segments, style, ass_path, ass_path.with_suffix(".srt")
            )

            final_filename = f"{project.id}_{master_id}.mp4"
            final_path = self.settings.clips_dir / final_filename

            if not combined_segments:
                import shutil

                final_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(raw_concat, final_path)
            else:
                # Burn unified animated captions onto the compiled video
                cmd = [
                    self.ffmpeg.ffmpeg_exe,
                    "-y",
                    "-i",
                    str(raw_concat.resolve()),
                    "-vf",
                    f"ass={ass_path.name}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "veryfast",
                    "-crf",
                    "20",
                    "-profile:v",
                    "high",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "copy",
                    "-movflags",
                    "+faststart",
                    str(final_path.resolve()),
                ]
                proc = subprocess.run(
                    cmd, cwd=str(ass_path.parent), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
                )
                if proc.returncode != 0 or not final_path.exists():
                    import shutil

                    logger.warning("Full Ready Short ASS burn skipped; copying clean compiled MP4.")
                    final_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(raw_concat, final_path)

            return MasterShort(
                id=master_id,
                kind="full_ready_short",
                badge="Full Shorts Ready",
                title=f"{project.name} — Best Moments Master Short",
                description="Complete ready-to-publish vertical compilation combining the highest-scoring moments from the full video.",
                hashtags=["#Shorts", "#Highlights", "#ViralCutAI"],
                keywords=list(dict.fromkeys(all_keywords))[:6],
                script_text=" ".join(s.text for s in combined_segments),
                duration=round(total_dur, 2),
                video_filename=final_filename,
                subtitle_filename=ass_filename,
                subtitle_segments=combined_segments,
                caption_style=style,
            )
        finally:
            for p in temp_parts:
                p.unlink(missing_ok=True)
            (self.settings.temp_dir / f"{project.id}_full_raw.mp4").unlink(missing_ok=True)

    def build_summary_short(
        self,
        project: ProjectRecord,
        source_video: Path,
        ai_provider: BaseAIProvider,
    ) -> Optional[MasterShort]:
        """Generate a 40-55s AI-narrated Summary Short paired with matching visual footage."""
        if not project.video_info:
            return None

        source_segments = project.transcript
        if not source_segments and project.clips:
            source_segments = [
                TranscriptSegment(
                    id=i,
                    start=c.start_time,
                    end=c.end_time,
                    text=f"{c.title}. {c.hook_summary}".strip(),
                )
                for i, c in enumerate(project.clips, start=1)
            ]
        if not source_segments:
            return None

        lang = project.detected_language or project.language or "en"
        plan = ai_provider.generate_summary_plan(
            segments=source_segments,
            video_duration=project.video_info.duration,
            language=lang,
        )

        visual_parts: List[Path] = []
        audio_parts: List[Path] = []
        summary_segments: List[TranscriptSegment] = []
        offset = 0.0
        keyword_set = {k.lower() for k in plan.keywords}

        try:
            for idx, beat in enumerate(plan.beats, start=1):
                vo_wav = self.settings.temp_dir / f"{project.id}_sum_vo_{idx}.wav"
                beat_dur, beat_words = self.tts.synthesize(
                    text=beat.narration,
                    wav_out=vo_wav,
                    language=lang,
                )
                audio_parts.append(vo_wav)

                # Extract matching visual scene for exact beat_dur
                vis_start = beat.visual_start_time
                vis_end = min(project.video_info.duration, vis_start + beat_dur)
                if vis_end - vis_start < beat_dur - 0.2:
                    vis_start = max(0.0, project.video_info.duration - beat_dur)
                    vis_end = project.video_info.duration

                focus_x = self.face_tracker.compute_focus_x(
                    source_video, vis_start, vis_end, framing_mode=FramingMode.AUTO
                )
                vis_part = self.settings.temp_dir / f"{project.id}_sum_vis_{idx}.mp4"
                self.ffmpeg.render_vertical_clip(
                    source_video=source_video,
                    output_clip=vis_part,
                    start_time=vis_start,
                    end_time=max(vis_start + 1.0, vis_end),
                    source_width=project.video_info.width,
                    source_height=project.video_info.height,
                    focus_x=focus_x,
                    ass_subtitle_path=None,
                    framing_mode=FramingMode.FIT_BLUR,
                    show_voice_wave=False,
                    watermark_boxes=project.video_info.watermark_boxes,
                    has_audio=project.video_info.has_audio,
                )
                visual_parts.append(vis_part)

                shifted_words = [
                    WordTimestamp(
                        word=w.word,
                        start=round(w.start + offset, 3),
                        end=round(w.end + offset, 3),
                        is_keyword=any(kw in w.word.lower() for kw in keyword_set if len(kw) > 2),
                    )
                    for w in beat_words
                ]
                summary_segments.append(
                    TranscriptSegment(
                        id=idx,
                        start=round(offset, 3),
                        end=round(offset + beat_dur, 3),
                        text=beat.narration,
                        words=shifted_words,
                    )
                )
                offset += beat_dur

            if not visual_parts or not audio_parts:
                return None

            raw_visual = self.settings.temp_dir / f"{project.id}_sum_raw_vis.mp4"
            self._concat_mp4_segments(visual_parts, raw_visual)

            # Concat voiceover WAVs cleanly with FFmpeg
            vo_list = self.settings.temp_dir / f"{project.id}_sum_vo_list.txt"
            vo_list.write_text(
                "\n".join(f"file '{p.resolve().as_posix()}'" for p in audio_parts),
                encoding="utf-8",
            )
            full_vo_wav = self.settings.temp_dir / f"{project.id}_sum_vo_full.wav"
            subprocess.run(
                [
                    self.ffmpeg.ffmpeg_exe,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(vo_list),
                    "-acodec",
                    "pcm_s16le",
                    str(full_vo_wav),
                ],
                capture_output=True,
                check=True,
            )

            master_id = f"master_summary_{uuid.uuid4().hex[:6]}"
            style = CaptionStyle(highlight_color="#3B82F6")
            ass_filename = f"{project.id}_{master_id}.ass"
            ass_path = self.settings.subtitles_dir / ass_filename
            self.subtitles.write_ass_and_srt(
                summary_segments, style, ass_path, ass_path.with_suffix(".srt")
            )

            final_filename = f"{project.id}_{master_id}.mp4"
            final_path = self.settings.clips_dir / final_filename
            bgm_wav = self.settings.temp_dir / f"{project.id}_sum_bgm.wav"
            synthesize_trending_bgm(max(3.0, offset), bgm_wav, preset="trending_lofi")
            try:
                self._burn_subtitles_and_mix_audio(
                    visual_video=raw_visual,
                    voiceover_wav=full_vo_wav,
                    ass_path=ass_path,
                    output_mp4=final_path,
                    bgm_wav=bgm_wav,
                )
            finally:
                bgm_wav.unlink(missing_ok=True)

            return MasterShort(
                id=master_id,
                kind="summary_short",
                badge="AI Summary Short",
                title=plan.title,
                description=plan.description,
                hashtags=plan.hashtags or ["#Shorts", "#Summary"],
                keywords=plan.keywords,
                script_text=" ".join(b.narration for b in plan.beats),
                duration=round(offset, 2),
                video_filename=final_filename,
                subtitle_filename=ass_filename,
                subtitle_segments=summary_segments,
                caption_style=style,
                transformative=TransformativeSettings(
                    enabled=True,
                    audio_mode="royalty_free_replace",
                    voice_source="ai",
                    intro_hook_text=plan.title,
                    commentary_text=" ".join(b.narration for b in plan.beats),
                    include_royalty_free_music=True,
                ),
            )
        finally:
            for p in visual_parts + audio_parts:
                p.unlink(missing_ok=True)
            for name in (
                f"{project.id}_sum_raw_vis.mp4",
                f"{project.id}_sum_vo_list.txt",
                f"{project.id}_sum_vo_full.wav",
            ):
                (self.settings.temp_dir / name).unlink(missing_ok=True)
