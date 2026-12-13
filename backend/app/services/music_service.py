from __future__ import annotations

import logging
import subprocess
import wave
from pathlib import Path
from typing import Optional, Sequence, Tuple

import numpy as np

logger = logging.getLogger(__name__)

_SR = 48000

MUSIC_PRESETS = {
    "trending_lofi": "Trending Slow Lo-Fi Beat",
    "emotional_piano": "Emotional Slow Piano",
    "cinematic_focus": "Cinematic Deep Focus",
    "custom": "Custom Uploaded Song",
    "none": "No Background Music",
}

TRANSITION_STYLES = {
    "smooth_dissolve": "Smooth Dissolve",
    "slide_up": "Slide Up",
    "zoom_whip": "Zoom Pulse",
    "none": "Direct Cut",
}


def _render_warm_chord_note(t_rel: np.ndarray, freq: float, harmonic_richness: float = 0.25) -> np.ndarray:
    """Warm Rhodes / soft felt-piano timbre with gentle harmonic overtone and smooth pluck decay."""
    attack = np.clip(t_rel / 0.035, 0.0, 1.0)
    decay = np.exp(-1.15 * t_rel)
    env = attack * decay
    fundamental = np.sin(2.0 * np.pi * freq * t_rel)
    second = harmonic_richness * np.sin(2.0 * np.pi * (freq * 2.0) * t_rel) * np.exp(-2.8 * t_rel)
    third = (harmonic_richness * 0.35) * np.sin(2.0 * np.pi * (freq * 3.0) * t_rel) * np.exp(-4.2 * t_rel)
    return env * (fundamental + second + third)


def _synthesize_trending_lofi(duration_sec: float) -> Tuple[np.ndarray, np.ndarray]:
    """Slow 78 BPM modern viral Lo-Fi aesthetic beat: Am9 -> Fmaj7 -> Cmaj7 -> G6."""
    n = max(_SR, int(duration_sec * _SR))
    t = np.linspace(0.0, duration_sec, n, endpoint=False, dtype=np.float32)

    beat_sec = 60.0 / 78.0
    bar_sec = beat_sec * 4.0  # ~3.077s per chord bar

    chords: Sequence[Tuple[float, Sequence[float]]] = [
        (110.00, (220.00, 261.63, 329.63, 392.00, 493.88)),  # Am9
        (87.31, (174.61, 220.00, 261.63, 329.63)),           # Fmaj7
        (130.81, (261.63, 329.63, 392.00, 493.88)),          # Cmaj7
        (98.00, (196.00, 246.94, 293.66, 329.63)),           # G6
    ]

    left = np.zeros(n, dtype=np.float32)
    right = np.zeros(n, dtype=np.float32)

    # Bar-by-bar chord plucks, warm sub-bass & soft pad
    num_bars = int(np.ceil(duration_sec / bar_sec)) + 1
    for bar_idx in range(num_bars):
        bar_t0 = bar_idx * bar_sec
        if bar_t0 >= duration_sec:
            break
        bass_f, notes = chords[bar_idx % len(chords)]
        i0 = int(bar_t0 * _SR)
        i1 = min(n, int((bar_t0 + bar_sec + 1.2) * _SR))
        if i1 <= i0:
            continue
        t_seg = t[i0:i1] - bar_t0

        # Sub bass note (warm sine + slight 2nd harmonic)
        bass_env = np.clip(t_seg / 0.06, 0.0, 1.0) * np.exp(-0.55 * t_seg)
        bass_sig = 0.30 * bass_env * (
            np.sin(2.0 * np.pi * bass_f * t_seg) + 0.18 * np.sin(2.0 * np.pi * (bass_f * 2.0) * t_seg)
        )
        left[i0:i1] += bass_sig
        right[i0:i1] += bass_sig

        # Strumming chord plucks slightly spread in stereo + mid-bar gentle arpeggio
        for n_i, freq in enumerate(notes):
            strum_dt = n_i * 0.045
            mask = t_seg >= strum_dt
            if not np.any(mask):
                continue
            t_note = np.where(mask, t_seg - strum_dt, 0.0)
            sig = np.where(mask, _render_warm_chord_note(t_note, freq, 0.22), 0.0) * 0.14
            pan_l = 0.85 if n_i % 2 == 0 else 0.55
            pan_r = 0.55 if n_i % 2 == 0 else 0.85
            left[i0:i1] += sig * pan_l
            right[i0:i1] += sig * pan_r

        # Second soft Rhodes touch on beat 3
        b3_dt = beat_sec * 2.0
        mask3 = t_seg >= b3_dt
        if np.any(mask3):
            t_n3 = np.where(mask3, t_seg - b3_dt, 0.0)
            top_f = notes[-1]
            sig3 = np.where(mask3, _render_warm_chord_note(t_n3, top_f, 0.16), 0.0) * 0.10
            left[i0:i1] += sig3 * 0.65
            right[i0:i1] += sig3 * 0.85

    # Ultra-soft slow Lo-Fi kick on beats 1 & 2.5 and muted snare brush on beats 2 & 4
    rng = np.random.default_rng(42)
    noise_buf = rng.normal(0.0, 1.0, int(0.14 * _SR)).astype(np.float32)
    num_beats = int(np.ceil(duration_sec / beat_sec)) + 1
    for b in range(num_beats):
        bt = b * beat_sec
        if bt >= duration_sec:
            break
        beat_in_bar = b % 4
        if beat_in_bar in (0, 2):
            k0 = int(bt * _SR)
            k1 = min(n, k0 + int(0.18 * _SR))
            tk = np.linspace(0.0, (k1 - k0) / _SR, k1 - k0, endpoint=False, dtype=np.float32)
            # Soft muted lo-fi thump
            f_sweep = 95.0 * np.exp(-26.0 * tk) + 42.0
            kick = 0.22 * np.exp(-16.0 * tk) * np.sin(2.0 * np.pi * np.cumsum(f_sweep) / _SR)
            left[k0:k1] += kick
            right[k0:k1] += kick
        if beat_in_bar in (1, 3):
            s0 = int(bt * _SR)
            s1 = min(n, s0 + len(noise_buf))
            ts = np.linspace(0.0, (s1 - s0) / _SR, s1 - s0, endpoint=False, dtype=np.float32)
            brush = 0.045 * np.exp(-28.0 * ts) * noise_buf[: s1 - s0]
            left[s0:s1] += brush * 0.8
            right[s0:s1] += brush * 1.0

    return left, right


