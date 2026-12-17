from __future__ import annotations

import logging
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.core.exceptions import FFmpegProcessingError, InvalidVideoError, VideoExportError
from app.models.schemas import FramingMode, VideoInfo

logger = logging.getLogger(__name__)


def _get_banner_font(size: int):
    candidates = [
        r"C:\Windows\Fonts\NirmalaB.ttf",
        r"C:\Windows\Fonts\Nirmala.ttc",
        r"C:\Windows\Fonts\seguisb.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def create_hook_banner_png(
    hook_text: str,
    out_png: Path,
    y_pos: int = 132,
    center_vertical: bool = False,
) -> Optional[Path]:
    """Create a 1080x1920 transparent PNG overlay with a crisp hook banner (top or center-intro)."""
    clean = " ".join((hook_text or "").split())
    if not clean:
        return None

    canvas = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    font = _get_banner_font(56 if center_vertical else 46)
    max_text_w = 900 if center_vertical else 860
    max_lines = 3 if center_vertical else 2

    words = clean.split()
    lines: List[str] = []
    cur = ""
    for w in words:
        trial = f"{cur} {w}".strip()
        bbox = draw.textbbox((0, 0), trial, font=font)
        if bbox[2] - bbox[0] <= max_text_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    lines = lines[:max_lines]

    line_heights = []
    max_w = 0
    for ln in lines:
        b = draw.textbbox((0, 0), ln, font=font)
        max_w = max(max_w, b[2] - b[0])
        line_heights.append(b[3] - b[1])

    pad_x, pad_y = (56, 36) if center_vertical else (40, 22)
    gap = 16 if center_vertical else 12
    box_w = min(980 if center_vertical else 900, max_w + pad_x * 2)
    box_h = sum(line_heights) + gap * max(0, len(lines) - 1) + pad_y * 2
    bx1 = (1080 - box_w) // 2
    by1 = max(160, (1920 - box_h) // 2 - 110) if center_vertical else y_pos

    draw.rounded_rectangle(
        (bx1, by1, bx1 + box_w, by1 + box_h),
        radius=32 if center_vertical else 26,
        fill=(10, 12, 24, 240),
        outline=(250, 204, 21, 245) if not center_vertical else (168, 85, 247, 250),
        width=5 if center_vertical else 4,
    )

    y_cursor = by1 + pad_y
    for idx, ln in enumerate(lines):
        b = draw.textbbox((0, 0), ln, font=font)
        lw = b[2] - b[0]
        lx = (1080 - lw) // 2
        draw.text((lx, y_cursor - b[1]), ln, font=font, fill=(255, 255, 255, 255))
        y_cursor += line_heights[idx] + gap

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, format="PNG")
    return out_png


