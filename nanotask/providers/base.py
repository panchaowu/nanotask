"""Shared provider error hierarchy, capabilities, and multimodal image encoding helpers."""

from __future__ import annotations

import base64
import mimetypes
from dataclasses import dataclass
from pathlib import Path

from nanotask.core.types import ImagePart


class ProviderError(RuntimeError):
    """Base error for model provider failures."""

    def __init__(self, message: str, *, status_code: int | None = None, retryable: bool = False) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


class ProviderAuthError(ProviderError):
    """Raised on 401/403 authentication or authorization failure (non-retryable)."""


class ProviderRateLimitError(ProviderError):
    """Raised on 429 rate-limit responses (retryable)."""


class ProviderStallError(ProviderError):
    """Raised when an SSE stream produces no content events within stall_timeout."""


class ProviderTransportError(ProviderError):
    """Raised on transient transport / upstream 5xx failures."""


@dataclass(frozen=True, slots=True)
class ProviderCapabilities:
    healthy: bool
    models: tuple[str, ...] = ()
    api_surface: str = ""


def encode_image_part(part: ImagePart) -> tuple[str, str]:
    """Return (mime_type, base64_data) for an ImagePart."""
    if part.data_b64:
        return part.mime_type or "image/png", part.data_b64
    path = Path(part.path)
    raw = path.read_bytes()
    guessed, _ = mimetypes.guess_type(path.name)
    mime = part.mime_type or guessed or "image/png"
    return mime, base64.b64encode(raw).decode("ascii")
