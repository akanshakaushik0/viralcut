from __future__ import annotations

import io
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import cv2
import pytest
from fastapi.testclient import TestClient

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from app.main import create_app
from app.models.schemas import (
    CaptionPosition,
    CaptionStyle,
    ClipCommentaryPlan,
    CreateStoryRequest,
    HighlightMoment,
    StoryPlan,
    StoryScene,
    SummaryBeat,
    SummaryPlan,
    TranscriptSegment,
    WordTimestamp,
)
from app.services.ai_analyzer import BaseAIProvider
from app.services.ffmpeg_service import resolve_ffmpeg_executable
from app.services.subtitle_service import SubtitleService


def _create_sample_landscape_mp4(dest: Path, duration_sec: int = 8) -> Path:
    """Create a real 1280x720 MP4 with an audio track using FFmpeg."""
    ffmpeg = resolve_ffmpeg_executable()
    cmd = [
        ffmpeg,
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={duration_sec}:size=1280x720:rate=24",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    assert proc.returncode == 0, f"Sample video creation failed: {proc.stderr}"
    return dest


class _FakeAIProvider(BaseAIProvider):
    provider_name = "gemini"

    def health_check(self) -> str:
        return "Mock Gemini OK"

    def detect_highlights(self, segments, video_duration, target_clips, language):
        return [
            HighlightMoment(
                start_time=0.0,
                end_time=min(video_duration, 5.5),
                viral_score=93,
                reason_tags=["Educational Value", "Strong Opinion"],
                hook_summary="Opens with a crisp, self-contained insight.",
                title="Why Short-Form Video Retention Starts in 2 Seconds",
                description="A concise breakdown of early viewer retention hooks.",
                hashtags=["#Shorts", "#VideoEditing", "#CreatorTips"],
                keywords=["retention", "shorts"],
            )
        ]

    def generate_summary_plan(self, segments, video_duration, language):
        return SummaryPlan(
            title="Key Takeaway Summary Short",
            description="Quick AI-narrated summary of the entire video.",
            hashtags=["#Shorts", "#Summary"],
            keywords=["retention", "captions"],
            beats=[
                SummaryBeat(
                    narration="Short form retention starts right away when captions are bold and clear.",
                    visual_start_time=0.0,
                    visual_end_time=min(video_duration, 4.5),
                )
            ],
        )

    def plan_story_scenes(self, story_prompt, scene_count, language, character_name, character_style):
        return StoryPlan(
            title="The Builder Story",
            description="Animated character story video.",
            hashtags=["#Shorts", "#StoryTime"],
            keywords=["builder", "dream"],
            scenes=[
                StoryScene(
                    id="scene_1",
                    index=1,
                    scene_title="Late Night Coding",
                    narration="Aarav starts building his first AI idea late at night.",
                    visual_description="Young builder at glowing laptop.",
                    character_name=character_name,
                    character_emotion="focused",
                    camera_motion="zoom_in",
                    mood="cyber_purple",
                ),
                StoryScene(
                    id="scene_2",
                    index=2,
                    scene_title="Breakthrough Launch",
                    narration="By morning, thousands of creators share his tool.",
                    visual_description="Celebration with bright studio glow.",
                    character_name=character_name,
                    character_emotion="happy",
                    camera_motion="zoom_out",
                    mood="golden_dawn",
                ),
            ],
        )

    def generate_clip_commentary(self, clip_title, clip_transcript, language):
        return ClipCommentaryPlan(
            intro_hook_text="Watch this key retention insight!",
            commentary_script="Here is why strong visual hooks matter in the first two seconds.",
        )


class _FakeTranscriber:
    def transcribe(self, audio_path: Path, language: str = "auto"):
        segs = [
            TranscriptSegment(
                id=1,
                start=0.2,
                end=2.6,
                text="Short form retention starts right away",
                words=[
                    WordTimestamp(word="Short", start=0.2, end=0.6),
                    WordTimestamp(word="form", start=0.6, end=1.0),
                    WordTimestamp(word="retention", start=1.0, end=1.6),
                    WordTimestamp(word="starts", start=1.6, end=2.0),
                    WordTimestamp(word="right", start=2.0, end=2.3),
                    WordTimestamp(word="away", start=2.3, end=2.6),
                ],
            ),
            TranscriptSegment(
                id=2,
                start=2.8,
                end=5.2,
                text="Keep captions bold and clear",
                words=[
                    WordTimestamp(word="Keep", start=2.8, end=3.2),
                    WordTimestamp(word="captions", start=3.2, end=3.8),
                    WordTimestamp(word="bold", start=3.8, end=4.3),
                    WordTimestamp(word="and", start=4.3, end=4.6),
                    WordTimestamp(word="clear", start=4.6, end=5.2),
                ],
            ),
        ]
        return segs, "en", "Short form retention starts right away Keep captions bold and clear"


class _FakeTTS:
    """Offline-safe deterministic WAV synthesizer for sandboxed pytest runs."""

    def synthesize(self, text: str, wav_out: Path, language: str = "en", voice_id=None):
        ffmpeg = resolve_ffmpeg_executable()
        wav_out.parent.mkdir(parents=True, exist_ok=True)
        dur = 2.0
        subprocess.run(
            [
                ffmpeg,
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"sine=frequency=440:duration={dur}",
                "-acodec",
                "pcm_s16le",
                "-ar",
                "24000",
                "-ac",
                "1",
                str(wav_out),
            ],
            capture_output=True,
            check=True,
        )
        tokens = [t for t in text.split() if t]
        step = dur / max(1, len(tokens))
        words = [
            WordTimestamp(word=t, start=round(i * step, 3), end=round((i + 1) * step, 3))
            for i, t in enumerate(tokens)
        ]
        return dur, words


@pytest.fixture()
def client():
    get_settings.cache_clear()
    app = create_app()
    with TestClient(app) as c:
        yield c


def test_health_and_settings(client: TestClient):
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["ffmpeg_available"] is True

    settings_res = client.get("/api/settings")
    assert settings_res.status_code == 200
    assert "hi" in settings_res.json()["supported_languages"]


def test_security_and_error_handling(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    # Reject invalid extension
    bad_ext = client.post(
        "/api/videos/upload",
        files={"file": ("malware.exe", b"MZ123456789012345", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400
    assert bad_ext.json()["error_code"] == "INVALID_VIDEO"

    # Reject fake mp4 bytes
    bad_magic = client.post(
        "/api/videos/upload",
        files={"file": ("fake.mp4", b"NOT_A_REAL_MP4_HEADER_12345", "video/mp4")},
    )
    assert bad_magic.status_code == 400
    assert bad_magic.json()["error_code"] == "INVALID_VIDEO"

    # Reject YouTube watch URL (ToS compliance)
    yt_res = client.post(
        "/api/videos/import-url",
        json={"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"},
    )
    assert yt_res.status_code == 403
    assert yt_res.json()["error_code"] == "UNAUTHORIZED_SOURCE"

    # Reject loopback SSRF URL
    ssrf_res = client.post(
        "/api/videos/import-url",
        json={"url": "http://127.0.0.1:8000/secret.mp4"},
    )
    assert ssrf_res.status_code == 403

    # Missing Gemini API key returns clear 400 error on test-ai endpoint
    monkeypatch.setattr(get_settings(), "gemini_api_key", "")
    test_ai_res = client.post("/api/settings/test-ai")
    assert test_ai_res.status_code == 400
    assert test_ai_res.json()["error_code"] == "MISSING_API_KEY"


def test_hindi_and_english_subtitle_generation(tmp_path: Path):
    sub_service = SubtitleService()
    segs = [
        TranscriptSegment(
            id=1,
            start=0.0,
            end=2.4,
            text="यह वीडियो क्रिएटर्स के लिए है",
            words=[
                WordTimestamp(word="यह", start=0.0, end=0.5),
                WordTimestamp(word="वीडियो", start=0.5, end=1.1, is_keyword=True),
                WordTimestamp(word="क्रिएटर्स", start=1.1, end=1.8),
                WordTimestamp(word="के", start=1.8, end=2.0),
                WordTimestamp(word="लिए", start=2.0, end=2.2),
                WordTimestamp(word="है", start=2.2, end=2.4),
            ],
        )
    ]
    ass_path = tmp_path / "hindi_test.ass"
    srt_path = tmp_path / "hindi_test.srt"
    style = CaptionStyle(
        font_family="Montserrat",
        position=CaptionPosition.BOTTOM,
        highlight_color="#A855F7",
    )
    sub_service.write_ass_and_srt(segs, style, ass_path, srt_path)

    ass_content = ass_path.read_text(encoding="utf-8")
    srt_content = srt_path.read_text(encoding="utf-8")
    assert "Nirmala UI" in ass_content  # automatic Devanagari-safe font fallback
    assert "वीडियो" in ass_content
    assert "Dialogue: 0," in ass_content
    assert "00:00:00,000 -->" in srt_content


def test_end_to_end_upload_process_edit_stream_download_cleanup(client: TestClient, tmp_path: Path):
    sample_mp4 = _create_sample_landscape_mp4(tmp_path / "sample_source.mp4", duration_sec=7)

    # Upload without auto_process so we can run pipeline deterministically with mocked AI/Whisper
    with open(sample_mp4, "rb") as f:
        upload_res = client.post(
            "/api/videos/upload",
            files={"file": ("sample_source.mp4", f, "video/mp4")},
            data={
                "project_name": "E2E Test Video",
                "language": "en",
                "target_clips": "5",
                "auto_process": "false",
            },
        )
    assert upload_res.status_code == 200, upload_res.text
    project = upload_res.json()
    project_id = project["id"]
    assert project["video_info"]["width"] == 1280
    assert project["video_info"]["height"] == 720

    try:
        from app.services.pipeline_service import PipelineService

        with (
            patch("app.services.pipeline_service.get_ai_provider", return_value=_FakeAIProvider()),
            patch(
                "app.services.pipeline_service.get_transcription_provider",
                return_value=_FakeTranscriber(),
            ),
            patch("app.services.master_shorts_service.TTSService", return_value=_FakeTTS()),
        ):
            pipeline = PipelineService()
            result = pipeline.run_pipeline(project_id)

        assert result.stage.value == "completed", result.error_message
        assert len(result.clips) == 1
        clip = result.clips[0]

        # Verify output MP4 is actually 1080x1920 vertical 9:16
        settings = get_settings()
        clip_path = settings.clips_dir / clip.video_filename
        assert clip_path.exists()
        cap = cv2.VideoCapture(str(clip_path))
        assert cap.isOpened()
        out_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        out_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cap.release()
        assert (out_w, out_h) == (1080, 1920)

        # Test Video Editor: trim, change framing & caption style, and regenerate MP4
        regen_res = client.post(
            f"/api/projects/{project_id}/clips/{clip.id}/regenerate",
            json={
                "title": "Updated Viral Hook Title",
                "start_time": 0.5,
                "end_time": 4.5,
                "framing_mode": "center",
                "caption_style": {
                    "font_family": "Poppins",
                    "font_size": 70,
                    "primary_color": "#FFFFFF",
                    "highlight_color": "#3B82F6",
                    "outline_color": "#09090B",
                    "position": "middle",
                    "uppercase": True,
                    "words_per_line": 3,
                },
            },
        )
        assert regen_res.status_code == 200, regen_res.text
        assert regen_res.json()["duration"] == 4.0
        assert regen_res.json()["title"] == "Updated Viral Hook Title"

        # Test 1-Click Copyright-Safe Transformative Mode (AI hook + commentary + procedural music)
        with (
            patch("app.services.transformative_service.get_ai_provider", return_value=_FakeAIProvider()),
            patch("app.services.transformative_service.TTSService", return_value=_FakeTTS()),
        ):
            tf_res = client.post(f"/api/projects/{project_id}/clips/{clip.id}/transformative/auto?apply=true")
        assert tf_res.status_code == 200, tf_res.text
        tf_body = tf_res.json()
        assert tf_body["transformative"]["enabled"] is True
        assert tf_body["transformative"]["intro_hook_text"] == "Watch this key retention insight!"

        # Test uploading custom voiceover audio and re-rendering in 100% royalty_free_replace mode
        voice_wav = tmp_path / "custom_voice.wav"
        ffmpeg = resolve_ffmpeg_executable()
        subprocess.run(
            [ffmpeg, "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=2", str(voice_wav)],
            capture_output=True,
            check=True,
        )
        with open(voice_wav, "rb") as vf:
            up_voice = client.post(
                f"/api/projects/{project_id}/clips/{clip.id}/transformative/voice",
                files={"audio": ("custom_voice.wav", vf, "audio/wav")},
            )
        assert up_voice.status_code == 200, up_voice.text
        assert up_voice.json()["transformative"]["voice_source"] == "recorded"

        replace_res = client.post(
            f"/api/projects/{project_id}/clips/{clip.id}/regenerate",
            json={
                "transformative": {
                    **up_voice.json()["transformative"],
                    "enabled": True,
                    "audio_mode": "royalty_free_replace",
                    "include_royalty_free_music": True,
                }
            },
        )
        assert replace_res.status_code == 200, replace_res.text
        assert replace_res.json()["transformative"]["audio_mode"] == "royalty_free_replace"

        # Test HTTP Range streaming
        stream_res = client.get(
            f"/api/projects/{project_id}/clips/{clip.id}/stream",
            headers={"Range": "bytes=0-1023"},
        )
        assert stream_res.status_code == 206
        assert len(stream_res.content) == 1024

        # Test Single Clip Download
        dl_res = client.get(f"/api/projects/{project_id}/clips/{clip.id}/download")
        assert dl_res.status_code == 200
        assert len(dl_res.content) > 5000

        # Verify both Full Ready Short & AI Summary Short were generated
        kinds = {m.kind for m in result.master_shorts}
        assert "full_ready_short" in kinds
        assert "summary_short" in kinds
        for master in result.master_shorts:
            with (
                patch("app.services.transformative_service.get_ai_provider", return_value=_FakeAIProvider()),
                patch("app.services.transformative_service.TTSService", return_value=_FakeTTS()),
            ):
                m_tf = client.post(
                    f"/api/projects/{project_id}/master/{master.id}/transformative/auto"
                )
            assert m_tf.status_code == 200, m_tf.text
            assert m_tf.json()["transformative"]["enabled"] is True

            m_stream = client.get(
                f"/api/projects/{project_id}/master/{master.id}/stream",
                headers={"Range": "bytes=0-511"},
            )
            assert m_stream.status_code == 206
            m_dl = client.get(f"/api/projects/{project_id}/master/{master.id}/download")
            assert m_dl.status_code == 200
            assert len(m_dl.content) > 5000

        # Test Download All ZIP includes clips + master_shorts
        zip_res = client.get(f"/api/projects/{project_id}/download-all")
        assert zip_res.status_code == 200
        with zipfile.ZipFile(io.BytesIO(zip_res.content)) as zf:
            names = zf.namelist()
            assert any(n.startswith("clips/") and n.endswith(".mp4") for n in names)
            assert any(n.startswith("master_shorts/") and n.endswith(".mp4") for n in names)
            assert any(n.startswith("subtitles/") and n.endswith(".srt") for n in names)
            assert "youtube_shorts_metadata.json" in names

        # Test Dashboard reflects processed video & clips
        dash_res = client.get("/api/dashboard")
        assert dash_res.status_code == 200
        assert dash_res.json()["total_videos_processed"] >= 1
        assert dash_res.json()["total_clips_generated"] >= 1
    finally:
        # Clean up test project files
        del_res = client.delete(f"/api/projects/{project_id}")
        assert del_res.status_code == 200


def test_story_studio_animated_character_video(client: TestClient):
    from app.services.story_renderer_service import StoryRendererService

    svc = StoryRendererService()
    req = CreateStoryRequest(
        title="Test Animated Story",
        story_prompt="Scene 1: Aarav builds an AI app. Scene 2: Creators love it.",
        language="en",
        voice_id="en-male",
        aspect_ratio="9:16",
        character_style="cyber_creator",
        character_name="Aarav",
        scene_count=3,
        include_bg_music=True,
    )

    from app.models.schemas import StoryProjectRecord

    story = StoryProjectRecord(
        id="story_test_001",
        title=req.title or "Test Story",
        story_prompt=req.story_prompt,
        language=req.language,
        voice_id=req.voice_id,
        aspect_ratio=req.aspect_ratio,
        character_style=req.character_style,
        character_name=req.character_name,
        include_bg_music=req.include_bg_music,
    )
    svc.save_story(story)

    try:
        with (
            patch("app.services.story_renderer_service.get_ai_provider", return_value=_FakeAIProvider()),
            patch("app.services.story_renderer_service.TTSService", return_value=_FakeTTS()),
        ):
            svc = StoryRendererService()
            done = svc.run_story_pipeline(story.id, scene_count=2, run_ai_planner=True)

        assert done.status == "completed", done.error_message
        assert len(done.scenes) == 2
        assert done.duration > 2.0

        story_path = get_settings().stories_dir / done.video_filename
        assert story_path.exists()
        cap = cv2.VideoCapture(str(story_path))
        assert cap.isOpened()
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        cap.release()
        assert (w, h) == (1080, 1920)

        stream_res = client.get(
            f"/api/stories/{story.id}/stream",
            headers={"Range": "bytes=0-1023"},
        )
        assert stream_res.status_code == 206

        dl_res = client.get(f"/api/stories/{story.id}/download")
        assert dl_res.status_code == 200
        assert len(dl_res.content) > 10000
    finally:
        del_res = client.delete(f"/api/stories/{story.id}")
        assert del_res.status_code == 200


def test_silent_video_and_separate_audio_mux_pipeline(client: TestClient, tmp_path: Path):
    ffmpeg = resolve_ffmpeg_executable()
    silent_mp4 = tmp_path / "stream.f399.mp4"
    separate_wav = tmp_path / "stream.f140.wav"

    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=6:size=1280x720:rate=24",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(silent_mp4),
        ],
        capture_output=True,
        check=True,
    )
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=6",
            "-acodec",
            "pcm_s16le",
            str(separate_wav),
        ],
        capture_output=True,
        check=True,
    )

    # 1. Silent video-only upload (like .f399.mp4) should succeed and process cleanly
    with open(silent_mp4, "rb") as f:
        up_silent = client.post(
            "/api/videos/upload",
            files={"file": ("stream.f399.mp4", f, "video/mp4")},
            data={"project_name": "Silent Stream Test", "auto_process": "false", "target_clips": "2"},
        )
    assert up_silent.status_code == 200, up_silent.text
    silent_proj = up_silent.json()
    silent_id = silent_proj["id"]
    assert silent_proj["video_info"]["has_audio"] is False

    try:
        from app.services.pipeline_service import PipelineService

        with (
            patch("app.services.pipeline_service.get_ai_provider", return_value=_FakeAIProvider()),
            patch("app.services.master_shorts_service.TTSService", return_value=_FakeTTS()),
        ):
            completed = PipelineService().run_pipeline(silent_id)
        assert completed.stage.value == "completed", completed.error_message
        assert len(completed.clips) >= 1
        assert len(completed.master_shorts) >= 1
    finally:
        assert client.delete(f"/api/projects/{silent_id}").status_code == 200

    # 2. Video-only + separate audio track upload should mux cleanly with has_audio=True
    with open(silent_mp4, "rb") as vf, open(separate_wav, "rb") as af:
        up_muxed = client.post(
            "/api/videos/upload",
            files={
                "file": ("stream.f399.mp4", vf, "video/mp4"),
                "audio_file": ("stream.f140.wav", af, "audio/wav"),
            },
            data={"project_name": "Muxed Stream Test", "auto_process": "false"},
        )
    assert up_muxed.status_code == 200, up_muxed.text
    muxed_proj = up_muxed.json()
    muxed_id = muxed_proj["id"]
    try:
        assert muxed_proj["video_info"]["has_audio"] is True
    finally:
        assert client.delete(f"/api/projects/{muxed_id}").status_code == 200


def test_ffmpeg_render_tier_fallbacks_and_non_speech_audio(client: TestClient, tmp_path: Path):
    from app.models.schemas import FramingMode
    from app.services.ffmpeg_service import FFmpegService

    ffmpeg = resolve_ffmpeg_executable()
    silent_mp4 = tmp_path / "no_audio.mp4"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=duration=4:size=1280x720:rate=24",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(silent_mp4),
        ],
        capture_output=True,
        check=True,
    )

    # Deliberately claim has_audio=True on a video with no audio stream:
    # Tier 0 & Tier 1 fail on [0:a], and Tier 2 bulletproof fallback must produce a 1080x1920 clip.
    out_clip = tmp_path / "fallback_out.mp4"
    FFmpegService().render_vertical_clip(
        source_video=silent_mp4,
        output_clip=out_clip,
        start_time=0.0,
        end_time=3.5,
        source_width=1280,
        source_height=720,
        framing_mode=FramingMode.FIT_BLUR,
        include_bgm=True,
        has_audio=True,
    )
    assert out_clip.exists() and out_clip.stat().st_size > 5000
    cap = cv2.VideoCapture(str(out_clip))
    assert cap.isOpened()
    assert (int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))) == (1080, 1920)
    cap.release()

    # Audio-bearing video must keep its audio stream cleanly (even when Tier 0 polish falls back)
    audio_mp4 = _create_sample_landscape_mp4(tmp_path / "with_audio.mp4", duration_sec=4)
    out_audio_clip = tmp_path / "audio_kept.mp4"
    svc = FFmpegService()
    svc.render_vertical_clip(
        source_video=audio_mp4,
        output_clip=out_audio_clip,
        start_time=0.5,
        end_time=3.5,
        source_width=1280,
        source_height=720,
        framing_mode=FramingMode.FIT_BLUR,
        include_bgm=True,
        has_audio=True,
    )
    assert out_audio_clip.exists() and svc.has_audio_stream(out_audio_clip) is True

    # Duration rule check: clips from long videos stay in 15s..40s range
    from app.services.ai_analyzer import _snap_to_sentence_boundaries

    long_segs = [TranscriptSegment(id=i + 1, start=i * 5.0, end=(i + 1) * 5.0, text=f"Line {i}") for i in range(24)]
    long_moments = [
        HighlightMoment(
            start_time=5.0,
            end_time=95.0,
            viral_score=90,
            reason_tags=["Storytelling"],
            hook_summary="Test",
            title="Long moment capped at 40s",
            description="Test",
            hashtags=["#Shorts"],
            keywords=["line"],
        ),
        HighlightMoment(
            start_time=50.0,
            end_time=56.0,
            viral_score=85,
            reason_tags=["Storytelling"],
            hook_summary="Test",
            title="Short moment extended to 15s",
            description="Test",
            hashtags=["#Shorts"],
            keywords=["line"],
        ),
    ]
    snapped = _snap_to_sentence_boundaries(long_moments, long_segs, video_duration=120.0)
    assert all(15.0 <= (m.end_time - m.start_time) <= 40.0 for m in snapped)

    # Viral caption upgrades: no orphan "-workers" 1-word trailing chunk, bold defaults, and AI proofreading
    from app.services.ai_analyzer import _apply_proofread_lines

    default_cap = CaptionStyle()
    assert default_cap.font_size == 78
    assert default_cap.highlight_color == "#FACC15"

    hyphen_segs = [
        TranscriptSegment(
            id=1,
            start=0.0,
            end=2.5,
            text="Doom huts to chala co- -workers",
            words=[
                WordTimestamp(word="Doom", start=0.0, end=0.5),
                WordTimestamp(word="huts", start=0.5, end=0.9),
                WordTimestamp(word="to", start=0.9, end=1.2),
                WordTimestamp(word="chala", start=1.2, end=1.7),
                WordTimestamp(word="co-", start=1.7, end=2.0),
                WordTimestamp(word="-workers", start=2.0, end=2.5),
            ],
        )
    ]
    cleaned = _apply_proofread_lines(hyphen_segs, ["Doom hurts T'Challa co-workers"], keywords=["Doom", "T'Challa"])
    assert "T'Challa" in cleaned[0].text
    srt_out = tmp_path / "proofread.srt"
    ass_out = tmp_path / "proofread.ass"
    SubtitleService().write_ass_and_srt(cleaned, default_cap, ass_out, srt_out)
    srt_txt = srt_out.read_text(encoding="utf-8")
    assert "co-workers" in srt_txt
    # Should not have a lone 1-word trailing cue
    cues = [b.strip().splitlines()[-1] for b in srt_txt.strip().split("\n\n") if b.strip()]
    assert all(len(c.split()) >= 2 for c in cues)
