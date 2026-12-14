from __future__ import annotations

import io
import json
import uuid
import zipfile
from email.utils import formatdate
from pathlib import Path
from typing import Iterator, Optional

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.core.config import get_settings
from app.core.exceptions import (
    FileTooLargeError,
    InvalidVideoError,
    ProjectNotFoundError,
    ViralCutError,
)
from app.core.security import (
    safe_resolve_child,
    sanitize_filename,
    validate_audio_extension,
    validate_video_extension,
    validate_video_magic_bytes,
)
from app.models.schemas import (
    ClipMetadata,
    CreateStoryRequest,
    DashboardStats,
    EditClipRequest,
    MasterShort,
    ProcessingStage,
    ProcessProjectRequest,
    ProjectRecord,
    SettingsStatusResponse,
    StoryProjectRecord,
    TransformativeSettings,
    UpdateStoryRequest,
    URLImportRequest,
    utc_now_iso,
)
from app.services.ai_analyzer import get_ai_provider
from app.services.ffmpeg_service import FFmpegService, resolve_ffmpeg_executable
from app.services.pipeline_service import PipelineService
from app.services.storage_service import StorageService
from app.services.story_renderer_service import StoryRendererService
from app.services.transformative_service import TransformativeClipService
from app.services.url_import_service import URLImportService

router = APIRouter(prefix="/api", tags=["ViralCut AI"])


_STREAM_OPEN_END_CHUNK = 2 * 1024 * 1024  # 2 MB cap per open-ended browser range request