def detect_corner_watermarks(video_path: Path) -> List[List[int]]:
    """Detect static corner channel/sponsor watermarks across distant frames of a video."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        total_frames = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
        dur = total_frames / fps if fps > 0 and total_frames > 0 else 0.0
        if w < 320 or h < 240 or dur < 12.0:
            return []

        frames = []
        for frac in (0.08, 0.22, 0.38, 0.55, 0.72, 0.88):
            cap.set(cv2.CAP_PROP_POS_MSEC, frac * dur * 1000.0)
            ok, frame = cap.read()
            if ok and frame is not None:
                frames.append(frame)
        if len(frames) < 4:
            return []

        # Ensure the center of the video actually moves (skip static slideshows/images)
        cx1, cx2 = int(w * 0.3), int(w * 0.7)
        cy1, cy2 = int(h * 0.3), int(h * 0.7)
        center_stack = np.stack([f[cy1:cy2, cx1:cx2].astype("float32") for f in frames], axis=0)
        if float(np.std(center_stack, axis=0).mean()) < 5.0:
            return []

        rw, rh = int(w * 0.25), int(h * 0.25)
        corners = [
            (w - rw, 0),      # top-right
            (0, 0),           # top-left
            (w - rw, h - rh), # bottom-right
            (0, h - rh),      # bottom-left
        ]
        boxes: List[List[int]] = []
        for x0, y0 in corners:
            rois = np.stack([f[y0 : y0 + rh, x0 : x0 + rw].astype("float32") for f in frames], axis=0)
            med = np.median(rois, axis=0)
            std = np.std(rois, axis=0).mean(axis=2)
            gray = cv2.cvtColor(med.astype("uint8"), cv2.COLOR_BGR2GRAY).astype("float32")
            blur = cv2.GaussianBlur(gray, (31, 31), 0)
            hp = np.abs(gray - blur)
            mask = ((std < 9.5) & (hp > 18.0)).astype("uint8") * 255
            mask = cv2.dilate(mask, np.ones((15, 15), np.uint8))

            n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(mask)
            pts = []
            for i in range(1, n_lbl):
                bx, by, bw, bh, area = stats[i]
                if area > 150 and bw < rw * 0.85 and bh < rh * 0.85:
                    pts.append((int(bx), int(by), int(bx + bw), int(by + bh)))
            if not pts:
                continue

            pad = 16
            lx1 = max(2, min(p[0] for p in pts) + x0 - pad)
            ly1 = max(2, min(p[1] for p in pts) + y0 - pad)
            lx2 = min(w - 2, max(p[2] for p in pts) + x0 + pad)
            ly2 = min(h - 2, max(p[3] for p in pts) + y0 + pad)
            bw, bh = lx2 - lx1, ly2 - ly1
            if 14 <= bw <= int(w * 0.22) and 14 <= bh <= int(h * 0.22) and lx1 >= 2 and ly1 >= 2 and lx2 <= w - 2 and ly2 <= h - 2:
                boxes.append([lx1, ly1, bw, bh])
            if len(boxes) >= 2:
                break
        return boxes
    except Exception as exc:
        logger.debug("Corner watermark scan skipped: %s", exc)
        return []
    finally:
        cap.release()


def detect_timed_popup_banners(
    video_path: Path,
    start_time: float,
    end_time: float,
) -> List[Tuple[int, int, int, int, float, float]]:
    """
    Detect brief lower-third white Subscribe / channel promo pop-up cards in a clip.
    Returns [(x, y, w, h, rel_t_start, rel_t_end), ...].
    """
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return []
    try:
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
        dur = max(1.0, end_time - start_time)
        if w < 480 or h < 360 or dur < 5.0:
            return []

        rx0, rx1 = int(w * 0.20), int(w * 0.80)
        ry0, ry1 = int(h * 0.65), int(h * 0.98)
        morph_k = np.ones((9, 9), np.uint8)

        raw_hits: List[Tuple[float, int, int, int, int]] = []
        sample_step = max(0.8, dur / 12.0)
        rel_t = 0.25
        while rel_t < dur:
            cap.set(cv2.CAP_PROP_POS_MSEC, (start_time + rel_t) * 1000.0)
            ok, frame = cap.read()
            if ok and frame is not None:
                roi = frame[ry0:ry1, rx0:rx1]
                mask = ((roi[:, :, 0] > 215) & (roi[:, :, 1] > 215) & (roi[:, :, 2] > 215)).astype("uint8") * 255
                if int(cv2.countNonZero(mask)) > 1500:
                    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, morph_k)
                    n_lbl, _, stats, _ = cv2.connectedComponentsWithStats(mask)
                    for i in range(1, n_lbl):
                        bx, by, bw, bh, area = stats[i]
                        if (
                            bw >= w * 0.18
                            and bw <= w * 0.55
                            and bh >= h * 0.045
                            and bh <= h * 0.22
                            and (bw / max(1, bh)) >= 2.5
                            and (area / max(1, bw * bh)) >= 0.55
                        ):
                            raw_hits.append((rel_t, int(rx0 + bx), int(ry0 + by), int(bw), int(bh)))
                            break
            rel_t += sample_step

        if not raw_hits:
            return []

        # Group contiguous popup appearances (>= 1.5s duration, < 45% of total clip so permanent objects aren't touched)
        bursts: List[List[Tuple[float, int, int, int, int]]] = [[raw_hits[0]]]
        for hit in raw_hits[1:]:
            prev = bursts[-1][-1]
            if (hit[0] - prev[0]) <= 1.6 and abs(hit[1] - prev[1]) < 45 and abs(hit[3] - prev[3]) < 60:
                bursts[-1].append(hit)
            else:
                bursts.append([hit])

        result: List[Tuple[int, int, int, int, float, float]] = []
        pad_px = 14
        for grp in bursts:
            t0 = grp[0][0]
            t1 = grp[-1][0]
            span = t1 - t0
            if span < 1.4 or span > dur * 0.45:
                continue
            x1 = max(2, min(g[1] for g in grp) - pad_px)
            y1 = max(2, min(g[2] for g in grp) - pad_px)
            x2 = min(w - 2, max(g[1] + g[3] for g in grp) + pad_px)
            y2 = min(h - 2, max(g[2] + g[4] for g in grp) + pad_px)
            bw, bh = x2 - x1, y2 - y1
            pt0 = max(0.0, round(t0 - 0.8, 2))
            pt1 = min(dur, round(t1 + 0.9, 2))
            if bw >= 8 and bh >= 8 and x1 >= 2 and y1 >= 2 and x2 <= w - 2 and y2 <= h - 2 and pt1 > pt0 + 0.1:
                result.append((x1, y1, bw, bh, pt0, pt1))
        return result[:4]
    except Exception as exc:
        logger.debug("Popup banner scan skipped: %s", exc)
        return []
    finally:
        cap.release()


def _summarize_ffmpeg_error(stderr: str, max_chars: int = 420) -> str:
    """Extract actionable FFmpeg error lines rather than trailing filtergraph text."""
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip()]
    important = [
        ln
        for ln in lines
        if any(
            k in ln.lower()
            for k in ("error", "invalid", "no such", "unable", "could not", "failed", "unknown")
        )
    ]
    chosen = important[-5:] if important else lines[-6:]
    summary = " | ".join(chosen)
    return summary[-max_chars:] if len(summary) > max_chars else summary


def resolve_ffmpeg_executable() -> str:
    """Prefer system/Homebrew ffmpeg (which includes libass) if installed; fallback to imageio-ffmpeg."""
    system_ffmpeg = shutil.which("ffmpeg")
    if system_ffmpeg:
        return system_ffmpeg
    for candidate in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if Path(candidate).exists():
            return candidate
    bundled = imageio_ffmpeg.get_ffmpeg_exe()
    if bundled and Path(bundled).exists():
        return bundled
    raise FFmpegProcessingError("FFmpeg binary could not be located on this system.")


class FFmpegService:
    """Wrapper around FFmpeg and OpenCV for video inspection, audio extraction, and 9:16 rendering."""

    def __init__(self) -> None:
        self.ffmpeg_exe = resolve_ffmpeg_executable()

    def probe_video(self, video_path: Path, original_name: str) -> VideoInfo:
        """Inspect video resolution, FPS, duration, and audio stream presence."""
        if not video_path.exists():
            raise InvalidVideoError("Video file does not exist.")

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            raise InvalidVideoError("Unable to open video file. It may be corrupted or unsupported.")

        try:
            width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
            height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
            raw_fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            fps = 30.0 if (not raw_fps or math.isnan(raw_fps) or raw_fps <= 0.0 or raw_fps > 240.0) else raw_fps
            frame_count = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0)
            duration = frame_count / fps if fps > 0 and frame_count > 0 else 0.0
        finally:
            cap.release()

        cmd = [self.ffmpeg_exe, "-hide_banner", "-i", str(video_path)]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        stderr = proc.stderr or ""
        has_audio = "Audio:" in stderr

        if duration <= 0.0:
            match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", stderr)
            if match:
                h, m, s = int(match.group(1)), int(match.group(2)), float(match.group(3))
                duration = h * 3600 + m * 60 + s

        if width <= 0 or height <= 0 or duration <= 0.5:
            raise InvalidVideoError(
                "Could not read valid video dimensions or duration. Please upload a valid video file."
            )

        return VideoInfo(
            filename=video_path.name,
            original_name=original_name,
            size_bytes=video_path.stat().st_size,
            duration=round(duration, 2),
            width=width,
            height=height,
            fps=round(fps, 2),
            has_audio=has_audio,
        )

    def has_audio_stream(self, video_path: Path) -> bool:
        """Return True if the media file contains at least one audio stream."""
        cmd = [self.ffmpeg_exe, "-hide_banner", "-i", str(video_path)]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return "Audio:" in (proc.stderr or "")

    def mux_video_and_audio(self, video_path: Path, audio_path: Path, output_mp4: Path) -> Path:
        """Combine a video-only file and a separate audio file losslessly into an MP4."""
        output_mp4.parent.mkdir(parents=True, exist_ok=True)
        tmp_out = output_mp4.with_name(f"{output_mp4.stem}.mux{output_mp4.suffix}")
        cmd = [
            self.ffmpeg_exe,
            "-y",
            "-i",
            str(video_path.resolve()),
            "-i",
            str(audio_path.resolve()),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-shortest",
            "-movflags",
            "+faststart",
            str(tmp_out.resolve()),
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size < 1000:
                raise InvalidVideoError(
                    "Failed to merge separate audio track with video file.",
                    detail=(proc.stderr or "")[-600:],
                )
            os.replace(tmp_out, output_mp4)
            return output_mp4
        finally:
            tmp_out.unlink(missing_ok=True)

    def detect_visual_activity_windows(
        self,
        video_path: Path,
        video_duration: float,
        target_clips: int = 6,
    ) -> List[Dict[str, float]]:
        """
        Fast-sample evenly spaced frames across a silent/video-only file to rank
        high-motion / high-scene-change candidate intervals for Shorts generation.
        """
        # Target a mix of 15s, 30s, and max 40s Shorts
        duration_buckets = (15.0, 30.0, 38.0)
        base_clip_len = min(40.0, max(15.0, video_duration / max(1, target_clips)))
        if video_duration <= 17.0:
            return [{"start_time": 0.0, "end_time": round(video_duration, 2), "activity_score": 1.0}]

        sample_count = max(16, min(60, int(video_duration / 3.0)))
        cap = cv2.VideoCapture(str(video_path))
        scores: List[Tuple[float, float]] = []
        prev_gray = None
        if cap.isOpened():
            try:
                step_t = video_duration / max(1, sample_count)
                for i in range(sample_count):
                    ts = min(max(0.0, (i + 0.5) * step_t), max(0.0, video_duration - 0.1))
                    cap.set(cv2.CAP_PROP_POS_MSEC, ts * 1000.0)
                    ok, frame = cap.read()
                    if not ok or frame is None:
                        continue
                    small = cv2.resize(frame, (160, 90))
                    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype("float32")
                    motion = float(np.mean(np.abs(gray - prev_gray))) if prev_gray is not None else float(np.std(gray) * 0.25)
                    prev_gray = gray
                    scores.append((ts, round(motion, 2)))
            finally:
                cap.release()

        if not scores:
            step = max(base_clip_len, video_duration / max(1, target_clips))
            windows: List[Dict[str, float]] = []
            for idx in range(target_clips):
                d_target = min(40.0, duration_buckets[idx % len(duration_buckets)], video_duration)
                st = min(max(0.0, idx * step), max(0.0, video_duration - d_target))
                en = min(video_duration, st + d_target)
                windows.append({"start_time": round(st, 2), "end_time": round(en, 2), "activity_score": 50.0})
            return windows

        # Build non-overlapping candidate windows around peak activity timestamps (15s, 30s, max 40s)
        ranked_pts = sorted(scores, key=lambda x: x[1], reverse=True)
        chosen: List[Dict[str, float]] = []
        want = max(target_clips * 2, 10)
        for ts, sc in ranked_pts:
            d_target = min(40.0, duration_buckets[len(chosen) % len(duration_buckets)], video_duration)
            st = max(0.0, min(ts - d_target * 0.35, max(0.0, video_duration - d_target)))
            en = min(video_duration, st + d_target)
            if any(not (en <= c["start_time"] + 2.0 or st >= c["end_time"] - 2.0) for c in chosen):
                continue
            chosen.append({"start_time": round(st, 2), "end_time": round(en, 2), "activity_score": sc})
            if len(chosen) >= want:
                break

        # Top up with evenly distributed windows if video had few distinct peaks
        if len(chosen) < target_clips:
            stride = max(4.0, (video_duration - base_clip_len) / max(1, target_clips - 1)) if video_duration > base_clip_len else 0.0
            for idx in range(target_clips):
                d_target = min(40.0, duration_buckets[idx % len(duration_buckets)], video_duration)
                st = round(min(idx * stride, max(0.0, video_duration - d_target)), 2)
                en = round(min(video_duration, st + d_target), 2)
                if not any(not (en <= c["start_time"] + 2.0 or st >= c["end_time"] - 2.0) for c in chosen):
                    chosen.append({"start_time": st, "end_time": en, "activity_score": 25.0})

        chosen.sort(key=lambda w: w["start_time"])
        return chosen

    def extract_audio(self, video_path: Path, audio_out_path: Path) -> Path:
        """Extract 16kHz mono WAV audio suitable for Whisper transcription."""
        audio_out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.ffmpeg_exe,
            "-y",
            "-i",
            str(video_path),
            "-vn",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-ac",
            "1",
            str(audio_out_path),
        ]
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0 or not audio_out_path.exists() or audio_out_path.stat().st_size < 1000:
            err_tail = (proc.stderr or "")[-600:]
            raise FFmpegProcessingError(
                "Failed to extract audio track from video. Ensure the video contains an audio stream.",
                detail=err_tail,
            )
        return audio_out_path

    def render_vertical_clip(
        self,
        source_video: Path,
        output_clip: Path,
        start_time: float,
        end_time: float,
        source_width: int,
        source_height: int,
        focus_x: float = 0.5,
        ass_subtitle_path: Optional[Path] = None,
        framing_mode: FramingMode = FramingMode.FIT_BLUR,
        hook_banner_png: Optional[Path] = None,
        show_voice_wave: bool = True,
        show_progress_bar: bool = True,
        polish_audio: bool = True,
        crf: int = 20,
        watermark_boxes: Optional[List[List[int]]] = None,
        split_left_x: float = 0.25,
        split_right_x: float = 0.75,
        micro_zoom: bool = True,
        include_bgm: bool = False,
        transition_style: str = "smooth_dissolve",
        music_preset: str = "trending_lofi",
        music_volume: float = 0.28,
        custom_music_path: Optional[Path] = None,
        has_audio: Optional[bool] = None,
        hook_duration: Optional[float] = None,
        allow_delogo: bool = True,
        use_sidechain: bool = True,
        _fallback_tier: int = 0,
    ) -> Path:
        """
        Render a polished 1080x1920 YouTube Short following viral editing rules:
        - AUTO/CENTER/LEFT/RIGHT/CUSTOM: full-height 9:16 speaker close-up.
        - SPLIT_STACK: top-bottom 2-speaker stack (left speaker top, right speaker bottom).
        - FIT_BLUR: 100% uncropped full screen over blurred backdrop + live voice waveform.
        - Smooth opening settle / transition + 5s micro-zoom + speech clarity + ducked trending slow BGM.
        """
        duration = max(1.0, end_time - start_time)
        output_clip.parent.mkdir(parents=True, exist_ok=True)
        temp_bgm: Optional[Path] = None
        src_has_audio = self.has_audio_stream(source_video) if has_audio is None else has_audio

        inputs: List[str] = [
            "-ss",
            f"{start_time:.3f}",
            "-t",
            f"{duration:.3f}",
            "-i",
            str(source_video.resolve()),
        ]
        next_idx = 1

        anull_idx: Optional[int] = None
        if not src_has_audio:
            inputs.extend(
                [
                    "-f",
                    "lavfi",
                    "-t",
                    f"{duration:.3f}",
                    "-i",
                    "anullsrc=channel_layout=stereo:sample_rate=48000",
                ]
            )
            anull_idx = next_idx
            next_idx += 1

        bar_idx: Optional[int] = None
        if show_progress_bar:
            inputs.extend(
                [
                    "-f",
                    "lavfi",
                    "-i",
                    f"color=c=0xA855F7:s=1080x8:r=30:d={duration:.3f}",
                ]
            )
            bar_idx = next_idx
            next_idx += 1

        hook_idx: Optional[int] = None
        if hook_banner_png is not None and hook_banner_png.exists():
            inputs.extend(
                ["-framerate", "30", "-loop", "1", "-t", f"{duration:.3f}", "-i", str(hook_banner_png.resolve())]
            )
            hook_idx = next_idx
            next_idx += 1

        bgm_idx: Optional[int] = None
        if include_bgm and music_preset != "none":
            try:
                from app.services.music_service import prepare_bgm_track

                temp_bgm = output_clip.with_name(f"{output_clip.stem}_bgm.wav")
                prepared = prepare_bgm_track(
                    ffmpeg_exe=self.ffmpeg_exe,
                    duration_sec=max(3.0, duration),
                    wav_out=temp_bgm,
                    preset=music_preset,
                    custom_music_path=custom_music_path,
                )
                if prepared is not None and prepared.exists():
                    inputs.extend(["-i", str(prepared.resolve())])
                    bgm_idx = next_idx
                    next_idx += 1
            except Exception as exc:
                logger.debug("Optional BGM synthesis skipped: %s", exc)
                temp_bgm = None

        filter_parts: List[str] = ["[0:v]fps=30,setpts=PTS-STARTPTS[vpts]"]

        src_v_label = "[vpts]"
        delogo_ops: List[str] = []
        if allow_delogo:
            valid_wm = [
                box for box in (watermark_boxes or [])
                if len(box) == 4 and box[0] >= 2 and box[1] >= 2 and box[2] >= 6 and box[3] >= 6
                and box[0] + box[2] <= source_width - 2 and box[1] + box[3] <= source_height - 2
            ]
            for bx, by, bw, bh in valid_wm:
                delogo_ops.append(f"delogo=x={bx}:y={by}:w={bw}:h={bh}")

            for px, py, pw, ph, pt0, pt1 in detect_timed_popup_banners(source_video, start_time, end_time):
                pt0_c = max(0.0, min(pt0, max(0.0, duration - 0.2)))
                pt1_c = min(duration, pt1)
                if (
                    px >= 2 and py >= 2 and pw >= 6 and ph >= 6
                    and px + pw <= source_width - 2 and py + ph <= source_height - 2
                    and pt1_c > pt0_c + 0.1
                ):
                    delogo_ops.append(
                        f"delogo=x={px}:y={py}:w={pw}:h={ph}:enable='between(t,{pt0_c:.2f},{pt1_c:.2f})'"
                    )

        if delogo_ops:
            filter_parts.append(f"{src_v_label}{','.join(delogo_ops)}[vclean]")
            src_v_label = "[vclean]"

        zoom_expr = "0"
        if micro_zoom and transition_style != "none":
            zoom_expr = "0.03*(1-cos(2*PI*t/5.0))+0.06*exp(-t*6.5)"
        elif micro_zoom:
            zoom_expr = "0.03*(1-cos(2*PI*t/5.0))"
        elif transition_style != "none":
            zoom_expr = "0.06*exp(-t*6.5)"

        if framing_mode == FramingMode.FIT_BLUR:
            # Trim 8% side edges & 3% top/bottom on 16:9 streams to remove live chat/counters and enlarge subjects
            src_ratio = source_width / max(1, source_height)
            if src_ratio >= 1.65 and source_width >= 640:
                stage_w = max(2, int(round(source_width * 0.84)) - (int(round(source_width * 0.84)) % 2))
                stage_h = max(2, int(round(source_height * 0.94)) - (int(round(source_height * 0.94)) % 2))
                max_sx = max(0, source_width - stage_w)
                sx = max(0, min(max_sx, int(round(focus_x * source_width - stage_w / 2.0))))
                sy = max(0, (source_height - stage_h) // 2)
                fg_crop_prefix = f"crop={stage_w}:{stage_h}:{sx}:{sy},"
            else:
                stage_w, stage_h = source_width, source_height
                fg_crop_prefix = ""

            fit_scale = min(1080.0 / max(1, stage_w), 1920.0 / max(1, stage_h))
            fg_w = max(2, int(round(stage_w * fit_scale)) - (int(round(stage_w * fit_scale)) % 2))
            fg_h = max(2, int(round(stage_h * fit_scale)) - (int(round(stage_h * fit_scale)) % 2))
            if zoom_expr != "0":
                fg_chain = (
                    f"[fg0]{fg_crop_prefix}scale=w=max({fg_w}\\,trunc({fg_w}*(1+{zoom_expr})/2)*2):"
                    f"h=max({fg_h}\\,trunc({fg_h}*(1+{zoom_expr})/2)*2):eval=frame:flags=bilinear,"
                    f"crop={fg_w}:{fg_h}:(iw-{fg_w})/2:(ih-{fg_h})/2,setsar=1[fg]"
                )
            else:
                fg_chain = f"[fg0]{fg_crop_prefix}scale={fg_w}:{fg_h}:flags=bilinear,setsar=1[fg]"

            # Blur at 1/4 resolution (270x480) then upscale for ~15x faster CPU rendering
            filter_parts.append(
                f"{src_v_label}split=2[bg0][fg0];"
                "[bg0]scale=270:480:force_original_aspect_ratio=increase:flags=fast_bilinear,crop=270:480,"
                "gblur=sigma=7,eq=brightness=-0.16:saturation=1.12,scale=1080:1920:flags=bilinear,setsar=1[bg];"
                f"{fg_chain};"
                "[bg][fg]overlay=(W-w)/2:(H-h)/2-20[vbase]"
            )
        elif framing_mode == FramingMode.SPLIT_STACK:
            panel_ratio = 1080.0 / 960.0
            half_w = max(2, (source_width // 2) - ((source_width // 2) % 2))
            panel_w = min(half_w, int(round(source_height * panel_ratio)))
            panel_w = max(2, panel_w - (panel_w % 2))
            panel_h = int(round(panel_w / panel_ratio))
            panel_h = max(2, panel_h - (panel_h % 2))
            if panel_h > source_height - (source_height % 2):
                panel_h = max(2, source_height - (source_height % 2))
                panel_w = max(2, int(round(panel_h * panel_ratio)) - (int(round(panel_h * panel_ratio)) % 2))
            max_px = max(0, source_width - panel_w)
            lx = max(0, min(max_px, int(round(split_left_x * source_width - panel_w / 2.0))))
            rx = max(0, min(max_px, int(round(split_right_x * source_width - panel_w / 2.0))))
            py = max(0, (source_height - panel_h) // 4)

            pulse_tail = (
                f"scale=w=max(1080\\,trunc(1080*(1+{zoom_expr})/2)*2):"
                f"h=max(1920\\,trunc(1920*(1+{zoom_expr})/2)*2):eval=frame:flags=bilinear,"
                "crop=1080:1920:(iw-1080)/2:(ih-1920)/2,setsar=1[vbase]"
                if zoom_expr != "0"
                else "setsar=1[vbase]"
            )
            filter_parts.append(
                f"{src_v_label}split=2[sl][sr];"
                f"[sl]crop={panel_w}:{panel_h}:{lx}:{py},scale=1080:960:flags=bilinear,setsar=1[ptop];"
                f"[sr]crop={panel_w}:{panel_h}:{rx}:{py},scale=1080:960:flags=bilinear,setsar=1[pbot];"
                f"[ptop][pbot]vstack=inputs=2,{pulse_tail}"
            )
        else:
            target_ratio = 9.0 / 16.0
            src_ratio = source_width / max(1, source_height)
            if src_ratio > target_ratio:
                crop_h = source_height - (source_height % 2)
                crop_w = int(round(crop_h * target_ratio))
                crop_w -= crop_w % 2
                max_x = max(0, source_width - crop_w)
                center_x = int(round(focus_x * source_width - crop_w / 2.0))
                crop_x = max(0, min(max_x, center_x))
                crop_y = 0
            else:
                crop_w = source_width - (source_width % 2)
                crop_h = int(round(crop_w / target_ratio))
                crop_h = min(source_height - (source_height % 2), crop_h - (crop_h % 2))
                crop_x = 0
                crop_y = max(0, (source_height - crop_h) // 2)

            if zoom_expr != "0":
                filter_parts.append(
                    f"{src_v_label}crop={crop_w}:{crop_h}:{crop_x}:{crop_y},"
                    f"scale=w=max(1080\\,trunc(1080*(1+{zoom_expr})/2)*2):"
                    f"h=max(1920\\,trunc(1920*(1+{zoom_expr})/2)*2):eval=frame:flags=bilinear,"
                    "crop=1080:1920:(iw-1080)/2:(ih-1920)/2,setsar=1[vbase]"
                )
            else:
                filter_parts.append(
                    f"{src_v_label}crop={crop_w}:{crop_h}:{crop_x}:{crop_y},"
                    "scale=1080:1920:flags=bilinear,setsar=1[vbase]"
                )

        cur_v = "[vbase]"

        # Live voice waveform visualizer in FIT_BLUR mode (sync audio PTS + 30fps first)
        if src_has_audio and show_voice_wave and framing_mode == FramingMode.FIT_BLUR:
            filter_parts.append(
                "[0:a]asetpts=PTS-STARTPTS,aresample=48000:async=1:first_pts=0,"
                "aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[awave][aenc];"
                "[awave]showwaves=s=880x64:mode=cline:colors=0xFACC15|0xA855F7:rate=30,format=rgba[waves];"
                f"{cur_v}[waves]overlay=(W-w)/2:1320[vwave]"
            )
            cur_v = "[vwave]"
            cur_a = "[aenc]"
            audio_already_normalized = True
        elif src_has_audio:
            cur_a = "[0:a]"
            audio_already_normalized = False
        else:
            cur_a = f"[{anull_idx}:a]"
            audio_already_normalized = False

        # Animated top progress bar
        if bar_idx is not None:
            filter_parts.append(
                f"{cur_v}[{bar_idx}:v]overlay=x=-1080+1080*t/{duration:.3f}:y=0[vbar]"
            )
            cur_v = "[vbar]"

        # Optional top hook banner (timed intro window on AUTO/SPLIT_STACK, full clip on FIT_BLUR)
        if hook_idx is not None:
            if hook_duration is not None and hook_duration > 0.2:
                hd = min(duration, hook_duration)
                filter_parts.append(
                    f"{cur_v}[{hook_idx}:v]overlay=0:0:enable='between(t,0,{hd:.2f})'[vhook]"
                )
            else:
                filter_parts.append(f"{cur_v}[{hook_idx}:v]overlay=0:0[vhook]")
            cur_v = "[vhook]"

        # Optional ASS word-by-word captions (start immediately with no black frame at t=0)
        cwd: Optional[str] = None
        if ass_subtitle_path is not None and ass_subtitle_path.exists():
            cwd = str(ass_subtitle_path.parent)
            filter_parts.append(f"{cur_v}ass={ass_subtitle_path.name}[vout]")
        else:
            filter_parts.append(f"{cur_v}null[vout]")

        # Broadcast voice clarity chain + optional mild background beat (with exact PTS lock)
        if not src_has_audio and bgm_idx is not None:
            bgm_vol = max(0.0, min(0.65, music_volume))
            fade_end_st = max(0.1, duration - 0.25)
            fade_d = min(0.25, duration * 0.2)
            silent_bgm_vol = min(0.55, max(0.28, bgm_vol + 0.10))
            filter_parts.append(f"{cur_a}anullsink")
            filter_parts.append(
                f"[{bgm_idx}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={silent_bgm_vol:.3f},afade=t=out:st={fade_end_st:.2f}:d={fade_d:.2f}[aout]"
            )
        else:
            base_a_norm = (
                cur_a
                if audio_already_normalized
                else f"{cur_a}asetpts=PTS-STARTPTS,aresample=48000:async=1:first_pts=0,aformat=sample_fmts=fltp:channel_layouts=stereo"
            )
            if src_has_audio and polish_audio:
                filter_parts.append(
                    f"{base_a_norm},"
                    "highpass=f=80,acompressor=threshold=-18dB:ratio=2.5:attack=10:release=120[aspeech]"
                )
            elif audio_already_normalized:
                filter_parts.append(f"{cur_a}acopy[aspeech]")
            else:
                filter_parts.append(f"{base_a_norm}[aspeech]")

            if bgm_idx is not None:
                bgm_vol = max(0.0, min(0.65, music_volume))
                # Since amix attenuates each input by 1/2, boost speech 1.8x (~0.90) and keep BGM soft (~0.07)
                simple_bgm = max(0.0, min(0.30, bgm_vol * 0.48))
                filter_parts.append(
                    "[aspeech]volume=1.80[aspeech_up];"
                    f"[{bgm_idx}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume={simple_bgm:.3f}[abgm];"
                    "[aspeech_up][abgm]amix=inputs=2:duration=first[aout]"
                )
            else:
                filter_parts.append("[aspeech]acopy[aout]")

        cmd = [
            self.ffmpeg_exe,
            "-y",
            *inputs,
            "-filter_complex",
            ";".join(filter_parts),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-r",
            "30",
            "-t",
            f"{duration:.3f}",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            str(crf),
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
            str(output_clip.resolve()),
        ]

        tmp_out = output_clip.with_name(f"{output_clip.stem}.tmp{output_clip.suffix}")
        cmd_with_tmp = [*cmd[:-1], str(tmp_out.resolve())]

        try:
            proc = subprocess.run(
                cmd_with_tmp,
                cwd=cwd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if proc.returncode != 0 or not tmp_out.exists() or tmp_out.stat().st_size < 5000:
                err_summary = _summarize_ffmpeg_error(proc.stderr or "")
                logger.error("FFmpeg clip render failed (tier=%d): %s", _fallback_tier, err_summary)
                err_low = (proc.stderr or "").lower()
                drop_ass = (
                    ass_subtitle_path is None
                    or "no such filter: 'ass'" in err_low
                    or "error initializing filter 'ass'" in err_low
                    or "filter not found" in err_low
                )

                tmp_out.unlink(missing_ok=True)
                if temp_bgm is not None:
                    temp_bgm.unlink(missing_ok=True)

                if _fallback_tier == 0:
                    logger.warning("Retrying vertical clip render with safe compatibility mode (tier 1).")
                    return self.render_vertical_clip(
                        source_video=source_video,
                        output_clip=output_clip,
                        start_time=start_time,
                        end_time=end_time,
                        source_width=source_width,
                        source_height=source_height,
                        focus_x=focus_x,
                        ass_subtitle_path=None if drop_ass else ass_subtitle_path,
                        framing_mode=framing_mode,
                        hook_banner_png=hook_banner_png,
                        show_voice_wave=False,
                        show_progress_bar=show_progress_bar,
                        polish_audio=False,
                        crf=crf,
                        watermark_boxes=[],
                        split_left_x=split_left_x,
                        split_right_x=split_right_x,
                        micro_zoom=False,
                        include_bgm=include_bgm,
                        transition_style="none",
                        music_preset=music_preset,
                        music_volume=music_volume,
                        custom_music_path=custom_music_path,
                        has_audio=src_has_audio,
                        hook_duration=hook_duration,
                        allow_delogo=False,
                        use_sidechain=False,
                        _fallback_tier=1,
                    )

                if _fallback_tier == 1:
                    logger.warning("Retrying vertical clip render with minimal audio-preserving fallback (tier 2).")
                    return self.render_vertical_clip(
                        source_video=source_video,
                        output_clip=output_clip,
                        start_time=start_time,
                        end_time=end_time,
                        source_width=source_width,
                        source_height=source_height,
                        focus_x=focus_x,
                        ass_subtitle_path=None,
                        framing_mode=framing_mode,
                        hook_banner_png=None,
                        show_voice_wave=False,
                        show_progress_bar=False,
                        polish_audio=False,
                        crf=crf,
                        watermark_boxes=[],
                        split_left_x=split_left_x,
                        split_right_x=split_right_x,
                        micro_zoom=False,
                        include_bgm=False,
                        transition_style="none",
                        music_preset="none",
                        music_volume=0.0,
                        custom_music_path=None,
                        has_audio=src_has_audio,
                        allow_delogo=False,
                        use_sidechain=False,
                        _fallback_tier=2,
                    )

                if _fallback_tier == 2 and src_has_audio:
                    logger.warning("Clip source audio failed; retrying with silent audio track (tier 3).")
                    return self.render_vertical_clip(
                        source_video=source_video,
                        output_clip=output_clip,
                        start_time=start_time,
                        end_time=end_time,
                        source_width=source_width,
                        source_height=source_height,
                        focus_x=focus_x,
                        ass_subtitle_path=None,
                        framing_mode=framing_mode,
                        hook_banner_png=None,
                        show_voice_wave=False,
                        show_progress_bar=False,
                        polish_audio=False,
                        crf=crf,
                        watermark_boxes=[],
                        split_left_x=split_left_x,
                        split_right_x=split_right_x,
                        micro_zoom=False,
                        include_bgm=False,
                        transition_style="none",
                        music_preset="none",
                        music_volume=0.0,
                        custom_music_path=None,
                        has_audio=False,
                        allow_delogo=False,
                        use_sidechain=False,
                        _fallback_tier=3,
                    )

                raise VideoExportError(
                    "FFmpeg failed while rendering the vertical clip.",
                    detail=err_summary,
                )
            os.replace(tmp_out, output_clip)
            return output_clip
        finally:
            tmp_out.unlink(missing_ok=True)
            if temp_bgm is not None:
                temp_bgm.unlink(missing_ok=True)
