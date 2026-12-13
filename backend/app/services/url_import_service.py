from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

import httpx

from app.core.config import Settings, get_settings
from app.core.exceptions import FileTooLargeError, InvalidVideoError, UnauthorizedSourceError
from app.core.security import (
    ALLOWED_VIDEO_EXTENSIONS,
    sanitize_filename,
    validate_public_http_url,
    validate_video_magic_bytes,
)

_YOUTUBE_HOSTS = {
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "www.youtu.be",
}


def _extract_youtube_video_id(url: str) -> Optional[str]:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host not in _YOUTUBE_HOSTS:
        return None
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        return vid or None
    if parsed.path.startswith("/shorts/") or parsed.path.startswith("/embed/"):
        parts = [p for p in parsed.path.split("/") if p]
        return parts[1] if len(parts) >= 2 else None
    qs = parse_qs(parsed.query)
    vals = qs.get("v")
    return vals[0] if vals else None


class URLImportService:
    """
    Safely imports authorized direct video URLs and inspects official YouTube URLs
    via YouTube Data API v3 without ever bypassing YouTube restrictions or DRM.
    """

    def __init__(self, settings: Optional[Settings] = None) -> None:
        self.settings = settings or get_settings()

    def import_from_url(self, url: str, target_dir: Path) -> tuple[Path, str]:
        yt_id = _extract_youtube_video_id((url or "").strip())
        if yt_id:
            # Never bypass YouTube protections or scrape video streams.
            # Optionally fetch official metadata via YouTube Data API v3 to give clear context.
            extra_info = ""
            if self.settings.youtube_api_key:
                try:
                    resp = httpx.get(
                        "https://www.googleapis.com/youtube/v3/videos",
                        params={
                            "part": "snippet,status",
                            "id": yt_id,
                            "key": self.settings.youtube_api_key,
                        },
                        timeout=10.0,
                    )
                    if resp.status_code == 200:
                        items = resp.json().get("items", [])
                        if items:
                            snippet = items[0].get("snippet", {})
                            status = items[0].get("status", {})
                            title = snippet.get("title", "Unknown")
                            license_type = status.get("license", "youtube")
                            extra_info = (
                                f" (Official YouTube metadata: '{title}', license={license_type})."
                            )
                except Exception:
                    pass

            raise UnauthorizedSourceError(
                "Direct downloading from YouTube watch URLs is disabled to comply with YouTube Terms of Service "
                f"and copyright protections.{extra_info} Please upload your original video file (MP4/MOV) directly "
                "or provide a direct, authorized media file URL (e.g., S3, R2, CloudFront, or public MP4/MOV host)."
            )

        safe_url = validate_public_http_url(url)

        # Download authorized direct media file URL with streaming size & content validation
        target_dir.mkdir(parents=True, exist_ok=True)
        parsed_path = urlparse(safe_url).path
        raw_name = Path(parsed_path).name or f"imported_{uuid.uuid4().hex[:8]}.mp4"
        ext = Path(raw_name).suffix.lower()
        if ext not in ALLOWED_VIDEO_EXTENSIONS:
            ext = ".mp4"
            raw_name = f"{Path(raw_name).stem or 'imported_video'}{ext}"

        safe_name = sanitize_filename(raw_name)
        dest_path = target_dir / f"{uuid.uuid4().hex}_{safe_name}"

        try:
            with httpx.stream("GET", safe_url, follow_redirects=True, timeout=60.0) as resp:
                if resp.status_code >= 400:
                    raise InvalidVideoError(
                        f"Remote video URL returned HTTP {resp.status_code}. Verify the URL is accessible."
                    )

                content_type = (resp.headers.get("content-type") or "").lower()
                if content_type and not (
                    content_type.startswith("video/")
                    or "application/octet-stream" in content_type
                ):
                    raise InvalidVideoError(
                        f"URL did not return a video stream (Content-Type: {content_type}). "
                        "Provide a direct link to an MP4, MOV, WebM, or MKV file."
                    )

                content_len = resp.headers.get("content-length")
                if content_len and content_len.isdigit():
                    if int(content_len) > self.settings.max_upload_bytes:
                        raise FileTooLargeError(
                            f"Remote video exceeds maximum allowed size of {self.settings.max_upload_size_mb} MB."
                        )

                total = 0
                first_chunk = b""
                with open(dest_path, "wb") as out:
                    for chunk in resp.iter_bytes(chunk_size=1024 * 256):
                        if not first_chunk:
                            first_chunk = chunk[:64]
                        total += len(chunk)
                        if total > self.settings.max_upload_bytes:
                            out.close()
                            dest_path.unlink(missing_ok=True)
                            raise FileTooLargeError(
                                f"Remote video exceeded maximum allowed size of {self.settings.max_upload_size_mb} MB."
                            )
                        out.write(chunk)

            validate_video_magic_bytes(first_chunk, ext)
            return dest_path, safe_name
        except (InvalidVideoError, FileTooLargeError, UnauthorizedSourceError):
            dest_path.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dest_path.unlink(missing_ok=True)
            raise InvalidVideoError(f"Failed to download video from URL: {exc}") from exc
