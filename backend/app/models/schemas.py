from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class ProcessingStage(str, Enum):
    QUEUED = "queued"
    EXTRACTING_AUDIO = "extracting_audio"
    TRANSCRIBING = "transcribing"
    ANALYZING_HIGHLIGHTS = "analyzing_highlights"
    GENERATING_CLIPS = "generating_clips"
    COMPLETED = "completed"
    FAILED = "failed"


class FramingMode(str, Enum):
    FIT_BLUR = "fit_blur"
    SPLIT_STACK = "split_stack"
    AUTO = "auto"
    CENTER = "center"
    LEFT = "left"
    RIGHT = "right"
    CUSTOM = "custom"


class CaptionPosition(str, Enum):
    TOP = "top"
    MIDDLE = "middle"
    BOTTOM = "bottom"


class WordTimestamp(BaseModel):
    word: str
    start: float
    end: float
    is_keyword: bool = False


class TranscriptSegment(BaseModel):
    id: int
    start: float
    end: float
    text: str
    words: List[WordTimestamp] = Field(default_factory=list)


class CaptionStyle(BaseModel):
    font_family: str = "Montserrat"
    font_size: int = Field(default=78, ge=28, le=120)
    primary_color: str = "#FFFFFF"
    highlight_color: str = "#FACC15"
    outline_color: str = "#000000"
    position: CaptionPosition = CaptionPosition.BOTTOM
    uppercase: bool = False
    words_per_line: int = Field(default=3, ge=2, le=8)


class HighlightMoment(BaseModel):
    start_time: float
    end_time: float
    viral_score: int = Field(ge=1, le=100)
    reason_tags: List[str] = Field(default_factory=list)
    hook_summary: str = ""
    title: str
    description: str
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)


class TransformativeSettings(BaseModel):
    enabled: bool = False
    audio_mode: str = "commentary_mix"  # original | commentary_mix | royalty_free_replace
    voice_source: str = "ai"  # ai | recorded
    voice_id: str = "en-male"
    commentary_text: str = ""
    intro_hook_text: str = ""
    include_royalty_free_music: bool = True
    recorded_audio_filename: str = ""


class ClipCommentaryPlan(BaseModel):
    intro_hook_text: str
    commentary_script: str


class ClipMetadata(BaseModel):
    id: str
    index: int
    title: str
    description: str
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    viral_score: int = Field(default=85, ge=1, le=100)
    reason_tags: List[str] = Field(default_factory=list)
    hook_summary: str = ""
    start_time: float
    end_time: float
    duration: float
    framing_mode: FramingMode = FramingMode.FIT_BLUR
    custom_focus_x: float = Field(default=0.5, ge=0.0, le=1.0)
    split_left_x: float = Field(default=0.25, ge=0.0, le=1.0)
    split_right_x: float = Field(default=0.75, ge=0.0, le=1.0)
    transition_style: str = "smooth_dissolve"  # smooth_dissolve | slide_up | zoom_whip | none
    music_preset: str = "trending_lofi"        # trending_lofi | emotional_piano | cinematic_focus | custom | none
    music_volume: float = Field(default=0.28, ge=0.0, le=0.65)
    custom_music_filename: str = ""
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)
    subtitle_segments: List[TranscriptSegment] = Field(default_factory=list)
    transformative: TransformativeSettings = Field(default_factory=TransformativeSettings)
    video_filename: str = ""
    subtitle_filename: str = ""
    status: str = "ready"
    error_message: Optional[str] = None
    updated_at: str = Field(default_factory=utc_now_iso)


class VideoInfo(BaseModel):
    filename: str
    original_name: str
    size_bytes: int
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool = True
    watermark_boxes: Optional[List[List[int]]] = None


class ProjectRecord(BaseModel):
    id: str
    name: str
    source_type: str  # "upload" | "url"
    source_url: Optional[str] = None
    language: str = "auto"  # "auto" | "en" | "hi"
    detected_language: Optional[str] = None
    target_clips: int = 6
    auto_copyright_safe: bool = False
    stage: ProcessingStage = ProcessingStage.QUEUED
    progress: int = Field(default=0, ge=0, le=100)
    status_message: str = "Ready to process"
    error_message: Optional[str] = None
    video_info: Optional[VideoInfo] = None
    transcript: List[TranscriptSegment] = Field(default_factory=list)
    full_transcript_text: str = ""
    clips: List[ClipMetadata] = Field(default_factory=list)
    master_shorts: List["MasterShort"] = Field(default_factory=list)
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class SummaryBeat(BaseModel):
    narration: str
    visual_start_time: float
    visual_end_time: float


class SummaryPlan(BaseModel):
    title: str
    description: str
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    beats: List[SummaryBeat] = Field(default_factory=list)


