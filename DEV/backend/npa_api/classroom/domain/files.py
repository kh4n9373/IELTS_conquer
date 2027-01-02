"""Class Files rules: allowed magic bytes, size/depth limits, filename sanitization and presigned TTLs."""

import re
import zipfile
from pathlib import Path

from ...shared.domain.errors import DomainError

MAX_FILE_BYTES = 25 * 1024 * 1024  # 25 MB per file
DEFAULT_CLASS_QUOTA_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB per class
MAX_CLASS_QUOTA_BYTES = 100 * 1024 * 1024 * 1024  # 100 GB upper bound
MAX_FOLDER_DEPTH = 3

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
AUDIO_MIME = "audio/mpeg"

PRESIGN_TTL_DEFAULT = 900  # 15 minutes for images, PDF, DOCX
PRESIGN_TTL_AUDIO = 3600  # 60 minutes for MP3

_DANGEROUS_PREFIXES = (
    b"MZ",
    b"\x7fELF",
    b"\xfe\xed\xfa\xce",
    b"\xce\xfa\xed\xfe",
    b"\xfe\xed\xfa\xcf",
    b"\xcf\xfa\xed\xfe",
    b"\xca\xfe\xba\xbe",
    b"#!",
)
_DANGEROUS_TEXT_MARKERS = (
    b"<svg",
    b"<?xml",
    b"<!doctype",
    b"<html",
    b"<script",
    b"<head",
    b"<body",
    b"<iframe",
)
_SAFE_ASCII_RE = re.compile(r"[^A-Za-z0-9._ -]+")


def _is_mp3_frame_sync(head: bytes) -> bool:
    if len(head) < 4:
        return False
    b0, b1, b2 = head[0], head[1], head[2]
    if b0 != 0xFF or (b1 & 0xE0) != 0xE0:
        return False
    mpeg_version = (b1 >> 3) & 0x03
    layer = (b1 >> 1) & 0x03
    bitrate_idx = (b2 >> 4) & 0x0F
    sample_rate_idx = (b2 >> 2) & 0x03
    # MPEG version 01 is reserved; Layer III (MP3) is 01; bitrate 0/15 and sample rate 3 are invalid.
    return (
        mpeg_version != 0x01
        and layer == 0x01
        and bitrate_idx not in (0x00, 0x0F)
        and sample_rate_idx != 0x03
    )


def _is_id3v2(head: bytes) -> bool:
    return len(head) >= 10 and head[:3] == b"ID3" and head[3] in (2, 3, 4) and head[4] == 0


def _is_valid_docx(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            return "word/document.xml" in archive.namelist()
    except (zipfile.BadZipFile, OSError):
        return False


def detect_file_type(path: Path) -> tuple[str, str]:
    """Sniffs real magic bytes from `path`. Never trusts extension or client Content-Type."""
    size = path.stat().st_size
    if size <= 0:
        raise DomainError("unsupported_file_type")
    if size > MAX_FILE_BYTES:
        raise DomainError("file_too_large")

    with path.open("rb") as f:
        head = f.read(4096)

    if any(head.startswith(sig) for sig in _DANGEROUS_PREFIXES):
        raise DomainError("unsupported_file_type")
    stripped = head.lstrip(b" \t\r\n\xef\xbb\xbf").lower()
    if any(stripped.startswith(marker) for marker in _DANGEROUS_TEXT_MARKERS):
        raise DomainError("unsupported_file_type")

    if head.startswith(b"%PDF-"):
        return ("application/pdf", ".pdf")
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("image/png", ".png")
    if head.startswith(b"\xff\xd8\xff"):
        return ("image/jpeg", ".jpg")
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ("image/webp", ".webp")
    if head.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        if _is_valid_docx(path):
            return (DOCX_MIME, ".docx")
        raise DomainError("unsupported_file_type")
    if _is_id3v2(head) or _is_mp3_frame_sync(head):
        return (AUDIO_MIME, ".mp3")

    raise DomainError("unsupported_file_type")


def sanitize_filename(raw: str | None, ext: str) -> str:
    """Strips directory components and control characters; guarantees a non-empty filename."""
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch for ch in name if ch >= " " and ch != "\x7f").strip()
    if not cleaned:
        return f"file{ext}"
    return cleaned[:200]


def presign_ttl(mime_type: str) -> int:
    return PRESIGN_TTL_AUDIO if mime_type == AUDIO_MIME else PRESIGN_TTL_DEFAULT


def presign_disposition(mime_type: str, filename: str) -> str:
    if mime_type == DOCX_MIME:
        safe = _SAFE_ASCII_RE.sub("_", filename).strip(" ._") or "document.docx"
        return f'attachment; filename="{safe}"'
    return "inline"
