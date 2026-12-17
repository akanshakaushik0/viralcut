from __future__ import annotations

import logging
import os
import subprocess
import uuid
import wave
from pathlib import Path
from typing import List, Optional, Tuple

from PIL import Image, ImageDraw

from app.core.config import Settings, get_settings
from app.core.exceptions import VideoExportError, ViralCutError
from app.core.security import safe_resolve_child
from app.models.schemas import (
    CaptionStyle,
    ClipMetadata,
    MasterShort,
    ProjectRecord,
    TranscriptSegment,
    TransformativeSettings,
    WordTimestamp,
)
from app.services.ai_analyzer import get_ai_provider
from app.services.face_tracking_service import FaceTrackingService
from app.services.ffmpeg_service import (
    FFmpegService,
    create_hook_banner_png,
    detect_corner_watermarks,
)
from app.services.music_service import prepare_bgm_track, synthesize_transition_sfx
from app.services.storage_service import cleanup_retired_file
from app.services.subtitle_service import SubtitleService
from app.services.transcription_service import get_transcription_provider
from app.services.tts_service import TTSService

logger = logging.getLogger(__name__)


def _create_hook_banner_png(
    hook_text: str,
    out_png: Path,
    center_vertical: bool = False,
) -> Optional[Path]:
    return create_hook_banner_png(
        hook_text,
        out_png,
        y_pos=132,
        center_vertical=center_vertical,
    )


