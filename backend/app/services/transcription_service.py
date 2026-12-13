from __future__ import annotations

import logging
import threading
from abc import ABC, abstractmethod
from pathlib import Path
from typing import List, Optional, Tuple

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import MissingAPIKeyError, TranscriptionError
from app.models.schemas import TranscriptSegment, WordTimestamp

logger = logging.getLogger(__name__)

_MODEL_LOCK = threading.Lock()
_CACHED_WHISPER_MODELS: dict[tuple[str, str], object] = {}


class BaseTranscriptionProvider(ABC):
    """Modular interface for speech-to-text providers."""

    @abstractmethod
    def transcribe(
        self, audio_path: Path, language: str = "auto"
    ) -> Tuple[List[TranscriptSegment], str, str]:
        """Return (segments_with_word_timestamps, detected_language, full_text)."""


def _load_wav_as_float32(audio_path: Path):
    """Read 16kHz mono PCM WAV directly into float32 numpy array, avoiding PyAV decode_audio version issues."""
    import wave

    import numpy as np

    with wave.open(str(audio_path), "rb") as wf:
        sample_rate = wf.getframerate()
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        raw_frames = wf.readframes(wf.getnframes())

    if sampwidth != 2:
        raise TranscriptionError(f"Expected 16-bit PCM WAV audio, got sample width {sampwidth * 8}-bit.")

    pcm = np.frombuffer(raw_frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    if sample_rate != 16000:
        # Linear resample fallback if a non-16kHz WAV is ever passed
        target_len = int(round(len(pcm) * 16000.0 / sample_rate))
        pcm = np.interp(
            np.linspace(0, len(pcm) - 1, target_len, dtype=np.float32),
            np.arange(len(pcm), dtype=np.float32),
            pcm,
        ).astype(np.float32)
    return pcm


class LocalWhisperProvider(BaseTranscriptionProvider):
    """Free, local Whisper transcription via faster-whisper (supports English & Hindi)."""

    def __init__(self, model_size: str = "base", device: str = "auto") -> None:
        self.model_size = model_size
        self.device = device

    def _get_model(self):
        from faster_whisper import WhisperModel

        key = (self.model_size, self.device)
        with _MODEL_LOCK:
            if key not in _CACHED_WHISPER_MODELS:
                compute_type = "int8" if self.device in {"auto", "cpu"} else "float16"
                device = "cpu" if self.device == "auto" else self.device
                logger.info("Loading faster-whisper model=%s device=%s", self.model_size, device)
                _CACHED_WHISPER_MODELS[key] = WhisperModel(
                    self.model_size,
                    device=device,
                    compute_type=compute_type,
                )
            return _CACHED_WHISPER_MODELS[key]

    def transcribe(
        self, audio_path: Path, language: str = "auto"
    ) -> Tuple[List[TranscriptSegment], str, str]:
        try:
            model = self._get_model()
            lang_arg = None if language in {"auto", "", None} else language
            audio_array = _load_wav_as_float32(audio_path)
            segments_iter, info = model.transcribe(
                audio_array,
                language=lang_arg,
                beam_size=1,
                word_timestamps=True,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
            )

            segments: List[TranscriptSegment] = []
            full_parts: List[str] = []

            for idx, seg in enumerate(segments_iter, start=1):
                text = (seg.text or "").strip()
                if not text:
                    continue
                words: List[WordTimestamp] = []
                for w in seg.words or []:
                    w_txt = (w.word or "").strip()
                    if not w_txt:
                        continue
                    words.append(
                        WordTimestamp(
                            word=w_txt,
                            start=round(float(w.start), 3),
                            end=round(max(float(w.start) + 0.08, float(w.end)), 3),
                        )
                    )

                segments.append(
                    TranscriptSegment(
                        id=idx,
                        start=round(float(seg.start), 3),
                        end=round(float(seg.end), 3),
                        text=text,
                        words=words,
                    )
                )
                full_parts.append(text)

            if not segments:
                raise TranscriptionError(
                    "No spoken dialogue was detected in the video audio. "
                    "Please upload a video with clear speech."
                )

            detected_lang = getattr(info, "language", None) or (lang_arg or "en")
            return segments, detected_lang, " ".join(full_parts)
        except TranscriptionError:
            raise
        except Exception as exc:
            logger.exception("Local Whisper transcription error")
            raise TranscriptionError(
                f"Speech-to-text transcription failed: {exc}"
            ) from exc


class OpenAIWhisperProvider(BaseTranscriptionProvider):
    """Optional paid OpenAI Whisper API transcription provider."""

    def __init__(self, api_key: str) -> None:
        if not api_key:
            raise MissingAPIKeyError(
                "OPENAI_API_KEY is required when WHISPER_PROVIDER=openai. "
                "Switch WHISPER_PROVIDER=local in .env for free local transcription."
            )
        self.api_key = api_key

    def transcribe(
        self, audio_path: Path, language: str = "auto"
    ) -> Tuple[List[TranscriptSegment], str, str]:
        try:
            url = "https://api.openai.com/v1/audio/transcriptions"
            headers = {"Authorization": f"Bearer {self.api_key}"}
            data: dict[str, object] = {
                "model": "whisper-1",
                "response_format": "verbose_json",
                "timestamp_granularities[]": ["word", "segment"],
            }
            if language not in {"auto", "", None}:
                data["language"] = language

            with open(audio_path, "rb") as f:
                files = {"file": (audio_path.name, f, "audio/wav")}
                resp = httpx.post(url, headers=headers, data=data, files=files, timeout=180.0)

            if resp.status_code >= 400:
                raise TranscriptionError(
                    f"OpenAI Whisper API returned HTTP {resp.status_code}: {resp.text[:300]}"
                )

            payload = resp.json()
            raw_words = payload.get("words", [])
            raw_segments = payload.get("segments", [])
            detected_lang = payload.get("language", language if language != "auto" else "en")

            segments: List[TranscriptSegment] = []
            for idx, seg in enumerate(raw_segments, start=1):
                s_start = float(seg.get("start", 0.0))
                s_end = float(seg.get("end", s_start + 0.5))
                s_text = (seg.get("text") or "").strip()
                if not s_text:
                    continue
                seg_words = [
                    WordTimestamp(
                        word=w["word"].strip(),
                        start=round(float(w["start"]), 3),
                        end=round(float(w["end"]), 3),
                    )
                    for w in raw_words
                    if float(w.get("start", 0.0)) >= s_start - 0.05
                    and float(w.get("end", 0.0)) <= s_end + 0.05
                    and w.get("word", "").strip()
                ]
                segments.append(
                    TranscriptSegment(
                        id=idx,
                        start=round(s_start, 3),
                        end=round(s_end, 3),
                        text=s_text,
                        words=seg_words,
                    )
                )

            if not segments:
                raise TranscriptionError("OpenAI Whisper returned an empty transcript.")

            return segments, detected_lang, payload.get("text", " ".join(s.text for s in segments))
        except (MissingAPIKeyError, TranscriptionError):
            raise
        except Exception as exc:
            raise TranscriptionError(f"OpenAI Whisper transcription failed: {exc}") from exc


def get_transcription_provider(settings: Optional[Settings] = None) -> BaseTranscriptionProvider:
    cfg = settings or get_settings()
    provider = cfg.whisper_provider.strip().lower()
    if provider == "openai":
        return OpenAIWhisperProvider(api_key=cfg.openai_api_key)
    return LocalWhisperProvider(model_size=cfg.whisper_model, device=cfg.whisper_device)
