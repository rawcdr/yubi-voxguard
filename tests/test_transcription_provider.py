"""Unit tests for GroqTranscriptionProvider using mocked Groq SDK responses and errors."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from groq import APITimeoutError, AuthenticationError, RateLimitError

from voxguard.core.exceptions import AudioProcessingError, TranscriptionProviderError
from voxguard.domain.enums import AudioFormat, SpeakerRole
from voxguard.domain.transcription import AudioInspection
from voxguard.transcription import GroqTranscriptionProvider


def _sample_inspection() -> AudioInspection:
    return AudioInspection(
        format=AudioFormat.WAV,
        sample_rate_hz=16000,
        channels=1,
        duration_seconds=5.0,
        file_size_bytes=160044,
    )


def _dummy_audio_file(tmp_path: Path) -> Path:
    path = tmp_path / "audio.wav"
    path.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
    return path


def _http_response(status_code: int) -> httpx.Response:
    return httpx.Response(
        status_code=status_code,
        request=httpx.Request("POST", "https://api.groq.com/openai/v1/audio/transcriptions"),
    )


def test_groq_provider_success_normalizes_segments_and_unknown_speaker(tmp_path: Path) -> None:
    """Provider normalizes timestamped segments and defaults undiarized speaker to unknown."""
    audio_path = _dummy_audio_file(tmp_path)
    captured_calls: list[dict[str, Any]] = []

    class _FakeTranscriptions:
        def create(self, **kwargs: Any) -> Any:
            captured_calls.append(kwargs)
            return SimpleNamespace(
                text="Hello, I need loan details. Sure, happy to help.",
                language="en",
                duration=4.8,
                segments=[
                    {"start": 0.0, "end": 2.1, "text": "Hello, I need loan details."},
                    {
                        "start": 2.2,
                        "end": 4.8,
                        "text": "Sure, happy to help.",
                        "speaker": "SPEAKER_01",
                        "confidence": 0.94,
                    },
                ],
            )

    fake_client = SimpleNamespace(audio=SimpleNamespace(transcriptions=_FakeTranscriptions()))
    provider = GroqTranscriptionProvider(
        api_key="gsk_test_mock_key_123456",
        model="whisper-large-v3-turbo",
        client_factory=lambda _k, _t: fake_client,
    )

    result = provider.transcribe(
        audio_path,
        call_id=uuid4(),
        audio_sha256="abc123",
        inspection=_sample_inspection(),
        language="en",
    )

    assert len(captured_calls) == 1
    assert captured_calls[0]["model"] == "whisper-large-v3-turbo"
    assert captured_calls[0]["language"] == "en"
    assert result.metadata.provider == "groq"
    assert result.metadata.diarized is True
    assert len(result.segments) == 2

    # Undiarized segment defaults to UNKNOWN and confidence remains None when not provided.
    assert result.segments[0].speaker == SpeakerRole.UNKNOWN
    assert result.segments[0].speaker_label is None
    assert result.segments[0].confidence is None

    # Diarized label "SPEAKER_01" is preserved without guessing agent/customer identity.
    assert result.segments[1].speaker == SpeakerRole.UNKNOWN
    assert result.segments[1].speaker_label == "SPEAKER_01"
    assert result.segments[1].confidence == 0.94


def test_groq_provider_auth_failure_does_not_retry_or_leak_key(tmp_path: Path) -> None:
    """AuthenticationError fails fast without retries and never exposes the API key."""
    audio_path = _dummy_audio_file(tmp_path)
    secret_key = "gsk_super_secret_should_not_leak"  # noqa: S105
    attempts = 0

    class _FakeTranscriptions:
        def create(self, **_kwargs: Any) -> Any:
            nonlocal attempts
            attempts += 1
            raise AuthenticationError(
                message="Invalid API key",
                response=_http_response(401),
                body={"error": {"message": "invalid_api_key"}},
            )

    fake_client = SimpleNamespace(audio=SimpleNamespace(transcriptions=_FakeTranscriptions()))
    provider = GroqTranscriptionProvider(
        api_key=secret_key,
        model="whisper-large-v3-turbo",
        max_retries=2,
        client_factory=lambda _k, _t: fake_client,
        sleep_fn=lambda _s: None,
    )

    with pytest.raises(TranscriptionProviderError) as exc_info:
        provider.transcribe(
            audio_path,
            call_id=uuid4(),
            audio_sha256="abc",
            inspection=_sample_inspection(),
        )

    assert attempts == 1
    assert exc_info.value.error_code == "auth_failed"
    assert exc_info.value.status_code == 502
    assert secret_key not in exc_info.value.message


def test_groq_provider_retries_transient_timeout_and_rate_limit(tmp_path: Path) -> None:
    """Transient APITimeoutError and RateLimitError retry up to configured max_retries."""
    audio_path = _dummy_audio_file(tmp_path)
    attempts = 0

    class _TimeoutTranscriptions:
        def create(self, **_kwargs: Any) -> Any:
            nonlocal attempts
            attempts += 1
            raise APITimeoutError(
                request=httpx.Request("POST", "https://api.groq.com/openai/v1/audio/transcriptions")
            )

    provider_timeout = GroqTranscriptionProvider(
        api_key="gsk_test_1234567890",
        model="whisper-large-v3-turbo",
        max_retries=2,
        client_factory=lambda _k, _t: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=_TimeoutTranscriptions())
        ),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(TranscriptionProviderError) as timeout_exc:
        provider_timeout.transcribe(
            audio_path,
            call_id=uuid4(),
            audio_sha256="abc",
            inspection=_sample_inspection(),
        )
    assert attempts == 3
    assert timeout_exc.value.error_code == "timeout"
    assert timeout_exc.value.status_code == 504

    rate_attempts = 0

    class _RateLimitThenSuccess:
        def create(self, **_kwargs: Any) -> Any:
            nonlocal rate_attempts
            rate_attempts += 1
            if rate_attempts == 1:
                raise RateLimitError(
                    message="Rate limit",
                    response=_http_response(429),
                    body=None,
                )
            return SimpleNamespace(
                text="Recovered after backoff.",
                language="en",
                duration=2.0,
                segments=[{"start": 0.0, "end": 2.0, "text": "Recovered after backoff."}],
            )

    provider_retry = GroqTranscriptionProvider(
        api_key="gsk_test_1234567890",
        model="whisper-large-v3-turbo",
        max_retries=2,
        client_factory=lambda _k, _t: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=_RateLimitThenSuccess())
        ),
        sleep_fn=lambda _s: None,
    )
    recovered = provider_retry.transcribe(
        audio_path,
        call_id=uuid4(),
        audio_sha256="abc",
        inspection=_sample_inspection(),
    )
    assert rate_attempts == 2
    assert recovered.text == "Recovered after backoff."


def test_groq_provider_rejects_exhausted_rate_limit_and_malformed_response(
    tmp_path: Path,
) -> None:
    """Exhausted RateLimitError raises 429 and malformed response raises 502."""
    audio_path = _dummy_audio_file(tmp_path)

    class _AlwaysRateLimited:
        def create(self, **_kwargs: Any) -> Any:
            raise RateLimitError(
                message="Too many requests", response=_http_response(429), body=None
            )

    provider_rl = GroqTranscriptionProvider(
        api_key="gsk_test_1234567890",
        model="whisper-large-v3-turbo",
        max_retries=1,
        client_factory=lambda _k, _t: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=_AlwaysRateLimited())
        ),
        sleep_fn=lambda _s: None,
    )
    with pytest.raises(TranscriptionProviderError) as rl_exc:
        provider_rl.transcribe(
            audio_path,
            call_id=uuid4(),
            audio_sha256="abc",
            inspection=_sample_inspection(),
        )
    assert rl_exc.value.status_code == 429

    class _MalformedResponse:
        def create(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                text="Out of order segments",
                segments=[
                    {"start": 3.0, "end": 4.0, "text": "Later"},
                    {"start": 1.0, "end": 2.0, "text": "Earlier"},
                ],
            )

    provider_bad = GroqTranscriptionProvider(
        api_key="gsk_test_1234567890",
        model="whisper-large-v3-turbo",
        client_factory=lambda _k, _t: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=_MalformedResponse())
        ),
    )
    with pytest.raises(TranscriptionProviderError) as bad_exc:
        provider_bad.transcribe(
            audio_path,
            call_id=uuid4(),
            audio_sha256="abc",
            inspection=_sample_inspection(),
        )
    assert bad_exc.value.error_code == "malformed_response"
    assert bad_exc.value.status_code == 502

    class _SilentResponse:
        def create(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(text="   ", segments=[])

    provider_silent = GroqTranscriptionProvider(
        api_key="gsk_test_1234567890",
        model="whisper-large-v3-turbo",
        client_factory=lambda _k, _t: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=_SilentResponse())
        ),
    )
    with pytest.raises(AudioProcessingError, match="No transcribable speech"):
        provider_silent.transcribe(
            audio_path,
            call_id=uuid4(),
            audio_sha256="abc",
            inspection=_sample_inspection(),
        )


def test_groq_provider_rejects_segment_exceeding_recording_duration(tmp_path: Path) -> None:
    """Segments ending beyond recording duration (+tolerance) fail as malformed_response."""
    audio_path = _dummy_audio_file(tmp_path)

    class _ExceedingDurationResponse:
        def create(self, **_kwargs: Any) -> Any:
            return SimpleNamespace(
                text="Segment exceeds audio duration.",
                duration=3.0,
                segments=[{"start": 0.0, "end": 5.5, "text": "Segment exceeds audio duration."}],
            )

    provider = GroqTranscriptionProvider(
        api_key="gsk_test_1234567890",
        model="whisper-large-v3-turbo",
        client_factory=lambda _k, _t: SimpleNamespace(
            audio=SimpleNamespace(transcriptions=_ExceedingDurationResponse())
        ),
    )
    with pytest.raises(TranscriptionProviderError) as exc_info:
        provider.transcribe(
            audio_path,
            call_id=uuid4(),
            audio_sha256="abc",
            inspection=_sample_inspection(),
        )
    assert exc_info.value.error_code == "malformed_response"
    assert exc_info.value.status_code == 502
