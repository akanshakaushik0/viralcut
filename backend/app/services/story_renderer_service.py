from __future__ import annotations

import json
import logging
import math
import subprocess
import threading
import uuid
import wave
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.core.config import Settings, get_settings
from app.core.exceptions import ProjectNotFoundError, VideoExportError, ViralCutError
from app.core.security import safe_resolve_child
from app.models.schemas import (
    CaptionStyle,
    CreateStoryRequest,
    StoryProjectRecord,
    StoryScene,
    TranscriptSegment,
    UpdateStoryRequest,
    WordTimestamp,
    utc_now_iso,
)
from app.services.ai_analyzer import get_ai_provider
from app.services.ffmpeg_service import resolve_ffmpeg_executable
from app.services.subtitle_service import SubtitleService
from app.services.tts_service import TTSService

logger = logging.getLogger(__name__)
_STORY_LOCK = threading.Lock()

MOOD_PALETTES: Dict[str, Tuple[Tuple[int, int, int], Tuple[int, int, int], Tuple[int, int, int]]] = {
    "cyber_purple": ((14, 10, 34), (44, 18, 88), (168, 85, 247)),
    "warm_sunset": ((32, 14, 28), (104, 42, 46), (251, 146, 60)),
    "noir_dark": ((8, 12, 22), (22, 34, 58), (59, 130, 246)),
    "emerald_tech": ((8, 26, 28), (16, 68, 62), (16, 185, 129)),
    "golden_dawn": ((26, 20, 12), (82, 54, 20), (250, 204, 21)),
}

STYLE_COLORS: Dict[str, Dict[str, Tuple[int, int, int]]] = {
    "3d_avatar": {
        "skin": (228, 182, 148),
        "skin_shadow": (196, 145, 112),
        "hair": (28, 26, 38),
        "outfit": (88, 56, 198),
        "outfit_dark": (58, 36, 142),
        "eye": (36, 46, 72),
    },
    "anime_hero": {
        "skin": (244, 208, 182),
        "skin_shadow": (214, 170, 142),
        "hair": (32, 64, 158),
        "outfit": (28, 36, 68),
        "outfit_dark": (16, 22, 44),
        "eye": (59, 130, 246),
    },
    "cyber_creator": {
        "skin": (218, 170, 136),
        "skin_shadow": (184, 134, 102),
        "hair": (18, 20, 30),
        "outfit": (24, 34, 62),
        "outfit_dark": (14, 20, 40),
        "eye": (168, 85, 247),
    },
    "minimal_narrator": {
        "skin": (235, 196, 168),
        "skin_shadow": (205, 162, 134),
        "hair": (46, 38, 34),
        "outfit": (44, 52, 74),
        "outfit_dark": (28, 34, 50),
        "eye": (30, 41, 59),
    },
}


