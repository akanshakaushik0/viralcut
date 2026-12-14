from __future__ import annotations

import ipaddress
import re
import socket
import uuid
from pathlib import Path
from urllib.parse import urlparse

from app.core.exceptions import InvalidVideoError, UnauthorizedSourceError

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
ALLOWED_AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac", ".webm", ".opus"}
ALLOWED_VIDEO_MIME_PREFIXES = ("video/", "application/octet-stream")

_SAFE_FILENAME_RE = re.compile(r"[^a-zA-Z0-9._-]+")


def sanitize_filename(filename: str) -> str:
    """Return a safe basename preventing path traversal and weird shell characters."""
    base = Path(filename or "video.mp4").name
    cleaned = _SAFE_FILENAME_RE.sub("_", base).strip("._")
    if not cleaned:
        cleaned = f"video_{uuid.uuid4().hex[:8]}.mp4"
    return cleaned[:120]


def validate_video_extension(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_VIDEO_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_VIDEO_EXTENSIONS))
        raise InvalidVideoError(
            f"Unsupported video format '{ext or 'unknown'}'. Supported formats: {allowed}."
        )
    return ext


def validate_audio_extension(filename: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_AUDIO_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_AUDIO_EXTENSIONS))
        raise InvalidVideoError(
            f"Unsupported audio format '{ext or 'unknown'}'. Supported formats: {allowed}."
        )
    return ext


def validate_video_magic_bytes(header: bytes, ext: str) -> None:
    """Basic file signature check so disguised non-video files are rejected early."""
    if len(header) < 12:
        raise InvalidVideoError("Uploaded file is empty or too small to be a valid video.")

    is_mp4_mov = b"ftyp" in header[:32]
    is_ebml = header.startswith(b"\x1a\x45\xdf\xa3")  # mkv / webm
    is_riff_avi = header.startswith(b"RIFF") and b"AVI " in header[:16]

    if ext in {".mp4", ".mov", ".m4v"} and not is_mp4_mov:
        raise InvalidVideoError("File header does not match a valid MP4/MOV container.")
    if ext in {".mkv", ".webm"} and not is_ebml:
        raise InvalidVideoError("File header does not match a valid WebM/MKV container.")
    if ext == ".avi" and not is_riff_avi:
        raise InvalidVideoError("File header does not match a valid AVI container.")


def safe_resolve_child(parent_dir: Path, target_path: Path) -> Path:
    """Ensure target_path stays strictly inside parent_dir."""
    resolved_parent = parent_dir.resolve()
    resolved_target = target_path.resolve()
    if not resolved_target.is_relative_to(resolved_parent):
        raise UnauthorizedSourceError("Access outside permitted storage directory is forbidden.")
    return resolved_target


def validate_public_http_url(url: str) -> str:
    """Validate URL scheme and block private/loopback/link-local SSRF targets."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise InvalidVideoError("Please enter a valid http:// or https:// video URL.")

    hostname = parsed.hostname
    if not hostname:
        raise InvalidVideoError("URL is missing a valid hostname.")

    if hostname.lower() in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}:
        raise UnauthorizedSourceError("Local or internal network URLs are not permitted.")

    try:
        infos = socket.getaddrinfo(hostname, None)
        for info in infos:
            ip_str = info[4][0]
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
            ):
                raise UnauthorizedSourceError("Private or internal IP addresses are not permitted.")
    except socket.gaierror as exc:
        raise InvalidVideoError(f"Could not resolve hostname '{hostname}'.") from exc

    return parsed.geturl()
