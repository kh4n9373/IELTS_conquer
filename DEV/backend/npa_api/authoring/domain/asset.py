"""The files of a test: the PDF students read and the key file (Bảng đáp án). Pure: no database, no HTTP."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from ...shared.domain.errors import DomainError

AssetKind = Literal["student_pdf", "key_source"]
MAX_BYTES = 30 * 1024 * 1024
PDF_TYPE = "application/pdf"
IMAGE_TYPES = ("image/png", "image/jpeg")
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def accepts(kind: AssetKind, media_type: str) -> bool:
    """A key may also be a Word file, or a photo, which is turned into a PDF."""
    return media_type == PDF_TYPE or (kind == "key_source" and media_type in (*IMAGE_TYPES, DOCX_TYPE))


def require_size(size: int) -> None:
    if size > MAX_BYTES:
        raise DomainError("file_too_large")


def starts_ocr(kind: AssetKind, process: bool) -> bool:
    """Uploading a student PDF with `process` is the recorded permission to read this exact file and
    to send its text to the question parser. A new file never inherits the permission of the old one."""
    return kind == "student_pdf" and process


@dataclass(frozen=True)
class Asset:
    id: UUID
    storage_key: str
    ocr_approved_at: datetime | None
    has_text_layer: bool | None = None  # None: not known, so it is neither imported nor scanned

    def require_revision(self, revision: UUID | None) -> None:
        """The caller read the key of one file, so its boxes must never be drawn on another."""
        if revision is not None and self.id != revision:
            raise DomainError("key_source_changed")

    def require_text_layer(self) -> None:
        if self.has_text_layer is not True:
            raise DomainError("key_no_text_layer")

    def require_no_text_layer(self) -> None:
        """A file with text is read without OCR."""
        if self.has_text_layer is not False:
            raise DomainError("key_has_text_layer")

    def require_ocr_approved(self) -> None:
        """A retry never creates an unapproved job."""
        if self.ocr_approved_at is None:
            raise DomainError("ocr_not_retryable")


@dataclass(frozen=True)
class OcrJob:
    id: UUID
    state: Literal["queued", "running", "done", "failed"]

    def require_failed(self) -> None:
        if self.state != "failed":
            raise DomainError("ocr_not_retryable")
