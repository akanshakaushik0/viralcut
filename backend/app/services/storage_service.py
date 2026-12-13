from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from pathlib import Path
from typing import List, Optional

from app.core.config import Settings, get_settings
from app.core.exceptions import InsufficientStorageError, ProjectNotFoundError
from app.core.security import safe_resolve_child
from app.models.schemas import ProjectRecord, utc_now_iso

logger = logging.getLogger(__name__)
_STORE_LOCK = threading.Lock()


def _safe_unlink(path: Path) -> bool:
    """Unlink a file with brief retries for Windows/OneDrive transient file locks."""
    for attempt in range(4):
        try:
            path.unlink(missing_ok=True)
            return True
        except PermissionError:
            if attempt < 3:
                time.sleep(0.15)
            else:
                logger.warning("Could not delete locked file (will retry later): %s", path)
    return False


def cleanup_retired_file(path: Path) -> None:
    """Best-effort delete old rendered MP4 without raising if a browser still holds a stream handle."""
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


class StorageService:
    """Thread-safe JSON project store + disk space & temp-file lifecycle manager."""

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()
        self.settings.ensure_storage_dirs()

    def get_free_disk_mb(self) -> float:
        usage = shutil.disk_usage(self.settings.projects_dir)
        return round(usage.free / (1024 * 1024), 1)

    def ensure_sufficient_storage(self, required_mb: Optional[float] = None) -> None:
        free_mb = self.get_free_disk_mb()
        threshold = max(self.settings.min_free_disk_mb, required_mb or 0)
        if free_mb < threshold:
            raise InsufficientStorageError(
                f"Insufficient disk space ({free_mb:.0f} MB free, need at least {threshold:.0f} MB). "
                "Please free up storage or clean up old projects."
            )

    def _project_path(self, project_id: str) -> Path:
        safe_id = "".join(c for c in project_id if c.isalnum() or c in {"-", "_"})
        if not safe_id:
            raise ProjectNotFoundError("Invalid project identifier.")
        return safe_resolve_child(self.settings.projects_dir, self.settings.projects_dir / f"{safe_id}.json")

    def save_project(self, project: ProjectRecord) -> ProjectRecord:
        project.updated_at = utc_now_iso()
        path = self._project_path(project.id)
        with _STORE_LOCK:
            tmp_path = path.with_suffix(".json.tmp")
            tmp_path.write_text(project.model_dump_json(indent=2), encoding="utf-8")
            tmp_path.replace(path)
        return project

    def get_project(self, project_id: str) -> ProjectRecord:
        path = self._project_path(project_id)
        if not path.exists():
            raise ProjectNotFoundError(f"Project '{project_id}' was not found.")
        with _STORE_LOCK:
            data = json.loads(path.read_text(encoding="utf-8"))
        return ProjectRecord.model_validate(data)

    def list_projects(self) -> List[ProjectRecord]:
        projects: List[ProjectRecord] = []
        with _STORE_LOCK:
            files = sorted(
                self.settings.projects_dir.glob("*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            for file in files:
                try:
                    data = json.loads(file.read_text(encoding="utf-8"))
                    projects.append(ProjectRecord.model_validate(data))
                except Exception:
                    continue
        return projects

    def delete_project(self, project_id: str) -> None:
        project = self.get_project(project_id)
        # Clean up uploaded video, extracted audio, clips, and subtitles
        if project.video_info and project.video_info.filename:
            upload_file = safe_resolve_child(
                self.settings.uploads_dir, self.settings.uploads_dir / project.video_info.filename
            )
            if upload_file.exists():
                _safe_unlink(upload_file)

        audio_file = safe_resolve_child(self.settings.audio_dir, self.settings.audio_dir / f"{project.id}.wav")
        _safe_unlink(audio_file)

        for clip in [*project.clips, *project.master_shorts]:
            if clip.video_filename:
                clip_path = safe_resolve_child(self.settings.clips_dir, self.settings.clips_dir / clip.video_filename)
                _safe_unlink(clip_path)
            if clip.subtitle_filename:
                sub_path = safe_resolve_child(
                    self.settings.subtitles_dir, self.settings.subtitles_dir / clip.subtitle_filename
                )
                _safe_unlink(sub_path)
                _safe_unlink(sub_path.with_suffix(".srt"))
            rec_audio = getattr(getattr(clip, "transformative", None), "recorded_audio_filename", "")
            if rec_audio:
                _safe_unlink(safe_resolve_child(self.settings.audio_dir, self.settings.audio_dir / rec_audio))
            custom_music = getattr(clip, "custom_music_filename", "")
            if custom_music:
                _safe_unlink(safe_resolve_child(self.settings.audio_dir, self.settings.audio_dir / custom_music))

        self.cleanup_temp_files(project_id=project.id)
        _safe_unlink(self._project_path(project_id))

    def delete_all_projects(self) -> int:
        projects = self.list_projects()
        count = 0
        for proj in projects:
            self.delete_project(proj.id)
            count += 1
        return count

    def cleanup_temp_files(self, project_id: Optional[str] = None) -> int:
        """Remove temporary audio/scratch files older than TTL or for a specific project."""
        removed = 0
        if project_id:
            audio_file = safe_resolve_child(self.settings.audio_dir, self.settings.audio_dir / f"{project_id}.wav")
            if audio_file.exists() and _safe_unlink(audio_file):
                removed += 1
            for item in self.settings.temp_dir.glob(f"{project_id}*"):
                if item.is_file() and _safe_unlink(item):
                    removed += 1
            return removed

        cutoff = time.time() - (self.settings.temp_file_ttl_hours * 3600)
        for directory in (self.settings.temp_dir, self.settings.audio_dir):
            for item in directory.iterdir():
                if item.is_file() and item.stat().st_mtime < cutoff:
                    item.unlink(missing_ok=True)
                    removed += 1
        return removed