class MasterShort(BaseModel):
    id: str
    kind: str  # "full_ready_short" | "summary_short"
    badge: str
    title: str
    description: str
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    script_text: str = ""
    duration: float = 0.0
    video_filename: str = ""
    subtitle_filename: str = ""
    subtitle_segments: List[TranscriptSegment] = Field(default_factory=list)
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)
    transformative: TransformativeSettings = Field(default_factory=TransformativeSettings)
    updated_at: str = Field(default_factory=utc_now_iso)


class StoryScene(BaseModel):
    id: str
    index: int
    scene_title: str
    narration: str
    visual_description: str
    character_name: str = "Aria"
    character_emotion: str = "focused"  # happy | focused | surprised | determined | excited | serious
    camera_motion: str = "zoom_in"  # zoom_in | zoom_out | pan_left | pan_right
    mood: str = "cyber_purple"  # cyber_purple | warm_sunset | noir_dark | emerald_tech | golden_dawn
    environment: str = "auto"  # auto | night_desk | village_sunrise | city_skyline | stage_spotlight | tech_lab | farm_field | stormy_road
    pose: str = "talking_gesture"  # talking_gesture | typing_laptop | walking_forward | celebrating | thinking_chin | presenting_chart
    duration: float = 0.0
    custom_image_filename: str = ""
    subtitle_segments: List[TranscriptSegment] = Field(default_factory=list)


class StoryPlan(BaseModel):
    title: str
    description: str
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    scenes: List[StoryScene] = Field(default_factory=list)


class StoryProjectRecord(BaseModel):
    id: str
    title: str
    story_prompt: str
    language: str = "en"
    voice_id: str = "en-male"
    aspect_ratio: str = "9:16"  # "9:16" | "16:9"
    character_style: str = "3d_avatar"  # 3d_avatar | anime_hero | cyber_creator | minimal_narrator
    character_name: str = "Aarav"
    character_face_filename: str = ""
    include_bg_music: bool = True
    caption_style: CaptionStyle = Field(default_factory=CaptionStyle)
    status: str = "queued"  # queued | planning | generating_assets | rendering | completed | failed
    progress: int = 0
    status_message: str = "Queued for AI story generation"
    error_message: Optional[str] = None
    description: str = ""
    hashtags: List[str] = Field(default_factory=list)
    keywords: List[str] = Field(default_factory=list)
    scenes: List[StoryScene] = Field(default_factory=list)
    video_filename: str = ""
    duration: float = 0.0
    created_at: str = Field(default_factory=utc_now_iso)
    updated_at: str = Field(default_factory=utc_now_iso)


class CreateStoryRequest(BaseModel):
    title: Optional[str] = None
    story_prompt: str
    language: str = "en"
    voice_id: str = "en-male"
    aspect_ratio: str = "9:16"
    character_style: str = "3d_avatar"
    character_name: str = "Aarav"
    scene_count: int = Field(default=5, ge=3, le=10)
    include_bg_music: bool = True
    caption_style: Optional[CaptionStyle] = None


class UpdateStoryRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    hashtags: Optional[List[str]] = None
    voice_id: Optional[str] = None
    aspect_ratio: Optional[str] = None
    character_style: Optional[str] = None
    character_name: Optional[str] = None
    include_bg_music: Optional[bool] = None
    caption_style: Optional[CaptionStyle] = None
    scenes: Optional[List[StoryScene]] = None


class URLImportRequest(BaseModel):
    url: str
    project_name: Optional[str] = None
    language: str = "auto"
    target_clips: int = Field(default=6, ge=1, le=10)
    auto_copyright_safe: bool = False


class ProcessProjectRequest(BaseModel):
    language: Optional[str] = None
    target_clips: Optional[int] = Field(default=None, ge=1, le=10)
    auto_copyright_safe: Optional[bool] = None


class EditClipRequest(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    hashtags: Optional[List[str]] = None
    keywords: Optional[List[str]] = None
    start_time: Optional[float] = Field(default=None, ge=0.0)
    end_time: Optional[float] = Field(default=None, gt=0.0)
    framing_mode: Optional[FramingMode] = None
    custom_focus_x: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    transition_style: Optional[str] = None
    music_preset: Optional[str] = None
    music_volume: Optional[float] = Field(default=None, ge=0.0, le=0.65)
    caption_style: Optional[CaptionStyle] = None
    subtitle_segments: Optional[List[TranscriptSegment]] = None
    transformative: Optional[TransformativeSettings] = None


class DashboardStats(BaseModel):
    total_videos_processed: int
    total_clips_generated: int
    active_jobs: int
    avg_viral_score: float
    recent_projects: List[ProjectRecord]
    processing_history: List[ProjectRecord]


class SettingsStatusResponse(BaseModel):
    ai_provider: str
    gemini_configured: bool
    gemini_model: str
    openai_configured: bool
    whisper_provider: str
    whisper_model: str
    youtube_api_configured: bool
    ffmpeg_available: bool
    ffmpeg_path: str
    free_disk_mb: float
    max_upload_size_mb: int
    supported_languages: List[str]