def _stream_file_range(
    path: Path, request: Request, inline_filename: str | None = None
) -> StreamingResponse | FileResponse | Response:
    """Serve MP4 video with RFC-compliant HTTP 206 range, ETag, HEAD, and Vite-proxy-safe chunking."""
    stat = path.stat()
    file_size = stat.st_size
    etag = f'"{stat.st_mtime_ns}-{file_size}"'
    last_mod = formatdate(stat.st_mtime, usegmt=True)
    safe_name = sanitize_filename(inline_filename or path.name)
    base_headers = {
        "Accept-Ranges": "bytes",
        "ETag": etag,
        "Last-Modified": last_mod,
        "Cache-Control": "no-cache",
        "Content-Disposition": f'inline; filename="{safe_name}"',
    }

    if request.method == "HEAD":
        return Response(
            status_code=200,
            media_type="video/mp4",
            headers={**base_headers, "Content-Length": str(file_size)},
        )

    range_header = request.headers.get("range")
    if_range = request.headers.get("if-range")
    if if_range and if_range.strip() not in {etag, last_mod}:
        range_header = None

    if not range_header:
        return FileResponse(path, media_type="video/mp4", headers=base_headers)

    range_spec = range_header.strip().replace("bytes=", "")
    parts = range_spec.split("-")
    open_ended = len(parts) < 2 or not parts[1].strip()
    try:
        start = int(parts[0]) if parts[0] else 0
        if open_ended:
            end = min(file_size - 1, start + _STREAM_OPEN_END_CHUNK - 1)
        else:
            end = int(parts[1])
    except ValueError as exc:
        raise HTTPException(status_code=416, detail="Invalid byte range header") from exc

    start = max(0, start)
    end = min(file_size - 1, end)
    if start > end or start >= file_size:
        raise HTTPException(status_code=416, detail="Requested range not satisfiable")

    chunk_len = end - start + 1

    def iter_bytes() -> Iterator[bytes]:
        with open(path, "rb") as f:
            f.seek(start)
            remaining = chunk_len
            while remaining > 0:
                buf = f.read(min(1024 * 256, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                yield buf

    headers = {
        **base_headers,
        "Content-Range": f"bytes {start}-{end}/{file_size}",
        "Content-Length": str(chunk_len),
    }
    return StreamingResponse(iter_bytes(), status_code=206, media_type="video/mp4", headers=headers)


@router.get("/health")
def health_check():
    settings = get_settings()
    storage = StorageService(settings)
    ffmpeg_path = ""
    ffmpeg_ok = False
    try:
        ffmpeg_path = resolve_ffmpeg_executable()
        ffmpeg_ok = True
    except Exception:
        ffmpeg_ok = False

    return {
        "status": "ok",
        "ffmpeg_available": ffmpeg_ok,
        "ffmpeg_path": ffmpeg_path,
        "ai_provider": settings.ai_provider,
        "ai_key_configured": bool(
            settings.gemini_api_key and settings.gemini_api_key != "your_gemini_api_key_here"
        )
        if settings.ai_provider == "gemini"
        else bool(settings.openai_api_key),
        "whisper_provider": settings.whisper_provider,
        "free_disk_mb": storage.get_free_disk_mb(),
    }


@router.get("/dashboard", response_model=DashboardStats)
def get_dashboard():
    storage = StorageService()
    projects = storage.list_projects()
    completed = [p for p in projects if p.stage == ProcessingStage.COMPLETED]
    active = [
        p
        for p in projects
        if p.stage
        not in {ProcessingStage.COMPLETED, ProcessingStage.FAILED, ProcessingStage.QUEUED}
    ]
    all_clips = [c for p in projects for c in p.clips]
    avg_score = (
        round(sum(c.viral_score for c in all_clips) / len(all_clips), 1)
        if all_clips
        else 0.0
    )
    return DashboardStats(
        total_videos_processed=len(completed),
        total_clips_generated=len(all_clips),
        active_jobs=len(active),
        avg_viral_score=avg_score,
        recent_projects=projects[:6],
        processing_history=projects[:25],
    )


@router.get("/projects", response_model=list[ProjectRecord])
def list_projects():
    return StorageService().list_projects()


@router.get("/projects/{project_id}", response_model=ProjectRecord)
def get_project(project_id: str):
    return StorageService().get_project(project_id)


@router.delete("/projects/{project_id}")
def delete_project(project_id: str):
    StorageService().delete_project(project_id)
    return {"deleted": True, "project_id": project_id}


@router.delete("/projects")
def delete_all_projects():
    deleted_count = StorageService().delete_all_projects()
    return {"deleted": True, "deleted_count": deleted_count}


@router.post("/videos/upload", response_model=ProjectRecord)
async def upload_video(
    file: UploadFile = File(...),
    audio_file: Optional[UploadFile] = File(default=None),
    project_name: str = Form(default=""),
    language: str = Form(default="auto"),
    target_clips: int = Form(default=6),
    auto_process: bool = Form(default=True),
    auto_copyright_safe: bool = Form(default=False),
):
    settings = get_settings()
    storage = StorageService(settings)
    storage.ensure_sufficient_storage()

    original_name = file.filename or "upload.mp4"
    ext = validate_video_extension(original_name)
    safe_name = sanitize_filename(original_name)
    stored_filename = f"{uuid.uuid4().hex}_{safe_name}"
    dest_path = safe_resolve_child(settings.uploads_dir, settings.uploads_dir / stored_filename)

    total_bytes = 0
    first_chunk = b""
    temp_audio_path: Optional[Path] = None
    try:
        with open(dest_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024 * 8)
                if not chunk:
                    break
                if not first_chunk:
                    first_chunk = chunk[:64]
                total_bytes += len(chunk)
                if total_bytes > settings.max_upload_bytes:
                    raise FileTooLargeError(
                        f"File '{original_name}' exceeds maximum upload size of {settings.max_upload_size_mb} MB."
                    )
                out.write(chunk)

        validate_video_magic_bytes(first_chunk, ext)
        ffmpeg = FFmpegService()

        if audio_file is not None and audio_file.filename:
            audio_ext = validate_audio_extension(audio_file.filename)
            temp_audio_path = settings.temp_dir / f"up_audio_{uuid.uuid4().hex}{audio_ext}"
            temp_audio_path.parent.mkdir(parents=True, exist_ok=True)
            audio_bytes = 0
            with open(temp_audio_path, "wb") as aout:
                while True:
                    achunk = await audio_file.read(1024 * 1024 * 4)
                    if not achunk:
                        break
                    audio_bytes += len(achunk)
                    if total_bytes + audio_bytes > settings.max_upload_bytes:
                        raise FileTooLargeError(
                            f"Combined video + audio upload exceeds maximum size of {settings.max_upload_size_mb} MB."
                        )
                    aout.write(achunk)

            merged_path = dest_path if dest_path.suffix.lower() == ".mp4" else dest_path.with_suffix(".mp4")
            ffmpeg.mux_video_and_audio(dest_path, temp_audio_path, merged_path)
            if merged_path != dest_path:
                dest_path.unlink(missing_ok=True)
                dest_path = merged_path

        video_info = ffmpeg.probe_video(dest_path, original_name=original_name)
    except ViralCutError:
        dest_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        raise InvalidVideoError(f"Failed to process uploaded video: {exc}") from exc
    finally:
        if temp_audio_path is not None:
            temp_audio_path.unlink(missing_ok=True)

    clamped_clips = max(1, min(settings.target_clips_max, target_clips))
    project = ProjectRecord(
        id=uuid.uuid4().hex[:12],
        name=project_name.strip() or Path(original_name).stem,
        source_type="upload",
        language=language if language in {"auto", "en", "hi"} else "auto",
        target_clips=clamped_clips,
        auto_copyright_safe=auto_copyright_safe,
        stage=ProcessingStage.QUEUED,
        progress=5,
        status_message=(
            "Upload validated. Queued for AI processing..."
            if video_info.has_audio
            else "Video-only upload validated. Queued for AI visual scene analysis..."
        ),
        video_info=video_info,
    )
    storage.save_project(project)

    if auto_process:
        PipelineService(settings).start_background_processing(project.id)

    return project


@router.post("/videos/import-url", response_model=ProjectRecord)
def import_video_url(payload: URLImportRequest):
    settings = get_settings()
    storage = StorageService(settings)
    storage.ensure_sufficient_storage()

    importer = URLImportService(settings)
    dest_path, safe_name = importer.import_from_url(payload.url, settings.uploads_dir)
    try:
        video_info = FFmpegService().probe_video(dest_path, original_name=safe_name)
    except ViralCutError:
        dest_path.unlink(missing_ok=True)
        raise

    project = ProjectRecord(
        id=uuid.uuid4().hex[:12],
        name=(payload.project_name or "").strip() or Path(safe_name).stem,
        source_type="url",
        source_url=payload.url,
        language=payload.language if payload.language in {"auto", "en", "hi"} else "auto",
        target_clips=max(1, min(settings.target_clips_max, payload.target_clips)),
        auto_copyright_safe=payload.auto_copyright_safe,
        stage=ProcessingStage.QUEUED,
        progress=5,
        status_message="Authorized URL imported. Queued for AI processing...",
        video_info=video_info,
    )
    storage.save_project(project)
    PipelineService(settings).start_background_processing(project.id)
    return project


@router.post("/projects/{project_id}/process", response_model=ProjectRecord)
def process_project(project_id: str, payload: ProcessProjectRequest | None = None):
    settings = get_settings()
    storage = StorageService(settings)
    project = storage.get_project(project_id)

    if payload:
        if payload.language in {"auto", "en", "hi"}:
            project.language = payload.language
        if payload.target_clips is not None:
            project.target_clips = max(1, min(settings.target_clips_max, payload.target_clips))
        if payload.auto_copyright_safe is not None:
            project.auto_copyright_safe = payload.auto_copyright_safe

    project.stage = ProcessingStage.QUEUED
    project.progress = 5
    project.error_message = None
    project.status_message = "Re-queued for AI video analysis..."
    storage.save_project(project)
    PipelineService(settings).start_background_processing(project.id)
    return project


@router.post("/projects/{project_id}/make-full-screen", response_model=ProjectRecord)
def make_project_full_screen(project_id: str):
    return PipelineService().make_project_full_screen(project_id)


@router.post("/projects/{project_id}/optimize-viral", response_model=ProjectRecord)
def optimize_project_viral(project_id: str):
    return PipelineService().optimize_project_viral_rules(project_id)


@router.patch("/projects/{project_id}/clips/{clip_id}", response_model=ClipMetadata)
def update_clip_metadata(project_id: str, clip_id: str, edit: EditClipRequest):
    return PipelineService().update_and_regenerate_clip(
        project_id=project_id,
        clip_id=clip_id,
        edit=edit,
        rerender_video=False,
    )


@router.post("/projects/{project_id}/clips/{clip_id}/regenerate", response_model=ClipMetadata)
def regenerate_clip(project_id: str, clip_id: str, edit: EditClipRequest):
    return PipelineService().update_and_regenerate_clip(
        project_id=project_id,
        clip_id=clip_id,
        edit=edit,
        rerender_video=True,
    )


@router.post("/projects/{project_id}/clips/{clip_id}/transformative/auto", response_model=ClipMetadata)
def auto_make_clip_transformative(project_id: str, clip_id: str, apply: bool = True):
    settings = get_settings()
    storage = StorageService(settings)
    project = storage.get_project(project_id)
    clip = next((c for c in project.clips if c.id == clip_id), None)
    if not clip:
        raise ProjectNotFoundError("Clip not found.")

    svc = TransformativeClipService(settings)
    plan_settings = svc.generate_auto_plan(project, clip)
    clip.transformative = plan_settings

    if apply:
        storage.ensure_sufficient_storage()
        svc.render_transformative_clip(project, clip)

    clip.updated_at = utc_now_iso()
    storage.save_project(project)
    return clip


ALLOWED_MUSIC_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".webm"}


@router.post("/projects/{project_id}/clips/{clip_id}/music", response_model=ClipMetadata)
async def upload_clip_music(project_id: str, clip_id: str, audio: UploadFile = File(...)):
    settings = get_settings()
    storage = StorageService(settings)
    project = storage.get_project(project_id)
    clip = next((c for c in project.clips if c.id == clip_id), None)
    if not clip:
        raise ProjectNotFoundError("Clip not found.")

    ext = Path(audio.filename or "song.mp3").suffix.lower()
    if ext not in ALLOWED_MUSIC_EXTENSIONS:
        raise InvalidVideoError(
            f"Unsupported music format '{ext}'. Supported: {', '.join(sorted(ALLOWED_MUSIC_EXTENSIONS))}."
        )

    data = await audio.read()
    if len(data) < 500:
        raise InvalidVideoError("Uploaded music file is empty.")
    if len(data) > 25 * 1024 * 1024:
        raise FileTooLargeError("Custom song file must be under 25 MB.")

    if clip.custom_music_filename:
        safe_resolve_child(
            settings.audio_dir, settings.audio_dir / clip.custom_music_filename
        ).unlink(missing_ok=True)

    filename = f"{project.id}_{clip.id}_bgm_{uuid.uuid4().hex[:6]}{ext}"
    dest = safe_resolve_child(settings.audio_dir, settings.audio_dir / filename)
    dest.write_bytes(data)

    clip.music_preset = "custom"
    clip.custom_music_filename = filename
    clip.updated_at = utc_now_iso()
    storage.save_project(project)
    return clip


ALLOWED_VOICE_EXTENSIONS = {".webm", ".wav", ".mp3", ".m4a", ".ogg"}


@router.post("/projects/{project_id}/clips/{clip_id}/transformative/voice", response_model=ClipMetadata)
async def upload_clip_voiceover(project_id: str, clip_id: str, audio: UploadFile = File(...)):
    settings = get_settings()
    storage = StorageService(settings)
    project = storage.get_project(project_id)
    clip = next((c for c in project.clips if c.id == clip_id), None)
    if not clip:
        raise ProjectNotFoundError("Clip not found.")

    ext = Path(audio.filename or "voice.webm").suffix.lower()
    if ext not in ALLOWED_VOICE_EXTENSIONS:
        raise InvalidVideoError(
            f"Unsupported audio format '{ext}'. Supported: {', '.join(sorted(ALLOWED_VOICE_EXTENSIONS))}."
        )

    data = await audio.read()
    if len(data) < 500:
        raise InvalidVideoError("Recorded voice audio is empty.")
    if len(data) > 25 * 1024 * 1024:
        raise FileTooLargeError("Voiceover audio must be under 25 MB.")

    # Clean old recorded audio if present
    if clip.transformative.recorded_audio_filename:
        safe_resolve_child(
            settings.audio_dir, settings.audio_dir / clip.transformative.recorded_audio_filename
        ).unlink(missing_ok=True)

    filename = f"{project.id}_{clip.id}_rec_{uuid.uuid4().hex[:6]}{ext}"
    dest = safe_resolve_child(settings.audio_dir, settings.audio_dir / filename)
    dest.write_bytes(data)

    clip.transformative.enabled = True
    clip.transformative.voice_source = "recorded"
    clip.transformative.recorded_audio_filename = filename
    clip.transformative.audio_mode = "commentary_mix" if clip.transformative.audio_mode == "original" else clip.transformative.audio_mode
    clip.updated_at = utc_now_iso()
    storage.save_project(project)
    return clip


@router.api_route("/projects/{project_id}/clips/{clip_id}/stream", methods=["GET", "HEAD"])
def stream_clip(project_id: str, clip_id: str, request: Request):
    settings = get_settings()
    project = StorageService(settings).get_project(project_id)
    clip = next((c for c in project.clips if c.id == clip_id), None)
    if not clip or not clip.video_filename:
        raise ProjectNotFoundError("Clip video file not found.")
    clip_path = safe_resolve_child(settings.clips_dir, settings.clips_dir / clip.video_filename)
    if not clip_path.exists():
        raise ProjectNotFoundError("Clip MP4 file no longer exists on disk.")
    return _stream_file_range(clip_path, request, inline_filename=f"{clip.index:02d}_{clip.title}.mp4")


@router.api_route("/projects/{project_id}/clips/{clip_id}/download", methods=["GET", "HEAD"])
def download_clip(project_id: str, clip_id: str):
    settings = get_settings()
    project = StorageService(settings).get_project(project_id)
    clip = next((c for c in project.clips if c.id == clip_id), None)
    if not clip or not clip.video_filename:
        raise ProjectNotFoundError("Clip video file not found.")
    clip_path = safe_resolve_child(settings.clips_dir, settings.clips_dir / clip.video_filename)
    if not clip_path.exists():
        raise ProjectNotFoundError("Clip MP4 file does not exist.")
    safe_dl_name = sanitize_filename(f"{clip.index:02d}_{clip.title}.mp4")
    return FileResponse(
        clip_path,
        media_type="video/mp4",
        filename=safe_dl_name,
        headers={"Cache-Control": "no-store", "Accept-Ranges": "bytes"},
    )


@router.get("/projects/{project_id}/download-all")
def download_all_clips_zip(project_id: str):
    settings = get_settings()
    project = StorageService(settings).get_project(project_id)
    if not project.clips:
        raise InvalidVideoError("No generated clips are available to download for this project.")

    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        metadata_export = []
        for clip in project.clips:
            if clip.video_filename:
                clip_path = safe_resolve_child(
                    settings.clips_dir, settings.clips_dir / clip.video_filename
                )
                if clip_path.exists():
                    dl_name = sanitize_filename(f"{clip.index:02d}_{clip.title}.mp4")
                    zf.write(clip_path, arcname=f"clips/{dl_name}")

            if clip.subtitle_filename:
                srt_path = safe_resolve_child(
                    settings.subtitles_dir,
                    (settings.subtitles_dir / clip.subtitle_filename).with_suffix(".srt"),
                )
                if srt_path.exists():
                    zf.write(
                        srt_path,
                        arcname=f"subtitles/{sanitize_filename(f'{clip.index:02d}_{clip.title}.srt')}",
                    )

            metadata_export.append(
                {
                    "index": clip.index,
                    "title": clip.title,
                    "description": clip.description,
                    "hashtags": clip.hashtags,
                    "keywords": clip.keywords,
                    "viral_score": clip.viral_score,
                    "duration_sec": clip.duration,
                }
            )

        for m in project.master_shorts:
            if m.video_filename:
                m_path = safe_resolve_child(settings.clips_dir, settings.clips_dir / m.video_filename)
                if m_path.exists():
                    zf.write(m_path, arcname=f"master_shorts/{sanitize_filename(f'{m.kind}_{m.title}.mp4')}")

        zf.writestr("youtube_shorts_metadata.json", json.dumps(metadata_export, indent=2))

    zip_buffer.seek(0)
    zip_name = sanitize_filename(f"{project.name}_shorts_bundle.zip")
    return StreamingResponse(
        zip_buffer,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{zip_name}"'},
    )


@router.api_route("/projects/{project_id}/master/{master_id}/stream", methods=["GET", "HEAD"])
def stream_master_short(project_id: str, master_id: str, request: Request):
    settings = get_settings()
    project = StorageService(settings).get_project(project_id)
    item = next((m for m in project.master_shorts if m.id == master_id), None)
    if not item or not item.video_filename:
        raise ProjectNotFoundError("Master Short video file not found.")
    path = safe_resolve_child(settings.clips_dir, settings.clips_dir / item.video_filename)
    if not path.exists():
        raise ProjectNotFoundError("Master Short MP4 no longer exists on disk.")
    return _stream_file_range(path, request, inline_filename=f"{item.kind}_{item.title}.mp4")


@router.api_route("/projects/{project_id}/master/{master_id}/download", methods=["GET", "HEAD"])
def download_master_short(project_id: str, master_id: str):
    settings = get_settings()
    project = StorageService(settings).get_project(project_id)
    item = next((m for m in project.master_shorts if m.id == master_id), None)
    if not item or not item.video_filename:
        raise ProjectNotFoundError("Master Short video file not found.")
    path = safe_resolve_child(settings.clips_dir, settings.clips_dir / item.video_filename)
    if not path.exists():
        raise ProjectNotFoundError("Master Short MP4 does not exist.")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=sanitize_filename(f"{item.kind}_{item.title}.mp4"),
        headers={"Cache-Control": "no-store", "Accept-Ranges": "bytes"},
    )


