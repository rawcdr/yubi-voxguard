"""Integration tests for POST /api/v1/calls/{call_id}/audio and Phase 2 workflows."""

import io
import wave
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, func, select

from voxguard.api.dependencies import get_audio_processor, get_transcription_provider
from voxguard.audio import PreparedAudio
from voxguard.core.config import Settings, get_settings
from voxguard.core.exceptions import TranscriptionProviderError
from voxguard.db import (
    ConversationTurnORM,
    TranscriptionRecordORM,
    create_session_factory,
)
from voxguard.domain.enums import AudioFormat, SpeakerRole
from voxguard.domain.transcription import (
    AudioInspection,
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)


def _wav_bytes(duration_seconds: float = 2.0, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    frames = int(duration_seconds * sample_rate)
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"\x01\x00" * frames)
    return buf.getvalue()


class _StubTranscriptionProvider:
    def __init__(self, *, error: Exception | None = None) -> None:
        self.calls: int = 0
        self._error = error

    def transcribe(
        self,
        _audio_path: Path,
        *,
        call_id: UUID,
        audio_sha256: str,
        inspection: AudioInspection,
        language: str | None = None,
    ) -> TranscriptionResult:
        self.calls += 1
        if self._error is not None:
            raise self._error
        dur = inspection.duration_seconds
        mid = round(dur * 0.55, 3)
        gap = round(min(dur, mid + 0.1), 3)
        return TranscriptionResult(
            call_id=call_id,
            text="  Hello there.   My account number is ending 1234. ",
            segments=(
                TranscriptSegment(
                    sequence_number=1,
                    start_seconds=0.0,
                    end_seconds=mid,
                    text="  Hello there. ",
                    speaker=SpeakerRole.UNKNOWN,
                    speaker_label=None,
                    confidence=None,
                ),
                TranscriptSegment(
                    sequence_number=2,
                    start_seconds=gap,
                    end_seconds=dur,
                    text="  My account number is ending 1234. ",
                    speaker=SpeakerRole.UNKNOWN,
                    speaker_label="SPEAKER_00",
                    confidence=0.91,
                ),
            ),
            metadata=TranscriptionMetadata(
                provider="groq",
                model="whisper-large-v3-turbo",
                language=language or "en",
                duration_seconds=dur,
                source_format=inspection.format.value,
                sample_rate_hz=inspection.sample_rate_hz,
                channels=inspection.channels,
                diarized=True,
                segment_count=2,
            ),
            audio_sha256=audio_sha256,
        )


def _create_audio_call(client: TestClient, external_id: str = "audio-call-001") -> str:
    resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": external_id,
            "started_at": "2026-12-03T12:00:00Z",
            "source": "audio",
            "metadata": {"channel": "sip"},
        },
    )
    assert resp.status_code == 201
    assert resp.json()["call"]["turn_count"] == 0
    return str(resp.json()["call"]["id"])


def test_audio_upload_wav_success_maps_turns_and_cleans_temp_files(
    test_app: FastAPI,
    client: TestClient,
    db_engine: Engine,
    tmp_path: Path,
) -> None:
    """Valid WAV upload transcribes, maps UTC turns verbatim, and leaves temp dir empty."""
    temp_root = tmp_path / "audio_tmp"
    custom_settings = Settings(
        _env_file=None,
        app_env="test",
        dashboard_auth_required=False,
        dashboard_admin_password=None,
        audio_temp_directory=str(temp_root),
        audio_max_file_size_mb=5,
        audio_max_duration_seconds=60,
    )
    stub_provider = _StubTranscriptionProvider()
    test_app.dependency_overrides[get_settings] = lambda: custom_settings
    test_app.dependency_overrides[get_transcription_provider] = lambda: stub_provider

    call_id = _create_audio_call(client, "audio-wav-success")
    resp = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("recording.wav", _wav_bytes(2.0), "audio/wav")},
        data={"language": "en"},
        headers={"X-Correlation-ID": "cid-audio-001"},
    )

    assert resp.status_code == 201
    assert resp.headers["X-Correlation-ID"] == "cid-audio-001"
    body = resp.json()
    assert body["idempotent_replay"] is False
    assert body["call"]["turn_count"] == 2
    assert body["transcription"]["metadata"]["model"] == "whisper-large-v3-turbo"
    assert body["turns"][0]["speaker"] == "unknown"
    assert body["turns"][0]["content"] == "  Hello there. "
    assert body["turns"][0]["timestamp"] == "2026-12-03T12:00:00Z"
    assert body["turns"][1]["timestamp"] == "2026-12-03T12:00:01.200000Z"
    assert body["turns"][1]["speaker"] == "unknown"
    assert body["turns"][1]["speaker_label"] == "SPEAKER_00"
    assert body["turns"][1]["confidence"] == 0.91

    # Guaranteed temporary file cleanup
    assert list(temp_root.iterdir()) == []

    # Verify turns endpoint reflects transcribed turns
    turns_resp = client.get(f"/api/v1/calls/{call_id}/turns")
    assert turns_resp.status_code == 200
    assert turns_resp.json()["total"] == 2

    with create_session_factory(db_engine)() as session:
        assert (
            session.execute(select(func.count()).select_from(TranscriptionRecordORM)).scalar_one()
            == 1
        )
        assert (
            session.execute(select(func.count()).select_from(ConversationTurnORM)).scalar_one() == 2
        )


