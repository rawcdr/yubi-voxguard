"""Domain entities for audio inspection and normalized speech-to-text transcripts."""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID, uuid4

from voxguard.core.exceptions import DomainValidationError
from voxguard.domain.enums import AudioFormat, SpeakerRole
from voxguard.domain.models import ensure_utc, utc_now


@dataclass(frozen=True, slots=True)
class AudioInspection:
    """Validated technical characteristics of an uploaded audio file."""

    format: AudioFormat
    sample_rate_hz: int
    channels: int
    duration_seconds: float
    file_size_bytes: int
    needs_normalization: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.format, AudioFormat):
            object.__setattr__(self, "format", AudioFormat(self.format))
        if self.sample_rate_hz <= 0:
            raise DomainValidationError("Audio sample_rate_hz must be positive")
        if self.channels <= 0:
            raise DomainValidationError("Audio channels must be positive")
        if self.duration_seconds <= 0.0:
            raise DomainValidationError("Audio duration_seconds must be positive")
        if self.file_size_bytes <= 0:
            raise DomainValidationError("Audio file_size_bytes must be positive")


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    """Normalized timestamped speech segment from an STT provider."""

    sequence_number: int
    start_seconds: float
    end_seconds: float
    text: str
    speaker: SpeakerRole = SpeakerRole.UNKNOWN
    speaker_label: str | None = None
    confidence: float | None = None

    def __post_init__(self) -> None:
        if self.sequence_number < 0:
            raise DomainValidationError("Segment sequence_number must be non-negative")
        if self.start_seconds < 0.0:
            raise DomainValidationError("Segment start_seconds must be non-negative")
        if self.end_seconds < self.start_seconds:
            raise DomainValidationError(
                "Segment end_seconds cannot be earlier than start_seconds",
                details={
                    "sequence_number": self.sequence_number,
                    "start_seconds": self.start_seconds,
                    "end_seconds": self.end_seconds,
                },
            )
        # Preserve exact recognized text without stripping whitespace.
        if not self.text or not self.text.strip():
            raise DomainValidationError("Segment text must not be empty or whitespace-only")
        if not isinstance(self.speaker, SpeakerRole):
            object.__setattr__(self, "speaker", SpeakerRole(self.speaker))
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise DomainValidationError("Segment confidence must be between 0.0 and 1.0")


@dataclass(frozen=True, slots=True)
class TranscriptionMetadata:
    """Provider, model, language, and audio technical metadata for a transcription."""

    provider: str
    model: str
    language: str | None = None
    duration_seconds: float | None = None
    source_format: str | None = None
    sample_rate_hz: int | None = None
    channels: int | None = None
    diarized: bool = False
    segment_count: int = 0

    def __post_init__(self) -> None:
        if not self.provider.strip():
            raise DomainValidationError("Transcription provider must not be empty")
        if not self.model.strip():
            raise DomainValidationError("Transcription model must not be empty")
        if self.duration_seconds is not None and self.duration_seconds < 0.0:
            raise DomainValidationError("Transcription duration_seconds must be non-negative")
        if self.segment_count < 0:
            raise DomainValidationError("Transcription segment_count must be non-negative")


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Normalized speech-to-text transcription aggregate for a call."""

    call_id: UUID
    text: str
    segments: tuple[TranscriptSegment, ...]
    metadata: TranscriptionMetadata
    audio_sha256: str
    id: UUID = field(default_factory=uuid4)
    created_at: datetime = field(default_factory=utc_now)

    def __post_init__(self) -> None:
        if not self.text or not self.text.strip():
            raise DomainValidationError("TranscriptionResult text must not be empty")
        if not self.segments:
            raise DomainValidationError("TranscriptionResult must contain at least one segment")
        if not self.audio_sha256.strip():
            raise DomainValidationError("TranscriptionResult audio_sha256 must not be empty")

        object.__setattr__(
            self,
            "created_at",
            ensure_utc(self.created_at, "transcription_result.created_at"),
        )

        prev_seq: int | None = None
        prev_start: float | None = None
        max_allowed_end = (
            self.metadata.duration_seconds + 0.25
            if self.metadata.duration_seconds is not None
            else None
        )
        for idx, segment in enumerate(self.segments):
            if idx == 0:
                if segment.sequence_number not in (0, 1):
                    raise DomainValidationError("First segment sequence_number must be 0 or 1")
            elif prev_seq is not None and segment.sequence_number != prev_seq + 1:
                raise DomainValidationError(
                    "Segment sequence_number values must be strictly consecutive",
                    details={
                        "previous_sequence": prev_seq,
                        "sequence_number": segment.sequence_number,
                    },
                )
            if prev_start is not None and segment.start_seconds < prev_start:
                raise DomainValidationError(
                    "Segment start_seconds must be monotonically non-decreasing",
                    details={
                        "sequence_number": segment.sequence_number,
                        "previous_start": prev_start,
                        "start_seconds": segment.start_seconds,
                    },
                )
            if max_allowed_end is not None and segment.end_seconds > max_allowed_end:
                raise DomainValidationError(
                    "Segment end_seconds exceeds recording duration",
                    details={
                        "sequence_number": segment.sequence_number,
                        "end_seconds": segment.end_seconds,
                        "duration_seconds": self.metadata.duration_seconds,
                    },
                )
            prev_seq = segment.sequence_number
            prev_start = segment.start_seconds