class TransformativeClipService:
    """Applies AI/recorded voiceover commentary, procedural royalty-free music, and intro hook overlays to clips."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.ffmpeg = FFmpegService()
        self.face_tracker = FaceTrackingService()
        self.subtitles = SubtitleService()
        self.tts = TTSService()

    def _normalize_audio_to_wav(self, src_audio: Path, wav_out: Path) -> float:
        cmd = [
            self.ffmpeg.ffmpeg_exe,
            "-y",
            "-i",
            str(src_audio.resolve()),
            "-acodec",
            "pcm_s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            str(wav_out.resolve()),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not wav_out.exists():
            raise ViralCutError(f"Failed to normalize recorded voice audio: {proc.stderr[-300:]}")
        with wave.open(str(wav_out), "rb") as wf:
            return round(wf.getnframes() / float(wf.getframerate() or 24000), 3)

    def _prepare_commentary_audio(
        self,
        tf: TransformativeSettings,
        language: str,
        wav_out: Path,
    ) -> Tuple[Optional[Path], float, List[WordTimestamp]]:
        if tf.voice_source == "recorded" and tf.recorded_audio_filename:
            rec_path = safe_resolve_child(
                self.settings.audio_dir, self.settings.audio_dir / tf.recorded_audio_filename
            )
            if rec_path.exists():
                dur = self._normalize_audio_to_wav(rec_path, wav_out)
                words: List[WordTimestamp] = []
                if tf.commentary_text.strip():
                    tokens = tf.commentary_text.strip().split()
                    step = max(0.12, dur / max(1, len(tokens)))
                    words = [
                        WordTimestamp(
                            word=tok,
                            start=round(i * step, 3),
                            end=round(min(dur, (i + 1) * step), 3),
                        )
                        for i, tok in enumerate(tokens)
                    ]
                else:
                    try:
                        segs, _, _ = get_transcription_provider(self.settings).transcribe(
                            wav_out, language=language
                        )
                        words = [w for s in segs for w in s.words]
                    except Exception:
                        pass
                return wav_out, dur, words

        if tf.commentary_text.strip():
            dur, words = self.tts.synthesize(
                text=tf.commentary_text.strip(),
                wav_out=wav_out,
                language=language,
                voice_id=tf.voice_id,
            )
            # Rule 2: Keep AI intro hook crisp (2-3 seconds max) so main speaker starts quickly
            if tf.audio_mode == "commentary_mix" and dur > 3.2:
                tempo = min(1.45, dur / 2.8)
                sped_wav = wav_out.with_name(f"{wav_out.stem}_fast.wav")
                sp_proc = subprocess.run(
                    [
                        self.ffmpeg.ffmpeg_exe,
                        "-y",
                        "-i",
                        str(wav_out.resolve()),
                        "-filter:a",
                        f"atempo={tempo:.3f}",
                        str(sped_wav.resolve()),
                    ],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if sp_proc.returncode == 0 and sped_wav.exists():
                    wav_out.write_bytes(sped_wav.read_bytes())
                    sped_wav.unlink(missing_ok=True)
                    with wave.open(str(wav_out), "rb") as wf:
                        new_dur = round(wf.getnframes() / float(wf.getframerate() or 24000), 3)
                    ratio = new_dur / max(0.1, dur)
                    dur = new_dur
                    words = [
                        WordTimestamp(
                            word=w.word,
                            start=round(w.start * ratio, 3),
                            end=round(w.end * ratio, 3),
                            is_keyword=w.is_keyword,
                        )
                        for w in words
                    ]
            return wav_out, dur, words

        return None, 0.0, []

    def generate_auto_plan(
        self,
        project: ProjectRecord,
        clip: ClipMetadata,
    ) -> TransformativeSettings:
        """Use AI to write a crisp 2-3s intro hook + commentary script for the clip."""
        lang = project.detected_language or project.language or "en"
        if lang == "auto":
            lang = "en"
        clip_text = " ".join(s.text for s in clip.subtitle_segments).strip() or clip.title
        plan = get_ai_provider(self.settings).generate_clip_commentary(
            clip_title=clip.title,
            clip_transcript=clip_text,
            language=lang,
        )
        # Keep spoken commentary punchy (max 10 words for ~2-3s intro)
        commentary_words = plan.commentary_script.strip().split()
        short_commentary = " ".join(commentary_words[:10]) if len(commentary_words) > 10 else plan.commentary_script.strip()
        default_voice = "hi-male" if lang.startswith("hi") else "en-male"
        return TransformativeSettings(
            enabled=True,
            audio_mode="commentary_mix",
            voice_source="ai",
            voice_id=clip.transformative.voice_id or default_voice,
            commentary_text=short_commentary,
            intro_hook_text=plan.intro_hook_text,
            include_royalty_free_music=True,
            recorded_audio_filename=clip.transformative.recorded_audio_filename,
        )

    def generate_auto_master_plan(
        self,
        project: ProjectRecord,
        master: MasterShort,
    ) -> TransformativeSettings:
        """Use AI to write a punchy intro hook + commentary script for a Featured Master Short."""
        lang = project.detected_language or project.language or "en"
        if lang == "auto":
            lang = "en"
        body_text = master.script_text.strip() or master.description or master.title
        plan = get_ai_provider(self.settings).generate_clip_commentary(
            clip_title=master.title,
            clip_transcript=body_text,
            language=lang,
        )
        default_voice = "hi-male" if lang.startswith("hi") else "en-male"
        # Summary short already uses 100% AI voice; Full Ready Short gets sequential intro commentary
        mode = "royalty_free_replace" if master.kind == "summary_short" else "commentary_mix"
        return TransformativeSettings(
            enabled=True,
            audio_mode=mode,
            voice_source="ai",
            voice_id=master.transformative.voice_id or default_voice,
            commentary_text=plan.commentary_script if master.kind != "summary_short" else master.script_text,
            intro_hook_text=plan.intro_hook_text,
            include_royalty_free_music=True,
        )

    def _assemble_transformative_mp4(
        self,
        item_key: str,
        base_mp4: Path,
        base_duration: float,
        tf: TransformativeSettings,
        base_segments: List[TranscriptSegment],
        caption_style: CaptionStyle,
        subtitle_filename: str,
        output_mp4: Path,
        language: str,
        temp_files: List[Path],
        transition_style: str = "smooth_dissolve",
        music_preset: str = "trending_lofi",
        music_volume: float = 0.28,
        custom_music_path: Optional[Path] = None,
    ) -> float:
        """Shared FFmpeg assembly applying hook banner, xfade transition, 2-3s intro, trending music, and captions."""
        vo_wav_path = self.settings.temp_dir / f"{item_key}_vo.wav"
        temp_files.append(vo_wav_path)
        vo_wav, vo_dur, vo_words = self._prepare_commentary_audio(tf, language, vo_wav_path)

        prepend_intro = tf.audio_mode == "commentary_mix" and vo_wav is not None and vo_dur > 0.2
        total_out_dur = round(base_duration + vo_dur, 2) if prepend_intro else base_duration

        bgm_wav: Optional[Path] = None
        use_bgm = (tf.include_royalty_free_music and music_preset != "none") or music_preset == "custom"
        if use_bgm:
            bgm_candidate = self.settings.temp_dir / f"{item_key}_bgm.wav"
            temp_files.append(bgm_candidate)
            bgm_wav = prepare_bgm_track(
                ffmpeg_exe=self.ffmpeg.ffmpeg_exe,
                duration_sec=max(3.0, total_out_dur),
                wav_out=bgm_candidate,
                preset=music_preset,
                custom_music_path=custom_music_path,
            )

        trans_d = 0.40 if (prepend_intro and transition_style != "none" and base_duration >= 1.5) else 0.0
        sfx_wav: Optional[Path] = None
        if trans_d > 0.0:
            sfx_candidate = self.settings.temp_dir / f"{item_key}_sfx.wav"
            temp_files.append(sfx_candidate)
            sfx_wav = synthesize_transition_sfx(sfx_candidate)

        hook_png: Optional[Path] = None
        if tf.intro_hook_text.strip():
            candidate_png = self.settings.temp_dir / f"{item_key}_hook.png"
            temp_files.append(candidate_png)
            hook_png = _create_hook_banner_png(
                tf.intro_hook_text,
                candidate_png,
                center_vertical=prepend_intro,
            )

        ass_path = self.settings.subtitles_dir / subtitle_filename
        if prepend_intro and vo_words:
            vo_seg = TranscriptSegment(
                id=0,
                start=0.0,
                end=vo_dur,
                text=" ".join(w.word for w in vo_words),
                words=vo_words,
            )
            shifted_segments: List[TranscriptSegment] = []
            for s in base_segments:
                shifted_words = [
                    WordTimestamp(
                        word=w.word,
                        start=round(w.start + vo_dur, 3),
                        end=round(w.end + vo_dur, 3),
                        is_keyword=w.is_keyword,
                    )
                    for w in s.words
                ]
                shifted_segments.append(
                    TranscriptSegment(
                        id=s.id,
                        start=round(s.start + vo_dur, 3),
                        end=round(s.end + vo_dur, 3),
                        text=s.text,
                        words=shifted_words,
                    )
                )
            caption_segments = [vo_seg, *shifted_segments]
        elif tf.audio_mode == "royalty_free_replace" and vo_wav is not None and vo_words:
            caption_segments = [
                TranscriptSegment(
                    id=0,
                    start=0.0,
                    end=vo_dur,
                    text=" ".join(w.word for w in vo_words),
                    words=vo_words,
                )
            ]
        else:
            caption_segments = base_segments

        self.subtitles.write_ass_and_srt(
            caption_segments,
            caption_style,
            ass_path,
            ass_path.with_suffix(".srt"),
        )

        inputs: List[str] = []
        next_idx = 0

        intro_idx: Optional[int] = None
        if prepend_intro:
            intro_mp4 = self.settings.temp_dir / f"{item_key}_intro.mp4"
            temp_files.append(intro_mp4)
            intro_total_dur = vo_dur + trans_d
            intro_src_dur = min(base_duration, max(2.0, intro_total_dur))
            intro_cmd = [
                self.ffmpeg.ffmpeg_exe,
                "-y",
                "-stream_loop",
                "-1",
                "-t",
                f"{intro_total_dur:.3f}",
                "-i",
                str(base_mp4.resolve()),
                "-t",
                f"{intro_total_dur:.3f}",
                "-vf",
                f"trim=0:{intro_src_dur:.3f},setpts=PTS-STARTPTS,gblur=sigma=34,eq=brightness=-0.10:saturation=1.08",
                "-an",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "12",
                "-pix_fmt",
                "yuv420p",
                str(intro_mp4.resolve()),
            ]
            iproc = subprocess.run(intro_cmd, capture_output=True, text=True, check=False)
            if iproc.returncode != 0 or not intro_mp4.exists():
                raise VideoExportError(
                    "Failed to render intro hook visual sequence.",
                    detail=(iproc.stderr or "")[-500:],
                )
            inputs.extend(["-i", str(intro_mp4.resolve())])
            intro_idx = next_idx
            next_idx += 1

        base_idx = next_idx
        inputs.extend(["-i", str(base_mp4.resolve())])
        next_idx += 1

        hook_idx: Optional[int] = None
        if hook_png is not None:
            inputs.extend(["-loop", "1", "-i", str(hook_png.resolve())])
            hook_idx = next_idx
            next_idx += 1

        vo_idx: Optional[int] = None
        if vo_wav is not None and tf.audio_mode != "original":
            inputs.extend(["-i", str(vo_wav.resolve())])
            vo_idx = next_idx
            next_idx += 1

        bgm_idx: Optional[int] = None
        if bgm_wav is not None:
            inputs.extend(["-i", str(bgm_wav.resolve())])
            bgm_idx = next_idx
            next_idx += 1

        sfx_idx: Optional[int] = None
        if sfx_wav is not None and sfx_wav.exists():
            inputs.extend(["-i", str(sfx_wav.resolve())])
            sfx_idx = next_idx
            next_idx += 1

        filter_parts: List[str] = []

        if prepend_intro and intro_idx is not None and vo_idx is not None:
            if trans_d > 0.0:
                xfade_name = {
                    "slide_up": "slideup",
                    "zoom_whip": "circleopen",
                }.get(transition_style, "smoothup")
                filter_parts.append(
                    f"[{intro_idx}:v]setsar=1,settb=AVTB[vintro];[{base_idx}:v]setsar=1,settb=AVTB[vmain];"
                    f"[vintro][vmain]xfade=transition={xfade_name}:duration={trans_d:.3f}:offset={vo_dur:.3f}[vconcat]"
                )
            else:
                filter_parts.append(
                    f"[{intro_idx}:v]setsar=1[vintro];[{base_idx}:v]setsar=1[vmain];"
                    "[vintro][vmain]concat=n=2:v=1:a=0[vconcat]"
                )
            if hook_idx is not None:
                hook_end = max(0.5, vo_dur)
                filter_parts.append(
                    f"[vconcat][{hook_idx}:v]overlay=0:0:enable='between(t,0,{hook_end:.2f})'[vhook];"
                    f"[vhook]ass={ass_path.name}[vout]"
                )
            else:
                filter_parts.append(f"[vconcat]ass={ass_path.name}[vout]")

            filter_parts.append(
                f"[{vo_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,highpass=f=80,dynaudnorm=f=150:g=15,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.15[avo];"
                f"[{base_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,highpass=f=80,acompressor=threshold=-18dB:ratio=3:attack=10:release=120,dynaudnorm=f=150:g=15,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.15[amain];"
                "[avo][amain]concat=n=2:v=0:a=1[aspeech]"
            )
            speech_src = "[aspeech]"
            if sfx_idx is not None:
                delay_ms = max(0, int((vo_dur - 0.14) * 1000))
                filter_parts.append(
                    f"[{sfx_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,adelay={delay_ms}|{delay_ms},volume=0.35[asfx];"
                    "[aspeech][asfx]amix=inputs=2:duration=first:normalize=0[aspeech_sfx]"
                )
                speech_src = "[aspeech_sfx]"

            if bgm_idx is not None:
                # Keep BGM clearly underneath speech (~7-8% default) so dialogue is never drowned out
                bgm_vol = max(0.0, min(0.18, music_volume * 0.25))
                filter_parts.append(
                    f"{speech_src}aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[sp][sc];"
                    f"[{bgm_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={bgm_vol:.3f}[abgm];"
                    "[abgm][sc]sidechaincompress=threshold=0.06:ratio=2.4:attack=25:release=350,"
                    "aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[bg_duck];"
                    "[sp][bg_duck]amix=inputs=2:duration=first:normalize=0[aout]"
                )
            else:
                filter_parts.append(f"{speech_src}acopy[aout]")
        else:
            if hook_idx is not None:
                hook_end = min(total_out_dur, max(4.5, vo_dur + 0.5))
                filter_parts.append(
                    f"[{base_idx}:v][{hook_idx}:v]overlay=0:0:enable='between(t,0,{hook_end:.2f})'[vhook];"
                    f"[vhook]ass={ass_path.name}[vout]"
                )
            else:
                filter_parts.append(f"[{base_idx}:v]ass={ass_path.name}[vout]")

            audio_streams: List[str] = []
            if tf.audio_mode == "royalty_free_replace":
                if vo_idx is not None:
                    filter_parts.append(f"[{vo_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.15[avo]")
                    audio_streams.append("[avo]")
                if bgm_idx is not None:
                    filter_parts.append(f"[{bgm_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.08[abgm]")
                    audio_streams.append("[abgm]")
                if not audio_streams:
                    filter_parts.append(f"[{base_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.0[aout]")
            else:
                filter_parts.append(f"[{base_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.15[aorig]")
                audio_streams.append("[aorig]")
                if bgm_idx is not None:
                    filter_parts.append(f"[{bgm_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.06[abgm]")
                    audio_streams.append("[abgm]")

            if len(audio_streams) > 1:
                filter_parts.append(
                    f"{''.join(audio_streams)}amix=inputs={len(audio_streams)}:duration=first:normalize=0[aout]"
                )
            elif len(audio_streams) == 1:
                filter_parts.append(f"{audio_streams[0]}acopy[aout]")

        filter_complex = ";".join(filter_parts)

        tmp_out = output_mp4.with_name(f"{output_mp4.stem}.tmp{output_mp4.suffix}")
        temp_files.append(tmp_out)
        cmd = [
            self.ffmpeg.ffmpeg_exe,
            "-y",
            *inputs,
            "-filter_complex",
            filter_complex,
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "17",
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
            "-shortest",
            "-movflags",
            "+faststart",
            str(tmp_out.resolve()),
        ]
        proc = subprocess.run(
            cmd, cwd=str(ass_path.parent), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
        )
        if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size < 5000:
            # Safe compatibility fallback: concat/base + simple amix without sidechaincompress/xfade/ass
            tmp_out.unlink(missing_ok=True)
            safe_parts: List[str] = []
            if prepend_intro and intro_idx is not None and vo_idx is not None:
                safe_parts.append(
                    f"[{intro_idx}:v]setsar=1[vintro];[{base_idx}:v]setsar=1[vmain];"
                    "[vintro][vmain]concat=n=2:v=1:a=0[vout]"
                )
                safe_parts.append(
                    f"[{vo_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[avo];"
                    f"[{base_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[amain];"
                    "[avo][amain]concat=n=2:v=0:a=1[aspeech]"
                )
                if bgm_idx is not None:
                    bgm_vol = max(0.0, min(0.28, music_volume * 0.45))
                    safe_parts.append(
                        "[aspeech]volume=1.80[aspeech_up];"
                        f"[{bgm_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={bgm_vol:.3f}[abgm];"
                        "[aspeech_up][abgm]amix=inputs=2:duration=first[aout]"
                    )
                else:
                    safe_parts.append("[aspeech]acopy[aout]")
            else:
                safe_parts.append(f"[{base_idx}:v]null[vout]")
                if tf.audio_mode == "royalty_free_replace" and vo_idx is not None:
                    safe_parts.append(
                        f"[{vo_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
                    )
                elif bgm_idx is not None:
                    safe_parts.append(
                        f"[{base_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.80[aorig];"
                        f"[{bgm_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.12[abgm];"
                        "[aorig][abgm]amix=inputs=2:duration=first[aout]"
                    )
                else:
                    safe_parts.append(
                        f"[{base_idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo[aout]"
                    )
            safe_cmd = [
                self.ffmpeg.ffmpeg_exe,
                "-y",
                *inputs,
                "-filter_complex",
                ";".join(safe_parts),
                "-map",
                "[vout]",
                "-map",
                "[aout]",
                "-c:v",
                "libx264",
                "-preset",
                "fast",
                "-crf",
                "17",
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
                str(tmp_out.resolve()),
            ]
            proc2 = subprocess.run(
                safe_cmd, cwd=str(ass_path.parent), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
            )
            if proc2.returncode != 0 or not tmp_out.exists():
                raise VideoExportError(
                    "FFmpeg failed while applying copyright-safe transformative edits.",
                    detail=(proc2.stderr or proc.stderr or "")[-600:],
                )

        os.replace(tmp_out, output_mp4)
        return total_out_dur

    def render_transformative_clip(
        self,
        project: ProjectRecord,
        clip: ClipMetadata,
    ) -> ClipMetadata:
        """Render 1080x1920 vertical clip with optional intro hook banner, commentary voiceover, and royalty-free music."""
        if not project.video_info:
            raise ViralCutError("Original source video missing for this project.")

        source_video = self.settings.uploads_dir / project.video_info.filename
        lang = project.detected_language or project.language or "en"
        temp_files: List[Path] = []

        try:
            focus_x = self.face_tracker.compute_focus_x(
                video_path=source_video,
                start_time=clip.start_time,
                end_time=clip.end_time,
                framing_mode=clip.framing_mode,
                custom_focus_x=clip.custom_focus_x,
            )
            clip.custom_focus_x = focus_x

            if project.video_info.watermark_boxes is None:
                project.video_info.watermark_boxes = detect_corner_watermarks(source_video)

            custom_music_path: Optional[Path] = None
            if clip.music_preset == "custom" and clip.custom_music_filename:
                candidate_music = safe_resolve_child(
                    self.settings.audio_dir, self.settings.audio_dir / clip.custom_music_filename
                )
                if candidate_music.exists():
                    custom_music_path = candidate_music

            base_mp4 = self.settings.temp_dir / f"{project.id}_{clip.id}_base.mp4"
            temp_files.append(base_mp4)
            self.ffmpeg.render_vertical_clip(
                source_video=source_video,
                output_clip=base_mp4,
                start_time=clip.start_time,
                end_time=clip.end_time,
                source_width=project.video_info.width,
                source_height=project.video_info.height,
                focus_x=focus_x,
                ass_subtitle_path=None,
                framing_mode=clip.framing_mode,
                hook_banner_png=None,
                crf=12,
                watermark_boxes=project.video_info.watermark_boxes,
                split_left_x=clip.split_left_x,
                split_right_x=clip.split_right_x,
                include_bgm=False,
                transition_style=clip.transition_style,
                music_preset="none",
                has_audio=project.video_info.has_audio,
            )

            old_filename = clip.video_filename
            new_filename = f"{project.id}_{clip.id}_{uuid.uuid4().hex[:5]}.mp4"
            new_mp4 = self.settings.clips_dir / new_filename

            clip_body_dur = round(clip.end_time - clip.start_time, 2)
            clip.duration = self._assemble_transformative_mp4(
                item_key=f"{project.id}_{clip.id}",
                base_mp4=base_mp4,
                base_duration=clip_body_dur,
                tf=clip.transformative,
                base_segments=clip.subtitle_segments,
                caption_style=clip.caption_style,
                subtitle_filename=clip.subtitle_filename,
                output_mp4=new_mp4,
                language=lang,
                temp_files=temp_files,
                transition_style=clip.transition_style,
                music_preset=clip.music_preset,
                music_volume=clip.music_volume,
                custom_music_path=custom_music_path,
            )
            clip.video_filename = new_filename
            if old_filename and old_filename != new_filename:
                cleanup_retired_file(self.settings.clips_dir / old_filename)
            return clip
        finally:
            for p in temp_files:
                p.unlink(missing_ok=True)

    def render_transformative_master_short(
        self,
        project: ProjectRecord,
        master: MasterShort,
    ) -> MasterShort:
        """Apply intro hook banner, sequential commentary, and royalty-free music to a Featured Master Short."""
        lang = project.detected_language or project.language or "en"
        master_path = self.settings.clips_dir / master.video_filename
        if not master_path.exists():
            raise ViralCutError("Master Short video file is missing on disk.")

        temp_files: List[Path] = []
        try:
            # Copy current master MP4 to temp as base input (note: summary_short already keeps its own VO + BGM)
            base_copy = self.settings.temp_dir / f"{project.id}_{master.id}_mbase.mp4"
            temp_files.append(base_copy)
            base_copy.write_bytes(master_path.read_bytes())

            if master.kind == "summary_short":
                # Summary short already has 100% AI voice + royalty-free music; just add crisp top hook banner overlay
                hook_png = _create_hook_banner_png(
                    master.transformative.intro_hook_text or master.title,
                    self.settings.temp_dir / f"{project.id}_{master.id}_mhook.png",
                )
                if hook_png is not None:
                    temp_files.append(hook_png)
                    out_tmp = self.settings.temp_dir / f"{project.id}_{master.id}_mout.mp4"
                    temp_files.append(out_tmp)
                    hook_end = min(max(3.5, master.duration), 6.0)
                    cmd = [
                        self.ffmpeg.ffmpeg_exe,
                        "-y",
                        "-i",
                        str(base_copy.resolve()),
                        "-loop",
                        "1",
                        "-i",
                        str(hook_png.resolve()),
                        "-filter_complex",
                        f"[0:v][1:v]overlay=0:0:enable='between(t,0,{hook_end:.2f})'[vout]",
                        "-map",
                        "[vout]",
                        "-map",
                        "0:a",
                        "-c:v",
                        "libx264",
                        "-preset",
                        "fast",
                        "-crf",
                        "17",
                        "-profile:v",
                        "high",
                        "-pix_fmt",
                        "yuv420p",
                        "-c:a",
                        "copy",
                        "-shortest",
                        "-movflags",
                        "+faststart",
                        str(out_tmp.resolve()),
                    ]
                    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if proc.returncode != 0 or not out_tmp.exists():
                        raise VideoExportError("Failed to overlay hook banner on Summary Short.", detail=proc.stderr[-400:])
                    master_path.write_bytes(out_tmp.read_bytes())
                return master

            # Full Ready Short already has body captions burned in; only burn intro commentary captions [0..vo_dur]
            master.duration = self._assemble_transformative_mp4(
                item_key=f"{project.id}_{master.id}",
                base_mp4=base_copy,
                base_duration=master.duration,
                tf=master.transformative,
                base_segments=[],
                caption_style=master.caption_style,
                subtitle_filename=master.subtitle_filename,
                output_mp4=master_path,
                language=lang,
                temp_files=temp_files,
            )
            return master
        finally:
            for p in temp_files:
                p.unlink(missing_ok=True)