def test_audio_upload_mp3_supported_via_processor_abstraction(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """MP3 upload succeeds when AudioProcessor supports MP3 codecs."""

    class _FakeMP3Processor:
        def inspect_and_prepare(
            self,
            source_path: Path,
            declared_format: AudioFormat,
            **_kwargs: Any,
        ) -> PreparedAudio:
            return PreparedAudio(
                upload_path=source_path,
                inspection=AudioInspection(
                    format=declared_format,
                    sample_rate_hz=44100,
                    channels=2,
                    duration_seconds=3.5,
                    file_size_bytes=source_path.stat().st_size,
                ),
                normalized=True,
            )

    test_app.dependency_overrides[get_audio_processor] = lambda: _FakeMP3Processor()
    test_app.dependency_overrides[get_transcription_provider] = lambda: _StubTranscriptionProvider()

    call_id = _create_audio_call(client, "audio-mp3-success")
    resp = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("call.mp3", b"ID3\x03\x00" + b"\x00" * 64, "audio/mpeg")},
    )
    assert resp.status_code == 201
    assert resp.json()["transcription"]["metadata"]["source_format"] == "mp3"


def test_audio_upload_validation_and_error_cases(
    test_app: FastAPI,
    client: TestClient,
    tmp_path: Path,
) -> None:
    """Invalid extensions, mismatched content, oversized files, and corrupt WAV fail."""
    temp_root = tmp_path / "audio_err_tmp"
    custom_settings = Settings(
        _env_file=None,
        app_env="test",
        dashboard_auth_required=False,
        dashboard_admin_password=None,
        audio_temp_directory=str(temp_root),
        audio_max_file_size_mb=1,
        audio_max_duration_seconds=5,
    )
    test_app.dependency_overrides[get_settings] = lambda: custom_settings
    test_app.dependency_overrides[get_transcription_provider] = lambda: _StubTranscriptionProvider()

    # Nonexistent call -> 404
    missing_resp = client.post(
        "/api/v1/calls/00000000-0000-0000-0000-000000000099/audio",
        files={"file": ("recording.wav", _wav_bytes(1.0), "audio/wav")},
    )
    assert missing_resp.status_code == 404

    call_id = _create_audio_call(client, "audio-errors-001")

    # Invalid extension -> 415
    bad_ext = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("notes.txt", b"hello", "text/plain")},
    )
    assert bad_ext.status_code == 415

    # Path traversal filename -> 422
    traversal = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("../../evil.wav", _wav_bytes(1.0), "audio/wav")},
    )
    assert traversal.status_code == 422

    # Incorrect file content inside .wav -> 422
    bad_content = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("spoofed.wav", b"not really wav content", "audio/wav")},
    )
    assert bad_content.status_code == 422

    # Corrupt WAV header -> 422
    corrupt_wav = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("corrupt.wav", b"RIFF\x24\x00\x00\x00WAVEfmt bad", "audio/wav")},
    )
    assert corrupt_wav.status_code == 422

    # Oversized file (> 1 MB) -> 413
    oversized = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("big.wav", b"RIFF" + b"\x00" * (1024 * 1024 + 64), "audio/wav")},
    )
    assert oversized.status_code == 413

    # Verify no temp files leaked across all failed requests
    assert list(temp_root.iterdir()) == []


def test_repeated_transcription_and_non_overwrite_invariants(
    test_app: FastAPI,
    client: TestClient,
) -> None:
    """Identical audio replays idempotently; differing audio or pre-existing text returns 409."""
    stub_provider = _StubTranscriptionProvider()
    test_app.dependency_overrides[get_transcription_provider] = lambda: stub_provider

    # Case 1: Repeated identical audio -> 200 idempotent replay without re-calling provider
    call_id = _create_audio_call(client, "audio-replay-001")
    wav_one = _wav_bytes(1.5)
    first = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("rec.wav", wav_one, "audio/wav")},
    )
    second = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("rec.wav", wav_one, "audio/wav")},
    )
    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["idempotent_replay"] is True
    assert first.json()["transcription"]["id"] == second.json()["transcription"]["id"]
    assert stub_provider.calls == 1

    # Case 2: Different audio on already-transcribed call -> 409 Conflict
    wav_different = _wav_bytes(2.5)
    conflict = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("other.wav", wav_different, "audio/wav")},
    )
    assert conflict.status_code == 409

    # Case 3: Audio upload on text-ingested call -> 409 Conflict
    text_call_resp = client.post(
        "/api/v1/calls",
        json={
            "external_call_id": "text-call-no-overwrite",
            "started_at": "2026-12-03T12:00:00Z",
            "turns": [
                {
                    "sequence_number": 1,
                    "speaker": "agent",
                    "content": "Existing text turn",
                    "timestamp": "2026-12-03T12:00:01Z",
                }
            ],
        },
    )
    assert text_call_resp.status_code == 201
    text_call_id = text_call_resp.json()["call"]["id"]
    overwrite_attempt = client.post(
        f"/api/v1/calls/{text_call_id}/audio",
        files={"file": ("rec.wav", wav_one, "audio/wav")},
    )
    assert overwrite_attempt.status_code == 409


@pytest.mark.parametrize(
    ("error_code", "status_code"),
    [
        ("auth_failed", 502),
        ("rate_limited", 429),
        ("timeout", 504),
        ("malformed_response", 502),
    ],
)
def test_provider_errors_propagate_clean_http_statuses(
    test_app: FastAPI,
    client: TestClient,
    error_code: str,
    status_code: int,
) -> None:
    """STT provider failures map cleanly to structured HTTP responses."""
    stub = _StubTranscriptionProvider(
        error=TranscriptionProviderError(
            f"Simulated {error_code}",
            error_code=error_code,
            status_code=status_code,
        )
    )
    test_app.dependency_overrides[get_transcription_provider] = lambda: stub

    call_id = _create_audio_call(client, f"audio-provider-err-{error_code}")
    resp = client.post(
        f"/api/v1/calls/{call_id}/audio",
        files={"file": ("rec.wav", _wav_bytes(1.0), "audio/wav")},
    )
    assert resp.status_code == status_code
    assert "correlation_id" in resp.json()
