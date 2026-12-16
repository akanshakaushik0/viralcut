from __future__ import annotations

import logging
from pathlib import Path
from typing import List, Tuple

import cv2

from app.models.schemas import FramingMode

logger = logging.getLogger(__name__)

_YUNET_MODEL_PATH = Path(__file__).resolve().parent.parent / "assets" / "face_detection_yunet_2023mar.onnx"


def _median(values: List[float], default: float = 0.5) -> float:
    if not values:
        return default
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return round(ordered[mid], 3)
    return round((ordered[mid - 1] + ordered[mid]) / 2.0, 3)


class FaceTrackingService:
    """Detects speakers using OpenCV YuNet for smart close-up, 2-cam split stack, or full-screen framing."""

    def __init__(self) -> None:
        self.model_path = _YUNET_MODEL_PATH if _YUNET_MODEL_PATH.exists() else None

    def _sample_faces(
        self,
        video_path: Path,
        start_time: float,
        end_time: float,
    ) -> Tuple[List[List[Tuple[float, float]]], int, int]:
        """Return per-frame list of (normalized_cx, bbox_area_norm) faces across sampled frames."""
        if self.model_path is None or not hasattr(cv2, "FaceDetectorYN"):
            return [], 0, 0

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return [], 0, 0

        try:
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 30.0)
            src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
            src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
            duration = max(0.5, end_time - start_time)
            sample_count = min(10, max(5, int(duration / 4)))
            step = duration / (sample_count + 1)

            scale = min(1.0, 640.0 / max(1, src_w))
            sw = max(64, int(round(src_w * scale)))
            sh = max(64, int(round(src_h * scale)))

            detector = cv2.FaceDetectorYN.create(
                str(self.model_path), "", (sw, sh), 0.58, 0.3, 10
            )

            per_frame_faces: List[List[Tuple[float, float]]] = []
            for i in range(1, sample_count + 1):
                t = start_time + i * step
                cap.set(cv2.CAP_PROP_POS_FRAMES, max(0, int(t * fps)))
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue

                resized = cv2.resize(frame, (sw, sh)) if scale < 1.0 else frame
                _, faces = detector.detect(resized)
                frame_hits: List[Tuple[float, float]] = []
                if faces is not None:
                    for face in faces:
                        fx, fy, fw, fh = float(face[0]), float(face[1]), float(face[2]), float(face[3])
                        area_norm = (fw * fh) / float(sw * sh)
                        if area_norm < 0.0025:
                            continue
                        cx = max(0.08, min(0.92, (fx + fw / 2.0) / float(sw)))
                        frame_hits.append((cx, area_norm))
                per_frame_faces.append(frame_hits)

            return per_frame_faces, src_w, src_h
        except Exception as exc:
            logger.warning("YuNet face scan fallback: %s", exc)
            return [], 0, 0
        finally:
            cap.release()

    def compute_focus_x(
        self,
        video_path: Path,
        start_time: float,
        end_time: float,
        framing_mode: FramingMode = FramingMode.AUTO,
        custom_focus_x: float = 0.5,
    ) -> float:
        """Return normalized horizontal focal center in [0.0, 1.0]."""
        if framing_mode in {FramingMode.CENTER, FramingMode.FIT_BLUR, FramingMode.SPLIT_STACK}:
            return 0.5
        if framing_mode == FramingMode.LEFT:
            return 0.25
        if framing_mode == FramingMode.RIGHT:
            return 0.75
        if framing_mode == FramingMode.CUSTOM:
            return max(0.0, min(1.0, custom_focus_x))

        per_frame, _, _ = self._sample_faces(video_path, start_time, end_time)
        dominant_xs: List[float] = []
        for hits in per_frame:
            if not hits:
                continue
            largest_cx, _ = max(hits, key=lambda h: h[1])
            dominant_xs.append(max(0.18, min(0.82, largest_cx)))

        return _median(dominant_xs, default=0.5)

    def detect_smart_layout(
        self,
        video_path: Path,
        start_time: float,
        end_time: float,
        custom_focus_x: float = 0.5,
    ) -> Tuple[FramingMode, float, float, float]:
        """
        Rule 1 Smart Full-Height Framing:
        - Dual separated faces -> FramingMode.SPLIT_STACK (top-bottom 2-cam stack)
        - Consistent solo speaker face -> FramingMode.AUTO (full 9:16 face close-up)
        - Mixed multi-cut / wide / no-face screen recording -> FramingMode.FIT_BLUR (uncropped)
        Returns (framing_mode, focus_x, split_left_x, split_right_x).
        """
        per_frame, src_w, src_h = self._sample_faces(video_path, start_time, end_time)
        if not per_frame or (src_h > src_w):
            return FramingMode.FIT_BLUR, max(0.0, min(1.0, custom_focus_x)), 0.25, 0.75

        solo_xs: List[float] = []
        dual_left_xs: List[float] = []
        dual_right_xs: List[float] = []
        dual_count = 0
        solo_count = 0

        for hits in per_frame:
            if not hits:
                continue
            xs = sorted(hits, key=lambda h: h[0])
            leftmost = xs[0][0]
            rightmost = xs[-1][0]
            if len(xs) >= 2 and leftmost < 0.45 and rightmost > 0.55 and (rightmost - leftmost) >= 0.25:
                dual_count += 1
                dual_left_xs.append(max(0.16, min(0.42, leftmost)))
                dual_right_xs.append(max(0.58, min(0.84, rightmost)))
            else:
                solo_count += 1
                largest_cx, _ = max(hits, key=lambda h: h[1])
                solo_xs.append(max(0.18, min(0.82, largest_cx)))

        total_detected = dual_count + solo_count
        if total_detected == 0:
            return FramingMode.FIT_BLUR, 0.5, 0.25, 0.75

        # Dual speakers across at least ~35% of sampled frames -> 2-cam top/bottom split stack
        if dual_count >= max(2, int(len(per_frame) * 0.35)):
            return (
                FramingMode.SPLIT_STACK,
                0.5,
                _median(dual_left_xs, 0.25),
                _median(dual_right_xs, 0.75),
            )

        # Solo speaker majority -> full 9:16 close-up centered on dominant face!
        if solo_count >= max(2, int(len(per_frame) * 0.38)):
            return FramingMode.AUTO, _median(solo_xs, 0.5), 0.25, 0.75

        # Mixed camera layout or screen share -> keep 100% uncropped full screen
        return FramingMode.FIT_BLUR, _median(solo_xs, 0.5), 0.25, 0.75
