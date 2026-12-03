"""Safe temporary storage and streaming upload validation for audio files."""

import hashlib
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from voxguard.core.exceptions import (
    AudioProcessingError,
    PayloadTooLargeError,
    UnsupportedMediaError,
)
from voxguard.domain.enums import AudioFormat

ALLOWED_AUDIO_EXTENSIONS: dict[str, AudioFormat] = {
    ".wav": AudioFormat.WAV,
    ".mp3": AudioFormat.MP3,
    ".m4a": AudioFormat.M4A,
    ".ogg": AudioFormat.OGG,
    ".flac": AudioFormat.FLAC,
    ".webm": AudioFormat.WEBM,
}

ALLOWED_AUDIO_MIME_TYPES: frozenset[str] = frozenset(
    {
        "audio/wav",
        "audio/x-wav",
        "audio/wave",
        "audio/vnd.wave",
        "audio/mpeg",
        "audio/mp3",
        "audio/mp4",
        "audio/x-m4a",
        "audio/m4a",
        "audio/ogg",
        "application/ogg",
        "audio/flac",
        "audio/x-flac",
        "audio/webm",
        "application/octet-stream",
    }
)

_CHUNK_SIZE = 65536


def validate_declared_extension(
    filename: str | None, content_type: str | None = None
) -> AudioFormat:
    """Validate upload filename extension and prevent path traversal."""
    if not filename or not filename.strip():
        raise UnsupportedMediaError("Uploaded audio file must include a filename with extension")

    # Reject path traversal or embedded directory separators explicitly.
    if ".." in filename or "/" in filename or "\\" in filename:
        raise AudioProcessingError(
            "Invalid audio filename: directory paths or traversal segments are not allowed"
        )

    suffix = Path(filename.strip()).suffix.lower()
    if suffix not in ALLOWED_AUDIO_EXTENSIONS:
        supported = ", ".join(sorted(ALLOWED_AUDIO_EXTENSIONS))
        raise UnsupportedMediaError(
            f"Unsupported audio file extension '{suffix or '<none>'}'. Supported: {supported}"
        )

    if content_type:
        normalized_ct = content_type.split(";")[0].strip().lower()
        if normalized_ct and normalized_ct not in ALLOWED_AUDIO_MIME_TYPES:
            raise UnsupportedMediaError(f"Unsupported audio content type '{normalized_ct}'")

    return ALLOWED_AUDIO_EXTENSIONS[suffix]


@contextmanager
def managed_temp_dir(base_dir: str | None = None) -> Iterator[Path]:
    """Create an isolated temporary directory and guarantee cleanup on exit."""
    resolved_base: Path | None = None
    if base_dir:
        resolved_base = Path(base_dir)
        resolved_base.mkdir(parents=True, exist_ok=True)

    tmp_path = Path(tempfile.mkdtemp(prefix="voxguard_audio_", dir=resolved_base))
    try:
        yield tmp_path
    finally:
        shutil.rmtree(tmp_path, ignore_errors=True)


def save_upload_to_temp_file(
    upload: UploadFile,
    *,
    max_bytes: int,
    temp_dir: Path,
    audio_format: AudioFormat,
) -> tuple[Path, int, str]:
    """Stream an UploadFile to a server-generated path while enforcing max byte limits.

    Returns (temp_file_path, total_bytes, sha256_hex).
    """
    server_filename = f"{uuid4().hex}.{audio_format.value}"
    dest_path = temp_dir / server_filename

    hasher = hashlib.sha256()
    total_bytes = 0

    try:
        upload.file.seek(0)
        with dest_path.open("wb") as handle:
            while chunk := upload.file.read(_CHUNK_SIZE):
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise PayloadTooLargeError(
                        f"Audio file exceeds maximum allowed size of {max_bytes} bytes",
                        details={"max_bytes": max_bytes},
                    )
                hasher.update(chunk)
                handle.write(chunk)
    except Exception:
        dest_path.unlink(missing_ok=True)
        raise

    if total_bytes == 0:
        dest_path.unlink(missing_ok=True)
        raise AudioProcessingError("Uploaded audio file is empty")

    return dest_path, total_bytes, hasher.hexdigest()