@lru_cache(maxsize=16)
def _get_ui_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Load Unicode-capable bold font supporting both Devanagari Hindi and English."""
    candidates = [
        r"C:\Windows\Fonts\NirmalaB.ttf",
        r"C:\Windows\Fonts\Nirmala.ttc",
        r"C:\Windows\Fonts\seguisb.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _draw_unicode_pill(
    frame_bgr: np.ndarray,
    text: str,
    x: int,
    y: int,
    font_size: int,
    accent_rgb: Tuple[int, int, int],
    center_x: bool = False,
) -> np.ndarray:
    """Draw crisp anti-aliased Hindi/English text inside a frosted dark pill via Pillow."""
    font = _get_ui_font(font_size)
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb).convert("RGBA")
    overlay = Image.new("RGBA", pil_img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad_x, pad_y = int(font_size * 0.75), int(font_size * 0.42)
    box_w = tw + pad_x * 2
    box_h = th + pad_y * 2

    bx = (x - box_w // 2) if center_x else x
    bx = max(12, min(pil_img.width - box_w - 12, bx))
    by = max(12, min(pil_img.height - box_h - 12, y))

    draw.rounded_rectangle(
        (bx, by, bx + box_w, by + box_h),
        radius=max(10, box_h // 3),
        fill=(10, 12, 22, 205),
        outline=(*accent_rgb, 210),
        width=2,
    )
    draw.text((bx + pad_x, by + pad_y - bbox[1]), text, font=font, fill=(244, 247, 255, 255))
    out_rgb = Image.alpha_composite(pil_img, overlay).convert("RGB")
    return cv2.cvtColor(np.array(out_rgb), cv2.COLOR_RGB2BGR)


def _infer_environment(scene: StoryScene) -> str:
    if scene.environment and scene.environment != "auto":
        return scene.environment
    blob = f"{scene.scene_title} {scene.visual_description} {scene.narration}".lower()
    if any(k in blob for k in ("laptop", "coding", "night", "raat", "desk", "screen")):
        return "night_desk"
    if any(k in blob for k in ("gaon", "village", "kisan", "farm", "fasal", "crop", "morning", "sunrise")):
        return "village_sunrise"
    if any(k in blob for k in ("city", "shehar", "skyline", "building", "office")):
        return "city_skyline"
    if any(k in blob for k in ("viral", "stage", "safal", "success", "celebrat", "launch", "crowd")):
        return "stage_spotlight"
    if any(k in blob for k in ("ai", "tech", "chart", "app", "startup", "assistant")):
        return "tech_lab"
    if any(k in blob for k in ("rain", "storm", "struggle", "fail", "dark", "haar")):
        return "stormy_road"
    return "tech_lab"


def _infer_pose(scene: StoryScene) -> str:
    if scene.pose and scene.pose != "auto":
        return scene.pose
    blob = f"{scene.scene_title} {scene.visual_description} {scene.narration}".lower()
    if any(k in blob for k in ("laptop", "coding", "typing", "prototype")):
        return "typing_laptop"
    if any(k in blob for k in ("viral", "safal", "success", "celebrat", "win", "happy")):
        return "celebrating"
    if any(k in blob for k in ("walk", "safar", "journey", "road", "chal")):
        return "walking_forward"
    if any(k in blob for k in ("think", "soch", "problem", "doubt")):
        return "thinking_chin"
    if any(k in blob for k in ("chart", "growth", "present", "app", "data")):
        return "presenting_chart"
    return "talking_gesture"


def _compute_audio_envelope(wav_path: Path, fps: int, frame_count: int) -> List[float]:
    """Compute smoothed normalized [0..1] speech energy per video frame for lip-sync."""
    with wave.open(str(wav_path), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    if len(samples) == 0 or frame_count <= 0:
        return [0.0] * max(1, frame_count)

    chunk_size = max(1, len(samples) // frame_count)
    raw_rms: List[float] = []
    for i in range(frame_count):
        seg = samples[i * chunk_size : (i + 1) * chunk_size]
        raw_rms.append(float(np.sqrt(np.mean(seg * seg))) if len(seg) else 0.0)

    peak = max(max(raw_rms, default=0.1), 0.04)
    smoothed: List[float] = []
    prev = 0.0
    for val in raw_rms:
        norm = min(1.0, (val / peak) * 1.45)
        ema = 0.42 * prev + 0.58 * norm
        prev = ema
        smoothed.append(round(ema, 3))
    return smoothed


def _synthesize_ambient_music(duration_sec: float, wav_out: Path) -> Path:
    """Create a gentle, copyright-free ambient synth pad WAV bed."""
    sr = 24000
    n_samples = max(sr, int(duration_sec * sr))
    t = np.linspace(0, duration_sec, n_samples, endpoint=False, dtype=np.float32)

    chord_freqs = (220.0, 261.63, 329.63, 392.0)
    pad = np.zeros_like(t)
    for idx, freq in enumerate(chord_freqs):
        lfo = 0.5 + 0.5 * np.sin(2 * np.pi * (0.12 + idx * 0.03) * t)
        pad += 0.22 * lfo * np.sin(2 * np.pi * freq * t)

    fade_len = min(int(1.2 * sr), n_samples // 4)
    if fade_len > 0:
        pad[:fade_len] *= np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        pad[-fade_len:] *= np.linspace(1.0, 0.0, fade_len, dtype=np.float32)

    pcm = np.clip(pad * 32767.0 * 0.18, -32767, 32767).astype(np.int16)
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_out), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return wav_out


def _make_gradient_backdrop(w: int, h: int, top_rgb, bottom_rgb, accent_rgb) -> Image.Image:
    y_ratio = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None, None]
    top_arr = np.array(top_rgb, dtype=np.float32)[None, None, :]
    bot_arr = np.array(bottom_rgb, dtype=np.float32)[None, None, :]
    grad = np.clip(top_arr * (1.0 - y_ratio) + bot_arr * y_ratio, 0, 255).astype(np.uint8)
    grad = np.broadcast_to(grad, (h, w, 3)).copy()

    img = Image.fromarray(grad).convert("RGBA")
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(glow)
    cx, cy = w // 2, int(h * 0.42)
    r = int(min(w, h) * 0.48)
    draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(*accent_rgb, 70))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(24, w // 16)))
    return Image.alpha_composite(img, glow).convert("RGB")


def _draw_animated_environment(
    frame: np.ndarray,
    env: str,
    t: float,
    prog: float,
    accent_rgb: Tuple[int, int, int],
    energy: float,
) -> np.ndarray:
    """Render animated parallax scenery elements behind & around the character."""
    h, w, _ = frame.shape
    accent_bgr = accent_rgb[::-1]
    scale = min(w, h) / 720.0

    if env == "night_desk":
        # Window with twinkling stars & crescent moon
        win_x1, win_y1 = int(w * 0.08), int(h * 0.11)
        win_x2, win_y2 = int(w * 0.92), int(h * 0.44)
        cv2.rectangle(frame, (win_x1, win_y1), (win_x2, win_y2), (16, 20, 42), -1)
        cv2.rectangle(frame, (win_x1, win_y1), (win_x2, win_y2), (55, 65, 110), 3)
        for s_i in range(18):
            sx = win_x1 + int(((s_i * 89 + 23) % 100) / 100.0 * (win_x2 - win_x1))
            sy = win_y1 + int(((s_i * 53 + 11) % 85) / 100.0 * (win_y2 - win_y1))
            twinkle = 1 + int(1.5 * (0.5 + 0.5 * math.sin(t * 3.5 + s_i)))
            cv2.circle(frame, (sx, sy), twinkle, (235, 240, 255), -1, cv2.LINE_AA)
        # Moon
        mx, my = int(w * 0.78), int(h * 0.20)
        cv2.circle(frame, (mx, my), int(26 * scale), (245, 235, 185), -1, cv2.LINE_AA)
        cv2.circle(frame, (mx + int(10 * scale), my - int(6 * scale)), int(22 * scale), (16, 20, 42), -1, cv2.LINE_AA)
        # Desk horizon
        cv2.rectangle(frame, (0, int(h * 0.62)), (w, h), (18, 16, 28), -1)
        cv2.line(frame, (0, int(h * 0.62)), (w, int(h * 0.62)), accent_bgr, 2)

    elif env == "village_sunrise":
        # Rising sun & animated rays
        sun_x = int(w * 0.5)
        sun_y = int(h * (0.42 - 0.08 * prog))
        cv2.circle(frame, (sun_x, sun_y), int(64 * scale), (120, 215, 255), -1, cv2.LINE_AA)
        cv2.circle(frame, (sun_x, sun_y), int(92 * scale), (85, 175, 245), 2, cv2.LINE_AA)
        # Drifting clouds
        for c_i in range(3):
            cx_c = int((w * (0.2 + c_i * 0.35) + t * (16 + c_i * 6)) % (w + 160)) - 80
            cy_c = int(h * (0.15 + c_i * 0.05))
            cv2.ellipse(frame, (cx_c, cy_c), (int(55 * scale), int(22 * scale)), 0, 0, 360, (220, 210, 235), -1, cv2.LINE_AA)
            cv2.ellipse(frame, (cx_c + int(28 * scale), cy_c - int(8 * scale)), (int(42 * scale), int(20 * scale)), 0, 0, 360, (230, 220, 245), -1, cv2.LINE_AA)
        # Parallax rolling hills & swaying green fields
        pts_back = np.array([
            [0, int(h * 0.65)],
            [int(w * 0.28), int(h * 0.53)],
            [int(w * 0.62), int(h * 0.59)],
            [w, int(h * 0.51)],
            [w, h],
            [0, h],
        ])
        cv2.fillPoly(frame, [pts_back], (28, 74, 52))
        pts_front = np.array([
            [0, int(h * 0.68)],
            [int(w * 0.4), int(h * 0.63)],
            [w, int(h * 0.69)],
            [w, h],
            [0, h],
        ])
        cv2.fillPoly(frame, [pts_front], (34, 98, 62))
        # Swaying crop stalks
        for g_i in range(14):
            gx = int((g_i + 0.5) * w / 14.0)
            sway = int(math.sin(t * 2.8 + g_i * 0.6) * 8 * scale)
            cv2.line(frame, (gx, int(h * 0.72)), (gx + sway, int(h * 0.64)), (72, 185, 110), 3, cv2.LINE_AA)

    elif env == "city_skyline":
        # Animated city buildings with glowing windows + moving traffic light streaks
        shift = int(prog * 40 * scale)
        buildings = [
            (0.02, 0.14, 0.34), (0.15, 0.28, 0.25), (0.27, 0.42, 0.30),
            (0.41, 0.56, 0.22), (0.55, 0.72, 0.28), (0.71, 0.86, 0.24), (0.85, 1.0, 0.32),
        ]
        for b_idx, (x1r, x2r, top_r) in enumerate(buildings):
            bx1 = int(x1r * w) - shift // 3
            bx2 = int(x2r * w) - shift // 3
            by1 = int(top_r * h)
            cv2.rectangle(frame, (bx1, by1), (bx2, int(h * 0.70)), (18, 22, 40), -1)
            cv2.rectangle(frame, (bx1, by1), (bx2, int(h * 0.70)), (40, 48, 84), 2)
            # Twinkling office windows
            for wy in range(by1 + 18, int(h * 0.64), int(26 * scale)):
                for wx in range(bx1 + 12, bx2 - 12, int(22 * scale)):
                    lit = ((wx + wy + int(t * 1.2) + b_idx) % 5) != 0
                    if lit:
                        cv2.rectangle(frame, (wx, wy), (wx + int(10 * scale), wy + int(12 * scale)), (140, 210, 255), -1)
        # Moving light streaks on street
        for l_i in range(4):
            lx = int((t * (180 + l_i * 55) + l_i * 200) % (w + 120)) - 60
            ly = int(h * (0.71 + l_i * 0.025))
            cv2.line(frame, (lx, ly), (lx + int(55 * scale), ly), accent_bgr, 3, cv2.LINE_AA)

    elif env == "stage_spotlight":
        # Sweeping volumetric spotlights & rising golden confetti
        overlay = frame.copy()
        for side in (-1, 1):
            sweep = math.sin(t * 1.8 + side) * 0.14
            top_pt = (int(w * (0.5 + side * 0.38)), 0)
            b1 = (int(w * (0.35 + sweep)), int(h * 0.78))
            b2 = (int(w * (0.65 + sweep)), int(h * 0.78))
            cv2.fillPoly(overlay, [np.array([top_pt, b1, b2])], accent_bgr)
        cv2.addWeighted(overlay, 0.18, frame, 0.82, 0, frame)
        # Rising confetti / celebration sparks
        for c_i in range(20):
            cx_p = int((c_i * 97 + math.sin(t * 2 + c_i) * 35) % w)
            cy_p = int((h - (t * (90 + (c_i % 4) * 30) + c_i * 55)) % h)
            col = (80, 220, 255) if c_i % 2 == 0 else accent_bgr
            cv2.circle(frame, (cx_p, cy_p), 4 + (c_i % 3), col, -1, cv2.LINE_AA)

    elif env == "stormy_road":
        # Rain streaks & perspective highway lines
        for r_i in range(28):
            rx = int((r_i * 73 - t * 120) % w)
            ry = int((r_i * 113 + t * 520) % h)
            cv2.line(frame, (rx, ry), (rx - int(10 * scale), ry + int(24 * scale)), (140, 170, 220), 2, cv2.LINE_AA)
        # Ground road
        cv2.fillPoly(
            frame,
            [np.array([[int(w * 0.2), h], [int(w * 0.44), int(h * 0.62)], [int(w * 0.56), int(h * 0.62)], [int(w * 0.8), h]])],
            (26, 30, 44),
        )
        for d_i in range(5):
            dy = int(h * 0.64 + (((d_i * 0.2 + t * 0.7) % 1.0) * h * 0.36))
            cv2.line(frame, (w // 2, dy), (w // 2, min(h, dy + int(18 * scale))), (230, 210, 110), 4)

    else:
        # tech_lab: floating holographic grid, orbiting nodes & equalizer bars
        for g_y in range(int(h * 0.58), h, int(42 * scale)):
            cv2.line(frame, (0, g_y), (w, g_y), (35, 32, 68), 1)
        for n_i in range(8):
            nx = int((w * 0.12 + n_i * w * 0.11 + math.sin(t + n_i) * 18) % w)
            ny = int(h * 0.20 + math.cos(t * 1.4 + n_i) * 28 * scale)
            cv2.circle(frame, (nx, ny), int((5 + energy * 4) * scale), accent_bgr, -1, cv2.LINE_AA)
            if n_i > 0:
                px = int((w * 0.12 + (n_i - 1) * w * 0.11 + math.sin(t + n_i - 1) * 18) % w)
                py = int(h * 0.20 + math.cos(t * 1.4 + n_i - 1) * 28 * scale)
                cv2.line(frame, (px, py), (nx, ny), (75, 65, 130), 1, cv2.LINE_AA)

    return frame


def _draw_foreground_props(
    frame: np.ndarray,
    pose: str,
    t: float,
    prog: float,
    accent_rgb: Tuple[int, int, int],
    energy: float,
) -> np.ndarray:
    """Draw animated scene props (glowing laptop, rising chart, idea bulb) interacting with character."""
    h, w, _ = frame.shape
    scale = min(w, h) / 720.0
    accent_bgr = accent_rgb[::-1]

    if pose == "typing_laptop":
        # Sleek open laptop in front of character casting animated glow
        lx1, ly1 = int(w * 0.32), int(h * 0.56)
        lx2, ly2 = int(w * 0.68), int(h * 0.70)
        cv2.rectangle(frame, (lx1, ly1), (lx2, ly2), (32, 38, 62), -1)
        cv2.rectangle(frame, (lx1, ly1), (lx2, ly2), accent_bgr, 3)
        # Animated scrolling code lines on screen back/glow
        for c_i in range(4):
            bar_w = int((0.4 + 0.45 * abs(math.sin(t * 3.0 + c_i))) * (lx2 - lx1 - 30))
            by = ly1 + int((22 + c_i * 18) * scale)
            if by < ly2 - 12:
                cv2.line(frame, (lx1 + 16, by), (lx1 + 16 + bar_w, by), (110, 235, 255), 3)

    elif pose == "presenting_chart":
        # Floating holographic analytics card neatly in upper-right corner so centered face stays unobstructed
        cx1, cy1 = int(w * 0.68), int(h * 0.13)
        cx2, cy2 = int(w * 0.96), int(h * 0.31)
        cv2.rectangle(frame, (cx1, cy1), (cx2, cy2), (16, 20, 38), -1)
        cv2.rectangle(frame, (cx1, cy1), (cx2, cy2), accent_bgr, 2)
        for b_i in range(4):
            bx = cx1 + int((14 + b_i * 34) * scale)
            grow = min(1.0, prog * 1.4 + 0.2 * b_i)
            bh = int((18 + b_i * 18) * grow * scale)
            cv2.rectangle(frame, (bx, cy2 - 12 - bh), (bx + int(18 * scale), cy2 - 12), accent_bgr, -1)

    elif pose == "thinking_chin":
        # Floating animated idea lightbulb above right shoulder
        bx, by = int(w * 0.74), int(h * 0.24 + math.sin(t * 3.0) * 8 * scale)
        glow_r = int((26 + energy * 10) * scale)
        cv2.circle(frame, (bx, by), glow_r, (90, 225, 255), 2, cv2.LINE_AA)
        cv2.circle(frame, (bx, by), int(16 * scale), (95, 225, 255), -1, cv2.LINE_AA)

    return frame


def _draw_animated_character(
    frame_bgr: np.ndarray,
    t: float,
    prog: float,
    energy: float,
    emotion: str,
    pose: str,
    char_style: str,
    char_name: str,
    accent_rgb: Tuple[int, int, int],
    has_companion: bool = False,
    portrait_img: Optional[np.ndarray] = None,
) -> np.ndarray:
    h, w, _ = frame_bgr.shape
    scale = min(w, h) / 720.0

    # Always keep character face dead-center for clear framing
    cx = w // 2
    stride_bob = abs(math.sin(t * 5.2)) * 8.0 if pose == "walking_forward" else 0.0
    bob_y = int(round((math.sin(t * 2.4) * 4.0 + energy * math.sin(t * 14.0) * 3.5 - stride_bob) * scale))
    cy = int(h * 0.42) + bob_y

    # Optional listening companion character silhouette when crowd/people are mentioned
    if has_companion and portrait_img is None:
        comp_x = int(w * 0.80)
        comp_y = int(h * 0.49 + math.sin(t * 2.0 + 1.2) * 3 * scale)
        cv2.ellipse(frame_bgr, (comp_x, comp_y + int(115 * scale)), (int(80 * scale), int(90 * scale)), 0, 180, 360, (34, 42, 68), -1, cv2.LINE_AA)
        cv2.circle(frame_bgr, (comp_x, comp_y), int(48 * scale), (170, 134, 108), -1, cv2.LINE_AA)
        cv2.ellipse(frame_bgr, (comp_x, comp_y - int(22 * scale)), (int(50 * scale), int(28 * scale)), 0, 180, 360, (24, 24, 34), -1, cv2.LINE_AA)

    if portrait_img is not None:
        radius = int(168 * scale)
        pulse = int(energy * 18 * scale)
        accent_bgr = accent_rgb[::-1]
        cv2.circle(frame_bgr, (cx, cy), radius + 12 + pulse, accent_bgr, 4, cv2.LINE_AA)
        cv2.circle(frame_bgr, (cx, cy), radius + 24 + pulse * 2, accent_bgr, 1, cv2.LINE_AA)

        zoom_factor = 1.0 + 0.03 * math.sin(t * 1.8) + 0.025 * energy
        crop_size = int(radius * 2 * zoom_factor)
        resized = cv2.resize(portrait_img, (crop_size, crop_size), interpolation=cv2.INTER_LINEAR)
        x0 = (crop_size - radius * 2) // 2
        y0 = (crop_size - radius * 2) // 2
        cropped = resized[y0 : y0 + radius * 2, x0 : x0 + radius * 2]

        mask = np.zeros((radius * 2, radius * 2), dtype=np.uint8)
        cv2.circle(mask, (radius, radius), radius, 255, -1, cv2.LINE_AA)
        y1, y2 = max(0, cy - radius), min(h, cy + radius)
        x1, x2 = max(0, cx - radius), min(w, cx + radius)
        roi = frame_bgr[y1:y2, x1:x2]
        sub_crop = cropped[: y2 - y1, : x2 - x1]
        sub_mask = mask[: y2 - y1, : x2 - x1] > 0
        roi[sub_mask] = sub_crop[sub_mask]
    else:
        palette = STYLE_COLORS.get(char_style, STYLE_COLORS["3d_avatar"])
        skin = palette["skin"][::-1]
        skin_sh = palette["skin_shadow"][::-1]
        hair = palette["hair"][::-1]
        outfit = palette["outfit"][::-1]
        outfit_dark = palette["outfit_dark"][::-1]
        eye_col = palette["eye"][::-1]
        accent_bgr = accent_rgb[::-1]

        # Speaking energy aura
        aura_r = int((175 + energy * 18) * scale)
        cv2.circle(frame_bgr, (cx, cy), aura_r, accent_bgr, 2, cv2.LINE_AA)

        # Torso & jacket
        sh_w = int(145 * scale)
        sh_h = int(165 * scale)
        torso_top = cy + int(95 * scale)
        cv2.ellipse(frame_bgr, (cx, torso_top + int(95 * scale)), (sh_w, sh_h), 0, 180, 360, outfit, -1, cv2.LINE_AA)
        cv2.rectangle(frame_bgr, (cx - int(115 * scale), torso_top + int(70 * scale)), (cx + int(115 * scale), cy + int(275 * scale)), outfit, -1)

        # Articulated Moving Arms & Hands per Pose
        arm_thick = max(8, int(24 * scale))
        l_shoulder = (cx - int(110 * scale), cy + int(135 * scale))
        r_shoulder = (cx + int(110 * scale), cy + int(135 * scale))

        if pose == "celebrating":
            wave_l = int(math.sin(t * 7.0) * 20 * scale)
            wave_r = int(math.cos(t * 7.0) * 20 * scale)
            l_elbow = (cx - int(155 * scale), cy + int(65 * scale))
            l_hand = (cx - int(140 * scale), cy - int(30 * scale) + wave_l)
            r_elbow = (cx + int(155 * scale), cy + int(65 * scale))
            r_hand = (cx + int(140 * scale), cy - int(30 * scale) + wave_r)
        elif pose == "typing_laptop":
            tap_l = int(math.sin(t * 16.0) * 6 * scale)
            tap_r = int(math.cos(t * 16.0) * 6 * scale)
            l_elbow = (cx - int(138 * scale), cy + int(205 * scale))
            l_hand = (cx - int(55 * scale), cy + int(235 * scale) + tap_l)
            r_elbow = (cx + int(138 * scale), cy + int(205 * scale))
            r_hand = (cx + int(55 * scale), cy + int(235 * scale) + tap_r)
        elif pose == "walking_forward":
            swing = int(math.sin(t * 5.2) * 32 * scale)
            l_elbow = (cx - int(132 * scale), cy + int(205 * scale) + swing)
            l_hand = (cx - int(118 * scale), cy + int(268 * scale) + swing)
            r_elbow = (cx + int(132 * scale), cy + int(205 * scale) - swing)
            r_hand = (cx + int(118 * scale), cy + int(268 * scale) - swing)
        elif pose == "thinking_chin":
            l_elbow = (cx - int(125 * scale), cy + int(205 * scale))
            l_hand = (cx - int(45 * scale), cy + int(245 * scale))
            r_elbow = (cx + int(142 * scale), cy + int(175 * scale))
            r_hand = (cx + int(28 * scale), cy + int(72 * scale))
        elif pose == "presenting_chart":
            gest = int(math.sin(t * 4.0) * 14 * scale)
            l_elbow = (cx - int(125 * scale), cy + int(210 * scale))
            l_hand = (cx - int(95 * scale), cy + int(265 * scale))
            r_elbow = (cx + int(145 * scale), cy + int(140 * scale))
            r_hand = (cx + int(215 * scale), cy + int(65 * scale) + gest)
        else:
            # talking_gesture: natural speaking hand gestures synced to voice energy
            gest_l = int(math.sin(t * 4.8) * (12 + energy * 24) * scale)
            gest_r = int(math.cos(t * 4.4) * (12 + energy * 24) * scale)
            l_elbow = (cx - int(140 * scale), cy + int(195 * scale))
            l_hand = (cx - int(85 * scale), cy + int(150 * scale) + gest_l)
            r_elbow = (cx + int(140 * scale), cy + int(195 * scale))
            r_hand = (cx + int(85 * scale), cy + int(150 * scale) + gest_r)

        for sh, el, hd in ((l_shoulder, l_elbow, l_hand), (r_shoulder, r_elbow, r_hand)):
            cv2.line(frame_bgr, sh, el, outfit_dark, arm_thick, cv2.LINE_AA)
            cv2.line(frame_bgr, el, hd, outfit, arm_thick - 2, cv2.LINE_AA)
            cv2.circle(frame_bgr, hd, int(15 * scale), skin, -1, cv2.LINE_AA)

        # Collar accent
        cv2.line(frame_bgr, (cx - int(34 * scale), cy + int(102 * scale)), (cx, cy + int(152 * scale)), accent_bgr, max(2, int(4 * scale)), cv2.LINE_AA)
        cv2.line(frame_bgr, (cx + int(34 * scale), cy + int(102 * scale)), (cx, cy + int(152 * scale)), accent_bgr, max(2, int(4 * scale)), cv2.LINE_AA)

        # Neck
        cv2.rectangle(frame_bgr, (cx - int(24 * scale), cy + int(62 * scale)), (cx + int(24 * scale), cy + int(112 * scale)), skin_sh, -1)

        # Head & hair
        cv2.circle(frame_bgr, (cx, cy - int(18 * scale)), int(106 * scale), hair, -1, cv2.LINE_AA)
        for sign in (-1, 1):
            cv2.ellipse(frame_bgr, (cx + sign * int(88 * scale), cy + int(6 * scale)), (int(15 * scale), int(24 * scale)), 0, 0, 360, skin_sh, -1, cv2.LINE_AA)
        cv2.ellipse(frame_bgr, (cx, cy), (int(88 * scale), int(104 * scale)), 0, 0, 360, skin, -1, cv2.LINE_AA)
        cv2.ellipse(frame_bgr, (cx, cy - int(62 * scale)), (int(90 * scale), int(54 * scale)), -8, 180, 360, hair, -1, cv2.LINE_AA)

        if char_style == "cyber_creator":
            cv2.ellipse(frame_bgr, (cx, cy - int(10 * scale)), (int(100 * scale), int(110 * scale)), 0, 195, 345, accent_bgr, max(3, int(6 * scale)), cv2.LINE_AA)

        # Blinking eyes + eyebrows
        blink_phase = t % 3.2
        is_blinking = 2.95 <= blink_phase <= 3.10
        eye_y = cy - int(14 * scale)
        eye_dx = int(34 * scale)

        for sign in (-1, 1):
            ex = cx + sign * eye_dx
            if is_blinking:
                cv2.line(frame_bgr, (ex - int(14 * scale), eye_y), (ex + int(14 * scale), eye_y), (30, 30, 40), max(2, int(4 * scale)), cv2.LINE_AA)
            else:
                cv2.ellipse(frame_bgr, (ex, eye_y), (int(15 * scale), int(12 * scale)), 0, 0, 360, (250, 250, 255), -1, cv2.LINE_AA)
                gaze_x = int(math.sin(t * 0.9) * 3 * scale)
                cv2.circle(frame_bgr, (ex + gaze_x, eye_y), int(7 * scale), eye_col, -1, cv2.LINE_AA)
                cv2.circle(frame_bgr, (ex + gaze_x - int(2 * scale), eye_y - int(2 * scale)), int(3 * scale), (255, 255, 255), -1, cv2.LINE_AA)

            brow_y = eye_y - int(22 * scale)
            tilt = 0
            if emotion in {"determined", "serious"}:
                tilt = int(5 * scale) * (-sign)
            elif emotion in {"surprised", "excited", "happy"}:
                brow_y -= int(5 * scale)
                tilt = int(4 * scale) * sign
            cv2.line(frame_bgr, (ex - int(15 * scale), brow_y - tilt), (ex + int(15 * scale), brow_y + tilt), hair, max(2, int(4 * scale)), cv2.LINE_AA)

        # Nose
        cv2.line(frame_bgr, (cx, cy - int(4 * scale)), (cx - int(4 * scale), cy + int(20 * scale)), skin_sh, max(2, int(3 * scale)), cv2.LINE_AA)

        # Lip-synced mouth
        mouth_y = cy + int(48 * scale)
        mouth_w = int((22 + energy * 9) * scale)
        mouth_open_h = int((3 + energy * 16) * scale)
        if energy > 0.12:
            cv2.ellipse(frame_bgr, (cx, mouth_y), (mouth_w, max(4, mouth_open_h)), 0, 0, 360, (48, 28, 42), -1, cv2.LINE_AA)
            if mouth_open_h > int(8 * scale):
                cv2.ellipse(frame_bgr, (cx, mouth_y - int(mouth_open_h * 0.45)), (int(mouth_w * 0.65), max(2, int(3 * scale))), 0, 0, 180, (242, 242, 248), -1, cv2.LINE_AA)
        else:
            if emotion in {"happy", "excited"}:
                cv2.ellipse(frame_bgr, (cx, mouth_y - int(4 * scale)), (mouth_w, int(9 * scale)), 0, 15, 165, (70, 38, 52), max(2, int(4 * scale)), cv2.LINE_AA)
            else:
                cv2.line(frame_bgr, (cx - mouth_w, mouth_y), (cx + mouth_w, mouth_y), (70, 38, 52), max(2, int(4 * scale)), cv2.LINE_AA)

    # Foreground animated props (laptop, holographic chart, lightbulb)
    frame_bgr = _draw_foreground_props(frame_bgr, pose, t, prog, accent_rgb, energy)
    return frame_bgr


class StoryRendererService:
    """Plans, persists, and renders multi-scene animated face-character Story Videos."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.ffmpeg_exe = resolve_ffmpeg_executable()
        self.tts = TTSService()
        self.subtitles = SubtitleService()

    def _story_json_path(self, story_id: str) -> Path:
        safe_id = "".join(c for c in story_id if c.isalnum() or c in {"-", "_"})
        if not safe_id:
            raise ProjectNotFoundError("Invalid story identifier.")
        return safe_resolve_child(self.settings.stories_dir, self.settings.stories_dir / f"{safe_id}.json")

    def save_story(self, story: StoryProjectRecord) -> StoryProjectRecord:
        story.updated_at = utc_now_iso()
        path = self._story_json_path(story.id)
        with _STORY_LOCK:
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(story.model_dump_json(indent=2), encoding="utf-8")
            tmp.replace(path)
        return story

    def get_story(self, story_id: str) -> StoryProjectRecord:
        path = self._story_json_path(story_id)
        if not path.exists():
            raise ProjectNotFoundError(f"Story project '{story_id}' not found.")
        with _STORY_LOCK:
            return StoryProjectRecord.model_validate(json.loads(path.read_text(encoding="utf-8")))

    def list_stories(self) -> List[StoryProjectRecord]:
        items: List[StoryProjectRecord] = []
        with _STORY_LOCK:
            files = sorted(
                self.settings.stories_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for f in files:
                try:
                    items.append(StoryProjectRecord.model_validate(json.loads(f.read_text(encoding="utf-8"))))
                except Exception:
                    continue
        return items

    def delete_story(self, story_id: str) -> None:
        story = self.get_story(story_id)
        if story.video_filename:
            safe_resolve_child(self.settings.stories_dir, self.settings.stories_dir / story.video_filename).unlink(
                missing_ok=True
            )
        if story.character_face_filename:
            safe_resolve_child(
                self.settings.stories_dir, self.settings.stories_dir / story.character_face_filename
            ).unlink(missing_ok=True)
        for s in story.scenes:
            if s.custom_image_filename:
                safe_resolve_child(
                    self.settings.stories_dir, self.settings.stories_dir / s.custom_image_filename
                ).unlink(missing_ok=True)
        self._story_json_path(story_id).unlink(missing_ok=True)

    def create_and_start_story(
        self,
        req: CreateStoryRequest,
        character_face_bytes: Optional[bytes] = None,
        character_face_ext: str = ".png",
    ) -> StoryProjectRecord:
        story_id = f"story_{uuid.uuid4().hex[:10]}"
        face_filename = ""
        if character_face_bytes:
            face_filename = f"{story_id}_face{character_face_ext}"
            face_path = self.settings.stories_dir / face_filename
            face_path.write_bytes(character_face_bytes)

        story = StoryProjectRecord(
            id=story_id,
            title=(req.title or "").strip() or "AI Story Video",
            story_prompt=req.story_prompt.strip(),
            language=req.language if req.language in {"en", "hi"} else "en",
            voice_id=req.voice_id,
            aspect_ratio=req.aspect_ratio if req.aspect_ratio in {"9:16", "16:9"} else "9:16",
            character_style=req.character_style,
            character_name=req.character_name.strip() or "Aarav",
            character_face_filename=face_filename,
            include_bg_music=req.include_bg_music,
            caption_style=req.caption_style or CaptionStyle(font_size=66),
            status="queued",
            progress=5,
            status_message="Queued for AI Storyboard & Character Animation...",
        )
        self.save_story(story)
        thread = threading.Thread(
            target=self.run_story_pipeline,
            args=(story_id, req.scene_count, True),
            daemon=True,
            name=f"story-{story_id[:8]}",
        )
        thread.start()
        return story

    def update_and_rerender(self, story_id: str, req: UpdateStoryRequest) -> StoryProjectRecord:
        story = self.get_story(story_id)
        if req.title is not None:
            story.title = req.title.strip() or story.title
        if req.description is not None:
            story.description = req.description
        if req.hashtags is not None:
            story.hashtags = req.hashtags
        if req.voice_id is not None:
            story.voice_id = req.voice_id
        if req.aspect_ratio in {"9:16", "16:9"}:
            story.aspect_ratio = req.aspect_ratio
        if req.character_style is not None:
            story.character_style = req.character_style
        if req.character_name is not None:
            story.character_name = req.character_name
        if req.include_bg_music is not None:
            story.include_bg_music = req.include_bg_music
        if req.caption_style is not None:
            story.caption_style = req.caption_style
        if req.scenes is not None:
            story.scenes = req.scenes

        story.status = "rendering"
        story.progress = 35
        story.error_message = None
        story.status_message = "Re-rendering edited story scenes..."
        self.save_story(story)

        thread = threading.Thread(
            target=self.run_story_pipeline,
            args=(story_id, len(story.scenes) or 5, False),
            daemon=True,
            name=f"story-regen-{story_id[:8]}",
        )
        thread.start()
        return story

    def _render_scene_clip(
        self,
        story: StoryProjectRecord,
        scene: StoryScene,
        vo_wav: Path,
        duration: float,
        out_mp4: Path,
        portrait_img: Optional[np.ndarray],
    ) -> Path:
        is_portrait = story.aspect_ratio == "9:16"
        render_w, render_h = (720, 1280) if is_portrait else (1280, 720)
        final_w, final_h = (1080, 1920) if is_portrait else (1920, 1080)
        fps = 24
        frame_count = max(fps, int(math.ceil(duration * fps)))
        energies = _compute_audio_envelope(vo_wav, fps, frame_count)

        top_rgb, bot_rgb, accent_rgb = MOOD_PALETTES.get(
            scene.mood, MOOD_PALETTES["cyber_purple"]
        )
        env = _infer_environment(scene)
        pose = _infer_pose(scene)
        has_companion = any(
            kw in f"{scene.narration} {scene.visual_description}".lower()
            for kw in ("everyone", "people", "sab log", "dost", "team", "kisan", "creators")
        )

        custom_bg: Optional[np.ndarray] = None
        if scene.custom_image_filename:
            bg_path = self.settings.stories_dir / scene.custom_image_filename
            if bg_path.exists():
                loaded = cv2.imread(str(bg_path))
                if loaded is not None:
                    custom_bg = loaded

        if custom_bg is None:
            base_pil = _make_gradient_backdrop(
                int(render_w * 1.15), int(render_h * 1.15), top_rgb, bot_rgb, accent_rgb
            )
            base_bgr = cv2.cvtColor(np.array(base_pil), cv2.COLOR_RGB2BGR)
        else:
            base_bgr = cv2.resize(
                custom_bg,
                (int(render_w * 1.15), int(render_h * 1.15)),
                interpolation=cv2.INTER_LINEAR,
            )

        raw_avi = self.settings.temp_dir / f"{story.id}_{scene.id}_raw.mp4"
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(raw_avi), fourcc, fps, (render_w, render_h))
        if not writer.isOpened():
            raise VideoExportError("Failed to initialize OpenCV video writer for story scene.")

        try:
            bh, bw, _ = base_bgr.shape
            max_dx = max(1, bw - render_w)

            for f_idx in range(frame_count):
                prog = f_idx / max(1, frame_count - 1)
                t = f_idx / float(fps)

                if scene.camera_motion == "zoom_out":
                    scale = 1.12 - 0.10 * prog
                elif scene.camera_motion in {"pan_left", "pan_right"}:
                    scale = 1.08
                else:
                    scale = 1.0 + 0.12 * prog

                crop_w = min(bw, int(bw / scale))
                crop_h = min(bh, int(bh / scale))
                if scene.camera_motion == "pan_left":
                    x0 = int(max_dx * (1.0 - prog))
                elif scene.camera_motion == "pan_right":
                    x0 = int(max_dx * prog)
                else:
                    x0 = max(0, (bw - crop_w) // 2)
                y0 = max(0, (bh - crop_h) // 2)
                frame = cv2.resize(
                    base_bgr[y0 : y0 + crop_h, x0 : x0 + crop_w],
                    (render_w, render_h),
                    interpolation=cv2.INTER_LINEAR,
                )

                # Animated environment scenery (stars, hills, city, spotlights, rain, tech nodes)
                if custom_bg is None:
                    frame = _draw_animated_environment(
                        frame=frame,
                        env=env,
                        t=t,
                        prog=prog,
                        accent_rgb=accent_rgb,
                        energy=energies[f_idx],
                    )

                # Full articulated moving character + lip-sync + props
                frame = _draw_animated_character(
                    frame_bgr=frame,
                    t=t,
                    prog=prog,
                    energy=energies[f_idx],
                    emotion=scene.character_emotion,
                    pose=pose,
                    char_style=story.character_style,
                    char_name=scene.character_name or story.character_name,
                    accent_rgb=accent_rgb,
                    has_companion=has_companion,
                    portrait_img=portrait_img,
                )

                # Unicode-safe scene badge (supports both Hindi Devanagari & English cleanly!)
                frame = _draw_unicode_pill(
                    frame,
                    f"SCENE {scene.index} • {scene.scene_title}",
                    x=24,
                    y=24,
                    font_size=20 if is_portrait else 22,
                    accent_rgb=accent_rgb,
                    center_x=False,
                )

                writer.write(frame)
        finally:
            writer.release()

        fade_out_start = max(0.2, duration - 0.25)
        vf = (
            f"scale={final_w}:{final_h}:flags=lanczos,setsar=1,"
            "eq=contrast=1.05:saturation=1.08,"
            f"fade=t=in:st=0:d=0.22,fade=t=out:st={fade_out_start:.2f}:d=0.22"
        )
        cmd = [
            self.ffmpeg_exe,
            "-y",
            "-i",
            str(raw_avi.resolve()),
            "-i",
            str(vo_wav.resolve()),
            "-vf",
            vf,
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
            str(out_mp4.resolve()),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        raw_avi.unlink(missing_ok=True)
        if proc.returncode != 0 or not out_mp4.exists():
            raise VideoExportError(f"FFmpeg scene render failed: {proc.stderr[-500:]}")
        return out_mp4

    def run_story_pipeline(
        self, story_id: str, scene_count: int = 5, run_ai_planner: bool = True
    ) -> StoryProjectRecord:
        story = self.get_story(story_id)
        temp_files: List[Path] = []
        try:
            if run_ai_planner or not story.scenes:
                story.status = "planning"
                story.progress = 15
                story.status_message = "Directing scenes, character poses, environments & narration with AI..."
                self.save_story(story)

                ai = get_ai_provider(self.settings)
                plan = ai.plan_story_scenes(
                    story_prompt=story.story_prompt,
                    scene_count=scene_count,
                    language=story.language,
                    character_name=story.character_name,
                    character_style=story.character_style,
                )
                if story.title == "AI Story Video":
                    story.title = plan.title
                story.description = plan.description
                story.hashtags = plan.hashtags
                story.keywords = plan.keywords
                story.scenes = plan.scenes
                self.save_story(story)

            portrait_img: Optional[np.ndarray] = None
            if story.character_face_filename:
                face_path = self.settings.stories_dir / story.character_face_filename
                if face_path.exists():
                    portrait_img = cv2.imread(str(face_path))

            story.status = "generating_assets"
            story.progress = 35
            story.status_message = "Synthesizing neural voiceover & animating character scenes..."
            self.save_story(story)

            scene_mp4s: List[Path] = []
            all_segments: List[TranscriptSegment] = []
            offset = 0.0
            keyword_set = {k.lower() for k in story.keywords}

            total_scenes = len(story.scenes)
            for idx, scene in enumerate(story.scenes, start=1):
                story.progress = 35 + int((idx - 1) / max(1, total_scenes) * 45)
                story.status_message = f"Animating Scene {idx}/{total_scenes}: {scene.scene_title}..."
                self.save_story(story)

                vo_wav = self.settings.temp_dir / f"{story.id}_vo_{idx}.wav"
                temp_files.append(vo_wav)
                dur, words = self.tts.synthesize(
                    text=scene.narration,
                    wav_out=vo_wav,
                    language=story.language,
                    voice_id=story.voice_id,
                )
                scene.duration = dur

                shifted_words = [
                    WordTimestamp(
                        word=w.word,
                        start=round(w.start + offset, 3),
                        end=round(w.end + offset, 3),
                        is_keyword=any(kw in w.word.lower() for kw in keyword_set if len(kw) > 2),
                    )
                    for w in words
                ]
                seg = TranscriptSegment(
                    id=idx,
                    start=round(offset, 3),
                    end=round(offset + dur, 3),
                    text=scene.narration,
                    words=shifted_words,
                )
                scene.subtitle_segments = [seg]
                all_segments.append(seg)
                offset += dur

                scene_mp4 = self.settings.temp_dir / f"{story.id}_scene_{idx}.mp4"
                temp_files.append(scene_mp4)
                self._render_scene_clip(
                    story=story,
                    scene=scene,
                    vo_wav=vo_wav,
                    duration=dur,
                    out_mp4=scene_mp4,
                    portrait_img=portrait_img,
                )
                scene_mp4s.append(scene_mp4)

            story.status = "rendering"
            story.progress = 85
            story.status_message = "Assembling scenes, ambient audio & animated captions..."
            self.save_story(story)

            concat_txt = self.settings.temp_dir / f"{story.id}_concat.txt"
            temp_files.append(concat_txt)
            concat_txt.write_text(
                "\n".join(f"file '{p.resolve().as_posix()}'" for p in scene_mp4s),
                encoding="utf-8",
            )
            raw_joined = self.settings.temp_dir / f"{story.id}_joined.mp4"
            temp_files.append(raw_joined)
            subprocess.run(
                [
                    self.ffmpeg_exe,
                    "-y",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    str(concat_txt),
                    "-c",
                    "copy",
                    str(raw_joined),
                ],
                capture_output=True,
                check=True,
            )

            is_portrait = story.aspect_ratio == "9:16"
            cw, ch = (1080, 1920) if is_portrait else (1920, 1080)
            ass_path = self.settings.subtitles_dir / f"{story.id}.ass"
            self.subtitles.write_ass_and_srt(
                all_segments,
                story.caption_style,
                ass_path,
                ass_path.with_suffix(".srt"),
                canvas_width=cw,
                canvas_height=ch,
            )

            final_filename = f"{story.id}_final.mp4"
            final_path = self.settings.stories_dir / final_filename

            if story.include_bg_music:
                music_wav = self.settings.temp_dir / f"{story.id}_bgm.wav"
                temp_files.append(music_wav)
                _synthesize_ambient_music(max(2.0, offset), music_wav)
                cmd = [
                    self.ffmpeg_exe,
                    "-y",
                    "-i",
                    str(raw_joined.resolve()),
                    "-i",
                    str(music_wav.resolve()),
                    "-filter_complex",
                    "[0:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=1.50[vo];"
                    "[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,volume=0.14[bgm];"
                    "[vo][bgm]amix=inputs=2:duration=shortest[aout]",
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
                    "-movflags",
                    "+faststart",
                    str(final_path.resolve()),
                ]
            else:
                cmd = [
                    self.ffmpeg_exe,
                    "-y",
                    "-i",
                    str(raw_joined.resolve()),
                    "-vf",
                    f"ass={ass_path.name}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "fast",
                    "-crf",
                    "21",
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
                cmd_no_ass = [arg for i, arg in enumerate(cmd) if arg != "-vf" and (i == 0 or cmd[i - 1] != "-vf")]
                proc = subprocess.run(
                    cmd_no_ass, cwd=str(ass_path.parent), capture_output=True, text=True, encoding="utf-8", errors="replace", check=False
                )
            if proc.returncode != 0 or not final_path.exists():
                raise VideoExportError(f"Story final export failed: {proc.stderr[-600:]}")

            story.video_filename = final_filename
            story.duration = round(offset, 2)
            story.status = "completed"
            story.progress = 100
            story.status_message = f"Story video ready ({len(story.scenes)} scenes, {story.duration:.1f}s)!"
            return self.save_story(story)

        except ViralCutError as exc:
            story.status = "failed"
            story.error_message = exc.message
            story.status_message = "Story generation failed"
            return self.save_story(story)
        except Exception as exc:
            logger.exception("Unexpected story pipeline failure")
            story.status = "failed"
            story.error_message = f"Story rendering failed: {exc}"
            story.status_message = "Story generation failed"
            return self.save_story(story)
        finally:
            for p in temp_files:
                p.unlink(missing_ok=True)
