"""Tests for audio validation, FFmpeg/WAV processing, and temp file handling."""

import io
import json
import subprocess
import wave
from pathlib import Path

import pytest

from voxguard.audio import (
    FFmpegAudioProcessor,
    managed_temp_dir,
    sniff_audio_format,
    validate_declared_extension,
)
from voxguard.core.exceptions import AudioProcessingError, UnsupportedMediaError
from voxguard.domain.enums import AudioFormat


def _make_wav_bytes(
    *,
    duration_seconds: float = 1.0,
    sample_rate: int = 16000,
    channels: int = 1,
) -> bytes:
    buf = io.BytesIO()
    frame_count = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(channels)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x00\x00" * frame_count * channels)
    return buf.getvalue()


def test_validate_declared_extension_blocks_traversal_and_unknown_types() -> None:
    """Extension validator allows supported formats and rejects traversal/invalid types."""
    assert validate_declared_extension("call.wav", "audio/wav") == AudioFormat.WAV
    assert validate_declared_extension("call.mp3", "audio/mpeg") == AudioFormat.MP3
    assert validate_declared_extension("call.m4a", "audio/mp4") == AudioFormat.M4A

    with pytest.raises(UnsupportedMediaError):
        validate_declared_extension("notes.txt", "text/plain")

    with pytest.raises(AudioProcessingError, match="traversal"):
        validate_declared_extension("../../etc/passwd.wav", "audio/wav")

    with pytest.raises(AudioProcessingError, match="traversal"):
        validate_declared_extension(r"subdir\call.wav", "audio/wav")


def test_sniff_audio_format_and_wav_inspection(tmp_path: Path) -> None:
    """Valid WAV passes native inspection and detects duration/channels/sample rate."""
    wav_path = tmp_path / "sample.wav"
    wav_path.write_bytes(_make_wav_bytes(duration_seconds=1.5, sample_rate=16000, channels=1))

    assert sniff_audio_format(wav_path.read_bytes()[:64]) == AudioFormat.WAV

    processor = FFmpegAudioProcessor()
    prepared = processor.inspect_and_prepare(
        source_path=wav_path,
        declared_format=AudioFormat.WAV,
        max_duration_seconds=60,
        max_bytes=5 * 1024 * 1024,
        work_dir=tmp_path,
    )
    assert prepared.inspection.format == AudioFormat.WAV
    assert prepared.inspection.sample_rate_hz == 16000
    assert prepared.inspection.channels == 1
    assert prepared.inspection.duration_seconds == 1.5
    assert prepared.normalized is False


def test_processor_rejects_mismatched_content_and_corrupt_wav(tmp_path: Path) -> None:
    """Processor rejects spoofed extensions and corrupt WAV headers."""
    fake_wav = tmp_path / "fake.wav"
    fake_wav.write_bytes(b"Not actually audio data at all")
    processor = FFmpegAudioProcessor()

    with pytest.raises(AudioProcessingError, match="unrecognized"):
        processor.inspect_and_prepare(
            source_path=fake_wav,
            declared_format=AudioFormat.WAV,
            max_duration_seconds=60,
            max_bytes=1024 * 1024,
            work_dir=tmp_path,
        )

    mp3_as_wav = tmp_path / "mismatch.wav"
    mp3_as_wav.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\x00" * 64)
    with pytest.raises(AudioProcessingError, match="does not match"):
        processor.inspect_and_prepare(
            source_path=mp3_as_wav,
            declared_format=AudioFormat.WAV,
            max_duration_seconds=60,
            max_bytes=1024 * 1024,
            work_dir=tmp_path,
        )

    corrupt_wav = tmp_path / "corrupt.wav"
    corrupt_wav.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt \x10\x00\x00\x00corrupt")
    with pytest.raises(AudioProcessingError, match="Corrupt"):
        processor.inspect_and_prepare(
            source_path=corrupt_wav,
            declared_format=AudioFormat.WAV,
            max_duration_seconds=60,
            max_bytes=1024 * 1024,
            work_dir=tmp_path,
        )


def test_processor_rejects_duration_over_limit(tmp_path: Path) -> None:
    """Audio exceeding configured max duration fails with AudioProcessingError."""
    wav_path = tmp_path / "too_long.wav"
    wav_path.write_bytes(_make_wav_bytes(duration_seconds=3.0))

    processor = FFmpegAudioProcessor()
    with pytest.raises(AudioProcessingError, match="exceeds maximum"):
        processor.inspect_and_prepare(
            source_path=wav_path,
            declared_format=AudioFormat.WAV,
            max_duration_seconds=2,
            max_bytes=1024 * 1024,
            work_dir=tmp_path,
        )


def test_mp3_processing_with_mocked_ffprobe_and_ffmpeg(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """MP3 files are probed with ffprobe and normalized via ffmpeg when available."""
    mp3_path = tmp_path / "recording.mp3"
    mp3_path.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00" + b"\xff\xfb\x90\x00" * 16)

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        exe = Path(cmd[0]).name
        if "ffprobe" in exe:
            payload = {
                "format": {"duration": "4.25"},
                "streams": [{"codec_type": "audio", "sample_rate": "44100", "channels": 2}],
            }
            return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")
        out_path = Path(cmd[-1])
        out_path.write_bytes(_make_wav_bytes(duration_seconds=4.25, sample_rate=16000, channels=1))
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", _fake_run)
    processor = FFmpegAudioProcessor(ffmpeg_bin="ffmpeg", ffprobe_bin="ffprobe")
    prepared = processor.inspect_and_prepare(
        source_path=mp3_path,
        declared_format=AudioFormat.MP3,
        max_duration_seconds=60,
        max_bytes=5 * 1024 * 1024,
        work_dir=tmp_path,
    )
    assert prepared.normalized is True
    assert prepared.upload_path.exists()
    assert prepared.inspection.format == AudioFormat.MP3
    assert prepared.inspection.channels == 2
    assert prepared.inspection.duration_seconds == 4.25


def test_managed_temp_dir_cleans_up_after_exception(tmp_path: Path) -> None:
    """Temporary directories and contained audio files are removed even on errors."""
    created_dir: Path | None = None
    with pytest.raises(RuntimeError), managed_temp_dir(str(tmp_path)) as work_dir:
        created_dir = work_dir
        (work_dir / "temp_audio.wav").write_bytes(b"RIFF")
        assert work_dir.exists()
        raise RuntimeError("boom")

    assert created_dir is not None
    assert not created_dir.exists()
