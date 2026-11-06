"""Errors of the media pipeline."""

from __future__ import annotations

from apps.media.models import FailureCode


class MediaRejectedError(Exception):
    """The file itself is not acceptable (wrong format, too long, unreadable...). Final: the
    item fails with `code`, and the uploader picks or shoots another file."""

    def __init__(self, code: FailureCode, detail: str = ""):
        super().__init__(detail or code.label)
        self.code = code


class ToolError(Exception):
    """ffmpeg/ffprobe broke for a reason that may not be the file's fault (a timeout on a busy
    machine...). Not final: the item is tried again, up to rules.MAX_PROCESSING_ATTEMPTS."""


class MediaError(Exception):
    """An action is not allowed. Nothing was changed. The API answers
    {"detail": message, "error": code} with the HTTP `status`."""

    def __init__(self, message: str, *, code: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