def _synthesize_emotional_piano(duration_sec: float) -> Tuple[np.ndarray, np.ndarray]:
    """Slow 70 BPM expressive emotional piano arpeggio + warm pad (Dm9 -> Bbmaj7 -> F -> Csus4)."""
    n = max(_SR, int(duration_sec * _SR))
    t = np.linspace(0.0, duration_sec, n, endpoint=False, dtype=np.float32)

    beat_sec = 60.0 / 70.0
    bar_sec = beat_sec * 4.0
    prog = [
        (73.42, (293.66, 349.23, 440.00, 523.25)),  # Dm9
        (116.54, (233.08, 293.66, 349.23, 440.00)), # Bbmaj7
        (87.31, (261.63, 349.23, 440.00, 523.25)),  # F
        (65.41, (261.63, 349.23, 392.00, 523.25)),  # Csus4 -> C
    ]
    left = np.zeros(n, dtype=np.float32)
    right = np.zeros(n, dtype=np.float32)

    num_bars = int(np.ceil(duration_sec / bar_sec)) + 1
    for bar_idx in range(num_bars):
        bar_t0 = bar_idx * bar_sec
        if bar_t0 >= duration_sec:
            break
        bass_f, notes = prog[bar_idx % len(prog)]
        i0 = int(bar_t0 * _SR)
        i1 = min(n, int((bar_t0 + bar_sec + 1.5) * _SR))
        if i1 <= i0:
            continue
        ts = t[i0:i1] - bar_t0

        pad_env = np.clip(ts / 0.25, 0.0, 1.0) * np.exp(-0.35 * ts)
        bass = 0.26 * pad_env * np.sin(2.0 * np.pi * bass_f * ts)
        left[i0:i1] += bass
        right[i0:i1] += bass

        # Gentle 4-beat piano arpeggio
        for beat_i in range(4):
            dt = beat_i * beat_sec
            mask = ts >= dt
            if not np.any(mask):
                continue
            tn = np.where(mask, ts - dt, 0.0)
            freq = notes[beat_i % len(notes)]
            note = np.where(mask, _render_warm_chord_note(tn, freq, 0.30), 0.0) * 0.22
            left[i0:i1] += note * (0.85 if beat_i % 2 == 0 else 0.6)
            right[i0:i1] += note * (0.6 if beat_i % 2 == 0 else 0.85)

    return left, right


def _synthesize_cinematic_focus(duration_sec: float) -> Tuple[np.ndarray, np.ndarray]:
    """Deep motivational podcast underscore: Em -> C -> G -> D/F#."""
    n = max(_SR, int(duration_sec * _SR))
    t = np.linspace(0.0, duration_sec, n, endpoint=False, dtype=np.float32)

    bar_sec = 3.2
    prog = [
        (82.41, (164.81, 246.94, 329.63)),
        (65.41, (196.00, 261.63, 329.63)),
        (98.00, (196.00, 246.94, 392.00)),
        (73.42, (146.83, 220.00, 293.66)),
    ]
    left = np.zeros(n, dtype=np.float32)
    right = np.zeros(n, dtype=np.float32)

    # Subtle cinematic heartbeat pulse
    pulse = 0.5 + 0.5 * np.sin(2.0 * np.pi * 1.25 * t)
    num_bars = int(np.ceil(duration_sec / bar_sec)) + 1
    for bar_idx in range(num_bars):
        bar_t0 = bar_idx * bar_sec
        if bar_t0 >= duration_sec:
            break
        bass_f, notes = prog[bar_idx % len(prog)]
        i0 = int(bar_t0 * _SR)
        i1 = min(n, int((bar_t0 + bar_sec + 0.8) * _SR))
        if i1 <= i0:
            continue
        ts = t[i0:i1] - bar_t0
        env = np.clip(ts / 0.3, 0.0, 1.0) * np.exp(-0.28 * ts)
        bed = 0.28 * env * np.sin(2.0 * np.pi * bass_f * ts)
        for ni, nf in enumerate(notes):
            bed += 0.14 * env * np.sin(2.0 * np.pi * nf * ts) * (0.7 + 0.3 * pulse[i0:i1])
        left[i0:i1] += bed * 0.9
        right[i0:i1] += bed * 0.9

    return left, right


