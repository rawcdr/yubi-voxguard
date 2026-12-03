"""Audio inspection, content validation, and FFmpeg-backed normalization."""

import json
import shutil
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from voxguard.core.exceptions import AudioProcessingError, UnsupportedMediaError
from voxguard.domain.enums import AudioFormat
from voxguard.domain.transcription import AudioInspection

_TARGET_SAMPLE_RATE = 16000
_TARGET_CHANNELS = 1


@dataclass(frozen=True, slots=True)
class PreparedAudio:
    """Validated and optionally normalized audio artifact ready for transcription."""

    upload_path: Path
    inspection: AudioInspection
    normalized: bool


class AudioProcessor(Protocol):
    """Protocol for validating and preparing audio recordings for STT."""

    def inspect_and_prepare(
        self,
        source_path: Path,
        declared_format: AudioFormat,
        *,
        max_duration_seconds: int,
        max_bytes: int,
        work_dir: Path,
    ) -> PreparedAudio:
        """Inspect audio integrity/limits and normalize when required."""
        ...


def sniff_audio_format(header: bytes) -> AudioFormat | None:
    """Identify audio container format from file magic bytes."""
    if len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE":
        return AudioFormat.WAV
    if header.startswith(b"ID3") or (
        len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0
    ):
        return AudioFormat.MP3
    if len(header) >= 12 and header[4:8] == b"ftyp":
        return AudioFormat.M4A
    if header.startswith(b"OggS"):
        return AudioFormat.OGG
    if header.startswith(b"fLaC"):
        return AudioFormat.FLAC
    if header.startswith(b"\x1a\x45\xdf\xa3"):
        return AudioFormat.WEBM
    return None