@router.post("/projects/{project_id}/master/{master_id}/transformative/auto", response_model=MasterShort)
def auto_make_master_transformative(project_id: str, master_id: str, audio_mode: str = ""):
    settings = get_settings()
    storage = StorageService(settings)
    project = storage.get_project(project_id)
    item = next((m for m in project.master_shorts if m.id == master_id), None)
    if not item:
        raise ProjectNotFoundError("Master Short not found.")

    svc = TransformativeClipService(settings)
    plan_settings = svc.generate_auto_master_plan(project, item)
    if audio_mode in {"commentary_mix", "royalty_free_replace"}:
        plan_settings.audio_mode = audio_mode
    item.transformative = plan_settings

    storage.ensure_sufficient_storage()
    svc.render_transformative_master_short(project, item)
    item.updated_at = utc_now_iso()
    storage.save_project(project)
    return item


# ==============================================================================
# Story Studio Endpoints (Text / Scenes -> Animated Character Video)
# ==============================================================================

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


@router.get("/stories", response_model=list[StoryProjectRecord])
def list_stories():
    return StoryRendererService().list_stories()


@router.post("/stories", response_model=StoryProjectRecord)
async def create_story(
    story_prompt: str = Form(...),
    title: str = Form(default=""),
    language: str = Form(default="en"),
    voice_id: str = Form(default="en-male"),
    aspect_ratio: str = Form(default="9:16"),
    character_style: str = Form(default="3d_avatar"),
    character_name: str = Form(default="Aarav"),
    scene_count: int = Form(default=5),
    include_bg_music: bool = Form(default=True),
    character_face: UploadFile | None = File(default=None),
):
    if len(story_prompt.strip()) < 10:
        raise InvalidVideoError("Please enter a story or scene description (at least 10 characters).")

    face_bytes: bytes | None = None
    face_ext = ".png"
    if character_face and character_face.filename:
        ext = Path(character_face.filename).suffix.lower()
        if ext not in ALLOWED_IMAGE_EXTENSIONS:
            raise InvalidVideoError("Character face image must be PNG, JPG, or WEBP.")
        face_bytes = await character_face.read()
        if len(face_bytes) > 10 * 1024 * 1024:
            raise FileTooLargeError("Character face image must be under 10 MB.")
        face_ext = ext

    req = CreateStoryRequest(
        title=title or None,
        story_prompt=story_prompt,
        language=language,
        voice_id=voice_id,
        aspect_ratio=aspect_ratio,
        character_style=character_style,
        character_name=character_name,
        scene_count=max(3, min(10, scene_count)),
        include_bg_music=include_bg_music,
    )
    return StoryRendererService().create_and_start_story(
        req, character_face_bytes=face_bytes, character_face_ext=face_ext
    )


