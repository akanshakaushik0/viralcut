from __future__ import annotations


class ViralCutError(Exception):
    """Base domain exception with HTTP status code and user-friendly message."""

    status_code: int = 500
    error_code: str = "INTERNAL_ERROR"

    def __init__(self, message: str, *, detail: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.detail = detail or message


class InvalidVideoError(ViralCutError):
    status_code = 400
    error_code = "INVALID_VIDEO"


class FileTooLargeError(ViralCutError):
    status_code = 413
    error_code = "FILE_TOO_LARGE"


class MissingAPIKeyError(ViralCutError):
    status_code = 400
    error_code = "MISSING_API_KEY"


class TranscriptionError(ViralCutError):
    status_code = 502
    error_code = "TRANSCRIPTION_FAILED"


class AIAnalysisError(ViralCutError):
    status_code = 502
    error_code = "AI_ANALYSIS_FAILED"


class FFmpegProcessingError(ViralCutError):
    status_code = 500
    error_code = "FFMPEG_PROCESSING_FAILED"


class InsufficientStorageError(ViralCutError):
    status_code = 507
    error_code = "INSUFFICIENT_STORAGE"


class VideoExportError(ViralCutError):
    status_code = 500
    error_code = "VIDEO_EXPORT_FAILED"


class UnauthorizedSourceError(ViralCutError):
    status_code = 403
    error_code = "UNAUTHORIZED_SOURCE"


class ProjectNotFoundError(ViralCutError):
    status_code = 404
    error_code = "PROJECT_NOT_FOUND"
