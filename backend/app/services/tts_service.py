from __future__ import annotations

import asyncio
import logging
import subprocess
import wave
from pathlib import Path
from typing import List, Optional, Tuple

import edge_tts

from app.core.exceptions import ViralCutError
from app.models.schemas import WordTimestamp
from app.services.ffmpeg_service import resolve_ffmpeg_executable

logger = logging.getLogger(__name__)

VOICE_PRESETS = {
    "en-male": "en-US-AndrewNeural",
    "en-female": "en-US-AriaNeural",
    "hi-male": "hi-IN-MadhurNeural",
    "hi-female": "hi-IN-SwaraNeural",
}


def resolve_voice_id(language: str, voice_id: Optional[str] = None) -> str:
    if voice_id and voice_id in VOICE_PRESETS:
        return VOICE_PRESETS[voice_id]
    if voice_id and "Neural" in voice_id:
        return voice_id
    if (language or "").lower().startswith("hi"):
        return VOICE_PRESETS["hi-male"]
    return VOICE_PRESETS["en-male"]


class TTSService:
    """Free neural text-to-speech via edge-tts with exact word-boundary timestamps."""

    def __init__(self) -> None:
        self.ffmpeg_exe = resolve_ffmpeg_executable()

    async def _synthesize_edge_async(
        self, text: str, voice: str, mp3_out: Path
    ) -> List[WordTimestamp]:
        communicate = edge_tts.Communicate(text=text, voice=voice, boundary="WordBoundary")
        words: List[WordTimestamp] = []
        mp3_out.parent.mkdir(parents=True, exist_ok=True)

        with open(mp3_out, "wb") as audio_file:
            async for chunk in communicate.stream():
                ctype = chunk.get("type")
                if ctype == "audio":
                    audio_file.write(chunk["data"])
                elif ctype == "WordBoundary":
                    # edge-tts offsets/durations are in 100-nanosecond ticks
                    start_sec = round(float(chunk["offset"]) / 10_000_000.0, 3)
                    dur_sec = max(0.08, float(chunk["duration"]) / 10_000_000.0)
                    word_txt = str(chunk.get("text", "")).strip()
                    if word_txt:
                        words.append(
                            WordTimestamp(
                                word=word_txt,
                                start=start_sec,
                                end=round(start_sec + dur_sec, 3),
                            )
                        )
        return words

    def _convert_to_wav(self, src_audio: Path, wav_out: Path) -> float:
        wav_out.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            self.ffmpeg_exe,
            "-y",
            "-i",
            str(src_audio),
            "-acodec",
            "pcm_s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            str(wav_out),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0 or not wav_out.exists():
            raise ViralCutError(f"Failed to convert TTS audio to WAV: {proc.stderr[-300:]}")
        with wave.open(str(wav_out), "rb") as wf:
            return round(wf.getnframes() / float(wf.getframerate() or 24000), 3)

    def _fallback_sapi_tts(self, text: str, wav_out: Path) -> Tuple[float, List[WordTimestamp]]:
        """Offline Windows SAPI fallback if edge-tts is unreachable."""
        wav_out.parent.mkdir(parents=True, exist_ok=True)
        escaped = text.replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{str(wav_out)}'); "
            f"$s.Speak('{escaped}'); "
            "$s.Dispose();"
        )
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0 or not wav_out.exists() or wav_out.stat().st_size < 100:
            wav_out.unlink(missing_ok=True)
            raise ViralCutError("Both Edge Neural TTS and offline SAPI TTS failed.")

        with wave.open(str(wav_out), "rb") as wf:
            duration = round(wf.getnframes() / float(wf.getframerate() or 22050), 3)

        tokens = [t for t in text.split() if t]
        words: List[WordTimestamp] = []
        if tokens:
            step = max(0.12, duration / len(tokens))
            for i, tok in enumerate(tokens):
                words.append(
                    WordTimestamp(
                        word=tok,
                        start=round(i * step, 3),
                        end=round(min(duration, (i + 1) * step), 3),
                    )
                )
        return duration, words

    def synthesize(
        self,
        text: str,
        wav_out: Path,
        language: str = "en",
        voice_id: Optional[str] = None,
    ) -> Tuple[float, List[WordTimestamp]]:
        """Generate voiceover WAV and return (duration_sec, word_timestamps)."""
        clean_text = " ".join((text or "").split())
        if not clean_text:
            raise ViralCutError("Narration text cannot be empty for voiceover synthesis.")

        voice = resolve_voice_id(language, voice_id)
        mp3_temp = wav_out.with_suffix(".mp3")

        try:
            words = asyncio.run(self._synthesize_edge_async(clean_text, voice, mp3_temp))
            duration = self._convert_to_wav(mp3_temp, wav_out)
            mp3_temp.unlink(missing_ok=True)

            if not words:
                tokens = clean_text.split()
                step = max(0.12, duration / max(1, len(tokens)))
                words = [
                    WordTimestamp(
                        word=tok,
                        start=round(i * step, 3),
                        end=round(min(duration, (i + 1) * step), 3),
                    )
                    for i, tok in enumerate(tokens)
                ]
            return duration, words
        except Exception as exc:
            logger.warning("edge-tts failed (%s), falling back to local Windows SAPI TTS", exc)
            mp3_temp.unlink(missing_ok=True)
            return self._fallback_sapi_tts(clean_text, wav_out)