@router.get("/stories/{story_id}", response_model=StoryProjectRecord)
def get_story(story_id: str):
    return StoryRendererService().get_story(story_id)


@router.put("/stories/{story_id}", response_model=StoryProjectRecord)
def update_and_rerender_story(story_id: str, payload: UpdateStoryRequest):
    return StoryRendererService().update_and_rerender(story_id, payload)


@router.post("/stories/{story_id}/scenes/{scene_id}/image", response_model=StoryProjectRecord)
async def upload_scene_background(story_id: str, scene_id: str, image: UploadFile = File(...)):
    settings = get_settings()
    svc = StoryRendererService(settings)
    story = svc.get_story(story_id)
    scene = next((s for s in story.scenes if s.id == scene_id), None)
    if not scene:
        raise ProjectNotFoundError("Scene not found.")
    ext = Path(image.filename or "bg.png").suffix.lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise InvalidVideoError("Scene image must be PNG, JPG, or WEBP.")
    data = await image.read()
    if len(data) > 15 * 1024 * 1024:
        raise FileTooLargeError("Scene image must be under 15 MB.")
    filename = f"{story_id}_{scene_id}_bg{ext}"
    safe_resolve_child(settings.stories_dir, settings.stories_dir / filename).write_bytes(data)
    scene.custom_image_filename = filename
    return svc.save_story(story)