class FFmpegAudioProcessor:
    """Audio processor combining native WAV validation with FFmpeg/FFprobe support."""

    def __init__(
        self,
        *,
        ffmpeg_bin: str | None = None,
        ffprobe_bin: str | None = None,
        subprocess_timeout_seconds: float = 30.0,
    ) -> None:
        self._ffmpeg_bin = ffmpeg_bin
        self._ffprobe_bin = ffprobe_bin
        self._subprocess_timeout = subprocess_timeout_seconds

    def _resolve_ffmpeg(self) -> str | None:
        return self._ffmpeg_bin or shutil.which("ffmpeg")

    def _resolve_ffprobe(self) -> str | None:
        return self._ffprobe_bin or shutil.which("ffprobe")

    def inspect_and_prepare(
        self,
        source_path: Path,
        declared_format: AudioFormat,
        *,
        max_duration_seconds: int,
        max_bytes: int,
        work_dir: Path,
    ) -> PreparedAudio:
        """Validate audio magic bytes, metadata, duration limits, and normalize if possible."""
        if not source_path.exists():
            raise AudioProcessingError("Audio file missing during processing")

        file_size = source_path.stat().st_size
        if file_size <= 0:
            raise AudioProcessingError("Audio file is empty")

        with source_path.open("rb") as handle:
            header = handle.read(64)

        detected = sniff_audio_format(header)
        if detected is None:
            raise AudioProcessingError(
                "Invalid or unrecognized audio file content",
                details={"declared_format": declared_format.value},
            )
        if detected != declared_format:
            raise AudioProcessingError(
                f"File content ({detected.value}) does not match declared format "
                f"({declared_format.value})",
                details={
                    "declared_format": declared_format.value,
                    "detected_format": detected.value,
                },
            )

        if declared_format == AudioFormat.WAV:
            inspection = self._inspect_wav(
                source_path=source_path,
                file_size=file_size,
                max_duration_seconds=max_duration_seconds,
            )
        else:
            inspection = self._inspect_with_ffprobe(
                source_path=source_path,
                declared_format=declared_format,
                file_size=file_size,
                max_duration_seconds=max_duration_seconds,
            )

        ffmpeg_path = self._resolve_ffmpeg()
        if inspection.needs_normalization and ffmpeg_path is not None:
            normalized_path = self._normalize_to_wav(
                ffmpeg_path=ffmpeg_path,
                source_path=source_path,
                work_dir=work_dir,
            )
            if normalized_path.stat().st_size <= max_bytes:
                return PreparedAudio(
                    upload_path=normalized_path,
                    inspection=inspection,
                    normalized=True,
                )
            normalized_path.unlink(missing_ok=True)

        return PreparedAudio(
            upload_path=source_path,
            inspection=inspection,
            normalized=False,
        )

    def _inspect_wav(
        self,
        *,
        source_path: Path,
        file_size: int,
        max_duration_seconds: int,
    ) -> AudioInspection:
        try:
            with wave.open(str(source_path), "rb") as wav_file:
                channels = wav_file.getnchannels()
                sample_rate = wav_file.getframerate()
                sample_width = wav_file.getsampwidth()
                frame_count = wav_file.getnframes()
        except (wave.Error, EOFError, OSError) as exc:
            raise AudioProcessingError(
                "Corrupt or unsupported WAV audio stream",
                details={"error_type": type(exc).__name__},
            ) from exc

        if (
            channels <= 0
            or sample_rate <= 0
            or frame_count <= 0
            or sample_width not in (1, 2, 3, 4)
        ):
            raise AudioProcessingError("WAV file contains invalid audio stream parameters")

        duration_seconds = frame_count / float(sample_rate)
        if duration_seconds <= 0.0:
            raise AudioProcessingError("Audio duration must be greater than 0 seconds")
        if duration_seconds > max_duration_seconds:
            raise AudioProcessingError(
                f"Audio duration ({duration_seconds:.2f}s) exceeds maximum allowed "
                f"{max_duration_seconds}s",
                details={
                    "duration_seconds": round(duration_seconds, 3),
                    "max_duration_seconds": max_duration_seconds,
                },
            )

        needs_norm = (
            sample_rate != _TARGET_SAMPLE_RATE or channels != _TARGET_CHANNELS or sample_width != 2
        )
        return AudioInspection(
            format=AudioFormat.WAV,
            sample_rate_hz=sample_rate,
            channels=channels,
            duration_seconds=round(duration_seconds, 3),
            file_size_bytes=file_size,
            needs_normalization=needs_norm,
        )

    def _inspect_with_ffprobe(
        self,
        *,
        source_path: Path,
        declared_format: AudioFormat,
        file_size: int,
        max_duration_seconds: int,
    ) -> AudioInspection:
        ffprobe_path = self._resolve_ffprobe()
        if ffprobe_path is None:
            raise UnsupportedMediaError(
                f"Format '.{declared_format.value}' requires FFprobe/FFmpeg on the host",
                details={"format": declared_format.value},
            )

        cmd = [
            ffprobe_path,
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type,sample_rate,channels",
            "-of",
            "json",
            str(source_path),
        ]
        try:
            proc = subprocess.run(  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                timeout=self._subprocess_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise AudioProcessingError("Audio inspection timed out") from exc
        except OSError as exc:
            raise AudioProcessingError("Failed to execute audio inspection tool") from exc

        if proc.returncode != 0:
            raise AudioProcessingError(
                f"Corrupt or unreadable {declared_format.value} audio file",
                details={"format": declared_format.value},
            )

        try:
            probe_data = json.loads(proc.stdout)
        except json.JSONDecodeError as exc:
            raise AudioProcessingError("Invalid metadata returned by audio probe") from exc

        streams = probe_data.get("streams", [])
        audio_stream = next(
            (stream for stream in streams if stream.get("codec_type") == "audio"),
            None,
        )
        if audio_stream is None:
            raise AudioProcessingError("No valid audio stream found in uploaded file")

        try:
            sample_rate = int(audio_stream["sample_rate"])
            channels = int(audio_stream["channels"])
            duration_seconds = float(probe_data["format"]["duration"])
        except (KeyError, TypeError, ValueError) as exc:
            raise AudioProcessingError("Incomplete audio stream metadata") from exc

        if sample_rate <= 0 or channels <= 0 or duration_seconds <= 0.0:
            raise AudioProcessingError(
                "Audio stream has invalid sample rate, channels, or duration"
            )
        if duration_seconds > max_duration_seconds:
            raise AudioProcessingError(
                f"Audio duration ({duration_seconds:.2f}s) exceeds maximum allowed "
                f"{max_duration_seconds}s",
                details={
                    "duration_seconds": round(duration_seconds, 3),
                    "max_duration_seconds": max_duration_seconds,
                },
            )

        return AudioInspection(
            format=declared_format,
            sample_rate_hz=sample_rate,
            channels=channels,
            duration_seconds=round(duration_seconds, 3),
            file_size_bytes=file_size,
            needs_normalization=True,
        )

    def _normalize_to_wav(
        self,
        *,
        ffmpeg_path: str,
        source_path: Path,
        work_dir: Path,
    ) -> Path:
        output_path = work_dir / f"{uuid4().hex}_normalized.wav"
        cmd = [
            ffmpeg_path,
            "-y",
            "-i",
            str(source_path),
            "-vn",
            "-ac",
            str(_TARGET_CHANNELS),
            "-ar",
            str(_TARGET_SAMPLE_RATE),
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ]
        try:
            proc = subprocess.run(  # noqa: S603
                cmd,
                capture_output=True,
                text=True,
                timeout=self._subprocess_timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            output_path.unlink(missing_ok=True)
            raise AudioProcessingError("Audio normalization timed out") from exc
        except OSError as exc:
            output_path.unlink(missing_ok=True)
            raise AudioProcessingError("Failed to invoke FFmpeg for normalization") from exc

        if proc.returncode != 0 or not output_path.exists() or output_path.stat().st_size == 0:
            output_path.unlink(missing_ok=True)
            raise AudioProcessingError("FFmpeg failed to normalize uploaded audio")

        return output_path
