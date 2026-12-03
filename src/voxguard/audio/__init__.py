"""Audio ingestion validation, safe temporary storage, and processing abstractions."""

from voxguard.audio.processor import (
    AudioProcessor,
    FFmpegAudioProcessor,
    PreparedAudio,
    sniff_audio_format,
)
from voxguard.audio.storage import (
    ALLOWED_AUDIO_EXTENSIONS,
    managed_temp_dir,
    save_upload_to_temp_file,
    validate_declared_extension,
)

__all__ = [
    "ALLOWED_AUDIO_EXTENSIONS",
    "AudioProcessor",
    "FFmpegAudioProcessor",
    "PreparedAudio",
    "managed_temp_dir",
    "save_upload_to_temp_file",
    "sniff_audio_format",
    "validate_declared_extension",
]
