"""Speech-to-text provider abstraction and Groq Whisper implementation."""

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from groq import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    Groq,
    GroqError,
    InternalServerError,
    RateLimitError,
)

from voxguard.core.exceptions import AudioProcessingError, TranscriptionProviderError
from voxguard.domain.enums import SpeakerRole
from voxguard.domain.transcription import (
    AudioInspection,
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)


class TranscriptionProvider(Protocol):
    """Protocol for pluggable speech-to-text providers."""

    def transcribe(
        self,
        audio_path: Path,
        *,
        call_id: UUID,
        audio_sha256: str,
        inspection: AudioInspection,
        language: str | None = None,
    ) -> TranscriptionResult:
        """Transcribe a validated audio file into a normalized TranscriptionResult."""
        ...


def _extract_attr(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _map_speaker_role(raw_label: object) -> tuple[SpeakerRole, str | None]:
    if not isinstance(raw_label, str) or not raw_label.strip():
        return SpeakerRole.UNKNOWN, None

    cleaned = raw_label.strip()
    lowered = cleaned.lower()
    if lowered in ("agent", "customer", "system", "unknown"):
        return SpeakerRole(lowered), cleaned
    # Preserve raw diarization label without guessing agent vs customer identity.
    return SpeakerRole.UNKNOWN, cleaned


def _extract_confidence(segment_obj: Any) -> float | None:
    raw_conf = _extract_attr(segment_obj, "confidence")
    if isinstance(raw_conf, (int, float)) and not isinstance(raw_conf, bool):
        value = float(raw_conf)
        if 0.0 <= value <= 1.0:
            return value
        raise TranscriptionProviderError(
            "Provider returned out-of-range segment confidence",
            error_code="malformed_response",
            status_code=502,
        )
    return None


class GroqTranscriptionProvider:
    """Groq Whisper transcription provider with selective retries and strict normalization."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        timeout_seconds: float = 60.0,
        max_retries: int = 2,
        client_factory: Callable[[str, float], Any] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key.strip() if api_key else None
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._client_factory = client_factory or (
            lambda key, timeout: Groq(api_key=key, timeout=timeout, max_retries=0)
        )
        self._sleep = sleep_fn

    def transcribe(
        self,
        audio_path: Path,
        *,
        call_id: UUID,
        audio_sha256: str,
        inspection: AudioInspection,
        language: str | None = None,
    ) -> TranscriptionResult:
        """Send audio to Groq STT API and normalize response into domain entities."""
        if not self._api_key:
            raise TranscriptionProviderError(
                "GROQ_API_KEY is not configured for speech-to-text transcription",
                error_code="missing_credentials",
                status_code=503,
            )

        client = self._client_factory(self._api_key, self._timeout_seconds)
        raw_response = self._execute_with_retries(
            client=client,
            audio_path=audio_path,
            language=language,
        )
        return self._normalize_response(
            raw_response=raw_response,
            call_id=call_id,
            audio_sha256=audio_sha256,
            inspection=inspection,
            requested_language=language,
        )

    def _execute_with_retries(
        self,
        *,
        client: Any,
        audio_path: Path,
        language: str | None,
    ) -> Any:
        attempts = self._max_retries + 1
        for attempt in range(attempts):
            try:
                with audio_path.open("rb") as audio_file:
                    kwargs: dict[str, Any] = {
                        "file": (audio_path.name, audio_file),
                        "model": self._model,
                        "response_format": "verbose_json",
                        "timestamp_granularities": ["segment"],
                    }
                    if language:
                        kwargs["language"] = language
                    return client.audio.transcriptions.create(**kwargs)
            except AuthenticationError as exc:
                raise TranscriptionProviderError(
                    "Groq STT authentication failed",
                    error_code="auth_failed",
                    status_code=502,
                ) from exc
            except BadRequestError as exc:
                raise TranscriptionProviderError(
                    "Groq STT rejected the audio transcription request",
                    error_code="bad_request",
                    status_code=422,
                ) from exc
            except RateLimitError as exc:
                if attempt + 1 < attempts:
                    self._sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                raise TranscriptionProviderError(
                    "Groq STT rate limit exceeded",
                    error_code="rate_limited",
                    status_code=429,
                ) from exc
            except (APITimeoutError, TimeoutError) as exc:
                if attempt + 1 < attempts:
                    self._sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                raise TranscriptionProviderError(
                    "Groq STT transcription request timed out",
                    error_code="timeout",
                    status_code=504,
                ) from exc
            except (APIConnectionError, InternalServerError) as exc:
                if attempt + 1 < attempts:
                    self._sleep(min(0.5 * (2**attempt), 4.0))
                    continue
                raise TranscriptionProviderError(
                    "Groq STT service temporarily unavailable",
                    error_code="upstream_unavailable",
                    status_code=503,
                ) from exc
            except GroqError as exc:
                raise TranscriptionProviderError(
                    "Groq STT upstream error",
                    error_code="upstream_error",
                    status_code=502,
                ) from exc

        raise TranscriptionProviderError(
            "Groq STT failed after retries",
            error_code="upstream_error",
            status_code=502,
        )

    def _normalize_response(
        self,
        *,
        raw_response: Any,
        call_id: UUID,
        audio_sha256: str,
        inspection: AudioInspection,
        requested_language: str | None,
    ) -> TranscriptionResult:
        raw_text = _extract_attr(raw_response, "text")
        if not isinstance(raw_text, str):
            raise TranscriptionProviderError(
                "Groq STT response missing valid 'text' field",
                error_code="malformed_response",
                status_code=502,
            )

        raw_segments = _extract_attr(raw_response, "segments")
        if raw_segments is not None and not isinstance(raw_segments, list):
            raise TranscriptionProviderError(
                "Groq STT response 'segments' field must be a list",
                error_code="malformed_response",
                status_code=502,
            )

        raw_language = _extract_attr(raw_response, "language")
        language = (
            raw_language.strip()
            if isinstance(raw_language, str) and raw_language.strip()
            else requested_language
        )

        raw_duration = _extract_attr(raw_response, "duration")
        duration_seconds: float | None = inspection.duration_seconds
        if raw_duration is not None:
            if not isinstance(raw_duration, (int, float)) or isinstance(raw_duration, bool):
                raise TranscriptionProviderError(
                    "Groq STT response 'duration' must be numeric",
                    error_code="malformed_response",
                    status_code=502,
                )
            if float(raw_duration) < 0.0:
                raise TranscriptionProviderError(
                    "Groq STT response 'duration' cannot be negative",
                    error_code="malformed_response",
                    status_code=502,
                )
            duration_seconds = float(raw_duration)

        normalized_segments: list[TranscriptSegment] = []
        any_diarized = False

        if raw_segments:
            prev_start = 0.0
            for seg in raw_segments:
                start_val = _extract_attr(seg, "start")
                end_val = _extract_attr(seg, "end")
                seg_text = _extract_attr(seg, "text")

                if (
                    not isinstance(start_val, (int, float))
                    or isinstance(start_val, bool)
                    or not isinstance(end_val, (int, float))
                    or isinstance(end_val, bool)
                    or not isinstance(seg_text, str)
                ):
                    raise TranscriptionProviderError(
                        "Groq STT response contains malformed transcript segment",
                        error_code="malformed_response",
                        status_code=502,
                    )

                start_f = float(start_val)
                end_f = float(end_val)
                if start_f < 0.0 or end_f < start_f or start_f < prev_start:
                    raise TranscriptionProviderError(
                        "Groq STT response contains out-of-order or invalid segment timestamps",
                        error_code="malformed_response",
                        status_code=502,
                    )
                if duration_seconds is not None and end_f > duration_seconds + 0.25:
                    raise TranscriptionProviderError(
                        "Groq STT segment end time exceeds recording duration",
                        error_code="malformed_response",
                        status_code=502,
                        details={
                            "end_seconds": end_f,
                            "duration_seconds": duration_seconds,
                        },
                    )

                if not seg_text.strip():
                    prev_start = start_f
                    continue

                raw_speaker = _extract_attr(seg, "speaker") or _extract_attr(seg, "speaker_label")
                speaker_role, speaker_label = _map_speaker_role(raw_speaker)
                if speaker_label is not None:
                    any_diarized = True

                normalized_segments.append(
                    TranscriptSegment(
                        sequence_number=len(normalized_segments) + 1,
                        start_seconds=round(start_f, 3),
                        end_seconds=round(end_f, 3),
                        text=seg_text,
                        speaker=speaker_role,
                        speaker_label=speaker_label,
                        confidence=_extract_confidence(seg),
                    )
                )
                prev_start = start_f

        if not normalized_segments:
            if not raw_text.strip():
                raise AudioProcessingError("No transcribable speech detected in audio")
            normalized_segments.append(
                TranscriptSegment(
                    sequence_number=1,
                    start_seconds=0.0,
                    end_seconds=round(duration_seconds or inspection.duration_seconds, 3),
                    text=raw_text,
                    speaker=SpeakerRole.UNKNOWN,
                    speaker_label=None,
                    confidence=None,
                )
            )

        metadata = TranscriptionMetadata(
            provider="groq",
            model=self._model,
            language=language,
            duration_seconds=round(duration_seconds, 3) if duration_seconds is not None else None,
            source_format=inspection.format.value,
            sample_rate_hz=inspection.sample_rate_hz,
            channels=inspection.channels,
            diarized=any_diarized,
            segment_count=len(normalized_segments),
        )
        return TranscriptionResult(
            call_id=call_id,
            text=raw_text if raw_text.strip() else " ".join(s.text for s in normalized_segments),
            segments=tuple(normalized_segments),
            metadata=metadata,
            audio_sha256=audio_sha256,
        )
