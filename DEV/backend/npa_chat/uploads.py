"""Streaming multipart upload reader for chat attachments (<= 5 files, <= 25 MB/file)."""

import os
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote

from fastapi import Request
from fastapi.concurrency import run_in_threadpool

from npa_api.classroom.domain.files import MAX_FILE_BYTES

from .protocol import MAX_ATTACHMENTS_PER_MESSAGE, ChatError

MULTIPART_OVERHEAD = 64 * 1024
_BOUNDARY_RE = re.compile(r'boundary=(?:"([^"]+)"|([^\s;]+))', re.IGNORECASE)
_PARAM_RE = re.compile(r';\s*([a-zA-Z0-9_*]+)=(?:"([^"]*)"|([^\s;]+))')


def _extract_boundary(content_type: str) -> bytes:
    if not content_type.lower().startswith("multipart/form-data"):
        raise ChatError("invalid_input", 400)
    match = _BOUNDARY_RE.search(content_type)
    if not match:
        raise ChatError("invalid_input", 400)
    token = match.group(1) or match.group(2)
    if not token:
        raise ChatError("invalid_input", 400)
    return token.encode("latin-1")


def _parse_disposition(header_block: bytes) -> tuple[str | None, str | None]:
    name: str | None = None
    filename: str | None = None
    filename_star: str | None = None
    for line in header_block.split(b"\r\n"):
        key, sep, val = line.partition(b":")
        if not sep or key.strip().lower() != b"content-disposition":
            continue
        decoded = val.decode("utf-8", errors="replace")
        for m in _PARAM_RE.finditer(decoded):
            p_name = m.group(1).lower()
            p_val = m.group(2) if m.group(2) is not None else m.group(3)
            if p_name == "name":
                name = p_val
            elif p_name == "filename":
                filename = p_val
            elif p_name == "filename*":
                _, _, encoded = p_val.partition("''")
                filename_star = unquote(encoded or p_val)
    return name, filename_star or filename


async def stream_chat_attachments(request: Request) -> list[tuple[Path, str | None]]:
    """Streams 1..5 file parts directly to temp files, enforcing 25 MB/file while streaming."""
    max_total = MAX_ATTACHMENTS_PER_MESSAGE * (MAX_FILE_BYTES + MULTIPART_OVERHEAD)
    declared = request.headers.get("content-length")
    if declared is not None and declared.isdigit() and int(declared) > max_total:
        raise ChatError("file_too_large", 413)

    boundary = _extract_boundary(request.headers.get("content-type", ""))
    first_delim = b"--" + boundary
    next_delim = b"\r\n--" + boundary
    keep_tail = len(next_delim)

    files: list[tuple[Path, str | None]] = []
    current_out = None
    current_file_size = 0
    total_read = 0
    state = "preamble"  # preamble | headers | file_body | skip_body | done
    buf = bytearray()

    def _open_next_temp(fname: str | None) -> None:
        nonlocal current_out, current_file_size
        if len(files) >= MAX_ATTACHMENTS_PER_MESSAGE:
            raise ChatError("too_many_attachments", 400)
        fd, raw_path = tempfile.mkstemp(prefix="chat-attach-")
        os.close(fd)
        path = Path(raw_path)
        files.append((path, fname))
        current_out = path.open("wb")
        current_file_size = 0

    def _close_current() -> None:
        nonlocal current_out
        if current_out is not None:
            current_out.close()
            current_out = None

    try:
        async for chunk in request.stream():
            total_read += len(chunk)
            if total_read > max_total:
                raise ChatError("file_too_large", 413)
            buf += chunk

            while state != "done":
                if state == "preamble":
                    idx = buf.find(first_delim)
                    if idx == -1:
                        if len(buf) > len(first_delim):
                            del buf[: len(buf) - len(first_delim)]
                        break
                    after = idx + len(first_delim)
                    if len(buf) < after + 2:
                        break
                    tail = bytes(buf[after : after + 2])
                    if tail == b"--":
                        state = "done"
                        break
                    if tail != b"\r\n":
                        raise ChatError("invalid_input", 400)
                    del buf[: after + 2]
                    state = "headers"

                elif state == "headers":
                    end_hdr = buf.find(b"\r\n\r\n")
                    if end_hdr == -1:
                        if len(buf) > 16384:
                            raise ChatError("invalid_input", 400)
                        break
                    header_block = bytes(buf[:end_hdr])
                    del buf[: end_hdr + 4]
                    part_name, part_filename = _parse_disposition(header_block)
                    if part_name in ("file", "files"):
                        _open_next_temp(part_filename)
                        state = "file_body"
                    else:
                        state = "skip_body"

                elif state in ("file_body", "skip_body"):
                    idx = buf.find(next_delim)
                    if idx != -1:
                        piece = bytes(buf[:idx])
                        after = idx + len(next_delim)
                        if len(buf) < after + 2:
                            break
                        tail = bytes(buf[after : after + 2])
                        if tail not in (b"\r\n", b"--"):
                            raise ChatError("invalid_input", 400)
                        if state == "file_body":
                            current_file_size += len(piece)
                            if current_file_size > MAX_FILE_BYTES:
                                raise ChatError("file_too_large", 413)
                            if piece and current_out is not None:
                                await run_in_threadpool(current_out.write, piece)
                            _close_current()
                        del buf[: after + 2]
                        state = "done" if tail == b"--" else "headers"
                    else:
                        safe_len = len(buf) - keep_tail
                        if safe_len <= 0:
                            break
                        piece = bytes(buf[:safe_len])
                        del buf[:safe_len]
                        if state == "file_body":
                            current_file_size += len(piece)
                            if current_file_size > MAX_FILE_BYTES:
                                raise ChatError("file_too_large", 413)
                            if current_out is not None:
                                await run_in_threadpool(current_out.write, piece)

        _close_current()
        if not files or state != "done":
            raise ChatError("invalid_input", 400)
        return files
    except Exception:
        _close_current()
        for path, _ in files:
            path.unlink(missing_ok=True)
        raise