@router.delete("/stories/{story_id}")
def delete_story(story_id: str):
    StoryRendererService().delete_story(story_id)
    return {"deleted": True, "story_id": story_id}


@router.get("/stories/{story_id}/stream")
def stream_story(story_id: str, request: Request):
    settings = get_settings()
    story = StoryRendererService(settings).get_story(story_id)
    if not story.video_filename:
        raise ProjectNotFoundError("Story video is not rendered yet.")
    path = safe_resolve_child(settings.stories_dir, settings.stories_dir / story.video_filename)
    if not path.exists():
        raise ProjectNotFoundError("Story MP4 file not found on disk.")
    return _stream_file_range(path, request)


@router.get("/stories/{story_id}/download")
def download_story(story_id: str):
    settings = get_settings()
    story = StoryRendererService(settings).get_story(story_id)
    if not story.video_filename:
        raise ProjectNotFoundError("Story video is not rendered yet.")
    path = safe_resolve_child(settings.stories_dir, settings.stories_dir / story.video_filename)
    if not path.exists():
        raise ProjectNotFoundError("Story MP4 file not found on disk.")
    return FileResponse(path, media_type="video/mp4", filename=sanitize_filename(f"{story.title}.mp4"))


@router.get("/settings", response_model=SettingsStatusResponse)
def get_settings_status():
    settings = get_settings()
    storage = StorageService(settings)
    ffmpeg_path = ""
    ffmpeg_ok = False
    try:
        ffmpeg_path = resolve_ffmpeg_executable()
        ffmpeg_ok = True
    except Exception:
        pass

    return SettingsStatusResponse(
        ai_provider=settings.ai_provider,
        gemini_configured=bool(
            settings.gemini_api_key and settings.gemini_api_key != "your_gemini_api_key_here"
        ),
        gemini_model=settings.gemini_model,
        openai_configured=bool(settings.openai_api_key),
        whisper_provider=settings.whisper_provider,
        whisper_model=settings.whisper_model,
        youtube_api_configured=bool(settings.youtube_api_key),
        ffmpeg_available=ffmpeg_ok,
        ffmpeg_path=ffmpeg_path,
        free_disk_mb=storage.get_free_disk_mb(),
        max_upload_size_mb=settings.max_upload_size_mb,
        supported_languages=["auto", "en", "hi"],
    )


@router.post("/settings/test-ai")
def test_ai_connection():
    provider = get_ai_provider()
    message = provider.health_check()
    return {"ok": True, "message": message}