def _write_stereo_wav(wav_out: Path, left: np.ndarray, right: np.ndarray, gain: float = 0.85) -> Path:
    n = len(left)
    fade_len = min(int(0.8 * _SR), n // 5)
    if fade_len > 0:
        fin = np.linspace(0.0, 1.0, fade_len, dtype=np.float32)
        fout = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
        left[:fade_len] *= fin
        right[:fade_len] *= fin
        left[-fade_len:] *= fout
        right[-fade_len:] *= fout

    stereo = np.stack([left, right], axis=1)
    peak = float(np.max(np.abs(stereo))) if n > 0 else 1.0
    if peak > 1e-5:
        stereo = stereo / peak * gain
    pcm = np.clip(stereo * 32767.0, -32767, 32767).astype(np.int16)
    wav_out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(wav_out), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(_SR)
        wf.writeframes(pcm.tobytes())
    return wav_out


def synthesize_trending_bgm(duration_sec: float, wav_out: Path, preset: str = "trending_lofi") -> Path:
    """Create a rich, trending-style royalty-free slow background music track (48kHz stereo WAV)."""
    if preset == "emotional_piano":
        l_ch, r_ch = _synthesize_emotional_piano(duration_sec)
    elif preset == "cinematic_focus":
        l_ch, r_ch = _synthesize_cinematic_focus(duration_sec)
    else:
        l_ch, r_ch = _synthesize_trending_lofi(duration_sec)
    return _write_stereo_wav(wav_out, l_ch, r_ch, gain=0.85)


def synthesize_transition_sfx(wav_out: Path) -> Path:
    """Create a crisp, gentle air-whoosh + warm chime transition SFX (0.45s, 48kHz stereo)."""
    dur = 0.45
    n = int(dur * _SR)
    t = np.linspace(0.0, dur, n, endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(7)
    air = rng.normal(0.0, 1.0, n).astype(np.float32)
    # Simple moving-average smoothing to make air whoosh warm rather than harsh hiss
    kernel = np.ones(18, dtype=np.float32) / 18.0
    air_warm = np.convolve(air, kernel, mode="same")
    env = np.sin(np.pi * t / dur) ** 2
    chime = 0.16 * np.exp(-7.0 * t) * (
        np.sin(2.0 * np.pi * 523.25 * t) + 0.5 * np.sin(2.0 * np.pi * 783.99 * t)
    )
    sig = 0.25 * env * air_warm + chime
    return _write_stereo_wav(wav_out, sig, sig, gain=0.80)


def prepare_bgm_track(
    ffmpeg_exe: str,
    duration_sec: float,
    wav_out: Path,
    preset: str = "trending_lofi",
    custom_music_path: Optional[Path] = None,
) -> Optional[Path]:
    """Return a normalized 48kHz stereo WAV bed of exact duration_sec, or None if preset == 'none'."""
    if preset == "none":
        return None
    if preset == "custom" and custom_music_path is not None and custom_music_path.exists():
        wav_out.parent.mkdir(parents=True, exist_ok=True)
        fade_out_st = max(0.2, duration_sec - 1.0)
        cmd = [
            ffmpeg_exe,
            "-y",
            "-stream_loop",
            "-1",
            "-i",
            str(custom_music_path.resolve()),
            "-t",
            f"{duration_sec:.3f}",
            "-vn",
            "-af",
            f"aresample=48000,aformat=channel_layouts=stereo,afade=t=in:st=0:d=0.6,afade=t=out:st={fade_out_st:.2f}:d=1.0",
            "-acodec",
            "pcm_s16le",
            str(wav_out.resolve()),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode == 0 and wav_out.exists() and wav_out.stat().st_size > 1000:
            return wav_out
        logger.warning("Custom music normalization fallback to trending_lofi: %s", (proc.stderr or "")[-250:])

    chosen = preset if preset in {"trending_lofi", "emotional_piano", "cinematic_focus"} else "trending_lofi"
    return synthesize_trending_bgm(duration_sec, wav_out, preset=chosen)
