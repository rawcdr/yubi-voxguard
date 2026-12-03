"""Service orchestrating audio validation, transcription, and turn persistence."""

import logging
import time
from datetime import timedelta
from uuid import UUID, uuid4

from fastapi import UploadFile

from voxguard.audio import (
    AudioProcessor,
    managed_temp_dir,
    save_upload_to_temp_file,
    validate_declared_extension,
)
from voxguard.core.config import Settings
from voxguard.core.exceptions import ConflictError, EntityNotFoundError
from voxguard.domain.models import AuditJob, Call, Conversation, ConversationTurn, utc_now
from voxguard.domain.transcription import TranscriptionResult
from voxguard.repositories.audit_job_repository import AuditJobRepository
from voxguard.repositories.call_repository import CallRepository
from voxguard.transcription import TranscriptionProvider

logger = logging.getLogger(__name__)


class AudioTranscriptionService:
    """Handles secure audio upload processing, STT transcription, and ConversationTurn mapping."""

    def __init__(
        self,
        *,
        settings: Settings,
        call_repository: CallRepository,
        audit_job_repository: AuditJobRepository,
        audio_processor: AudioProcessor,
        transcription_provider: TranscriptionProvider,
    ) -> None:
        self._settings = settings
        self._call_repo = call_repository
        self._audit_job_repo = audit_job_repository
        self._audio_processor = audio_processor
        self._transcription_provider = transcription_provider

    def process_call_audio(
        self,
        *,
        call_id: UUID,
        upload: UploadFile,
        language: str | None = None,
    ) -> tuple[Call, AuditJob | None, TranscriptionResult, list[ConversationTurn], bool]:
        """Validate, normalize, transcribe, and map audio segments into ConversationTurns."""
        started_at = time.perf_counter()
        call = self._call_repo.get_by_id(call_id)
        if call is None:
            raise EntityNotFoundError(
                f"Call {call_id} not found",
                details={"call_id": str(call_id)},
            )

        existing_transcription = self._call_repo.get_transcription_by_call_id(call_id)
        if call.turn_count > 0 and existing_transcription is None:
            raise ConflictError(
                "Call already has an existing text conversation; refusing to overwrite",
                details={"call_id": str(call_id)},
            )

        normalized_language = (
            language.strip() if isinstance(language, str) and language.strip() else None
        )
        audio_format = validate_declared_extension(upload.filename, upload.content_type)
        max_bytes = self._settings.audio_max_file_size_mb * 1024 * 1024

        with managed_temp_dir(self._settings.audio_temp_directory) as work_dir:
            source_path, _file_size, audio_sha256 = save_upload_to_temp_file(
                upload,
                max_bytes=max_bytes,
                temp_dir=work_dir,
                audio_format=audio_format,
            )

            prepared = self._audio_processor.inspect_and_prepare(
                source_path=source_path,
                declared_format=audio_format,
                max_duration_seconds=self._settings.audio_max_duration_seconds,
                max_bytes=max_bytes,
                work_dir=work_dir,
            )

            if existing_transcription is not None:
                return self._resolve_repeated_transcription(
                    call=call,
                    existing=existing_transcription,
                    audio_sha256=audio_sha256,
                    requested_language=normalized_language,
                )

            provider_start = time.perf_counter()
            transcription = self._transcription_provider.transcribe(
                prepared.upload_path,
                call_id=call_id,
                audio_sha256=audio_sha256,
                inspection=prepared.inspection,
                language=normalized_language,
            )
            provider_ms = round((time.perf_counter() - provider_start) * 1000.0, 2)

        conversation_id = uuid4()
        domain_turns = tuple(
            ConversationTurn(
                id=uuid4(),
                call_id=call_id,
                sequence_number=seg.sequence_number,
                speaker=seg.speaker,
                content=seg.text,
                timestamp=call.started_at + timedelta(seconds=seg.start_seconds),
                start_seconds=seg.start_seconds,
                end_seconds=seg.end_seconds,
                speaker_label=seg.speaker_label,
                confidence=seg.confidence,
            )
            for seg in transcription.segments
        )
        # Validate full conversation ordering and ownership invariants before persisting.
        Conversation(
            id=conversation_id,
            call_id=call_id,
            turns=domain_turns,
            created_at=utc_now(),
        )

        try:
            updated_call, persisted_transcription, persisted_turns = (
                self._call_repo.attach_transcription_bundle(
                    call_id=call_id,
                    conversation_id=conversation_id,
                    transcription=transcription,
                    turns=domain_turns,
                )
            )
        except ConflictError:
            winner = self._call_repo.get_transcription_by_call_id(call_id)
            if winner is not None:
                return self._resolve_repeated_transcription(
                    call=call,
                    existing=winner,
                    audio_sha256=audio_sha256,
                    requested_language=normalized_language,
                )
            raise

        audit_job = self._audit_job_repo.get_latest_by_call_id(call_id)
        total_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
        logger.info(
            "Call audio transcribed",
            extra={
                "event": "call.audio.transcribed",
                "call_id": str(call_id),
                "audio_sha256": audio_sha256,
                "source_format": prepared.inspection.format.value,
                "duration_seconds": prepared.inspection.duration_seconds,
                "normalized": prepared.normalized,
                "provider": persisted_transcription.metadata.provider,
                "model": persisted_transcription.metadata.model,
                "segment_count": len(persisted_turns),
                "provider_ms": provider_ms,
                "total_ms": total_ms,
            },
        )
        return updated_call, audit_job, persisted_transcription, persisted_turns, False

    def _resolve_repeated_transcription(
        self,
        *,
        call: Call,
        existing: tuple[TranscriptionResult, list[ConversationTurn]],
        audio_sha256: str,
        requested_language: str | None,
    ) -> tuple[Call, AuditJob | None, TranscriptionResult, list[ConversationTurn], bool]:
        existing_result, existing_turns = existing
        same_audio = existing_result.audio_sha256 == audio_sha256
        same_language = (
            requested_language is None or existing_result.metadata.language == requested_language
        )
        if not (same_audio and same_language):
            raise ConflictError(
                "Call already has a transcribed conversation; refusing to overwrite existing data",
                details={"call_id": str(call.id)},
            )

        audit_job = self._audit_job_repo.get_latest_by_call_id(call.id)
        logger.info(
            "Idempotent audio transcription replay",
            extra={
                "event": "call.audio.replayed",
                "call_id": str(call.id),
                "audio_sha256": audio_sha256,
                "segment_count": len(existing_turns),
            },
        )
        return call, audit_job, existing_result, existing_turns, True
