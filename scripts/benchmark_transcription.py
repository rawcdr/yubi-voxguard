"""Reproducible Phase 2 audio upload, processing, and transcription benchmark."""

import argparse
import io
import math
import os
import platform
import statistics
import struct
import sys
import tempfile
import time
import wave
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi.testclient import TestClient

from voxguard.api.dependencies import get_transcription_provider
from voxguard.core.config import Settings, get_settings
from voxguard.db import Base, create_db_engine
from voxguard.domain.enums import SpeakerRole
from voxguard.domain.transcription import (
    AudioInspection,
    TranscriptionMetadata,
    TranscriptionResult,
    TranscriptSegment,
)
from voxguard.main import create_app
from voxguard.transcription import GroqTranscriptionProvider


def _generate_synthetic_wav(*, duration_seconds: float, sample_rate: int = 16000) -> bytes:
    """Generate a deterministic synthetic PCM WAV recording (440 Hz tone)."""
    buf = io.BytesIO()
    total_frames = int(duration_seconds * sample_rate)
    amplitude = 8000
    freq_hz = 440.0
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        frames = bytearray()
        for idx in range(total_frames):
            sample = int(amplitude * math.sin(2.0 * math.pi * freq_hz * idx / sample_rate))
            frames.extend(struct.pack("<h", sample))
        wav.writeframes(bytes(frames))
    return buf.getvalue()


class _TimedMockProvider:
    """Mock provider that records pure provider call overhead separately."""

    def __init__(self) -> None:
        self.provider_latencies_ms: list[float] = []

    def transcribe(
        self,
        _audio_path: Path,
        *,
        call_id: UUID,
        audio_sha256: str,
        inspection: AudioInspection,
        language: str | None = None,
    ) -> TranscriptionResult:
        t0 = time.perf_counter()
        result = TranscriptionResult(
            call_id=call_id,
            text="Synthetic benchmark greeting. Checking policy compliance.",
            segments=(
                TranscriptSegment(
                    sequence_number=1,
                    start_seconds=0.0,
                    end_seconds=round(inspection.duration_seconds / 2.0, 3),
                    text="Synthetic benchmark greeting.",
                    speaker=SpeakerRole.UNKNOWN,
                ),
                TranscriptSegment(
                    sequence_number=2,
                    start_seconds=round(inspection.duration_seconds / 2.0, 3),
                    end_seconds=inspection.duration_seconds,
                    text="Checking policy compliance.",
                    speaker=SpeakerRole.UNKNOWN,
                ),
            ),
            metadata=TranscriptionMetadata(
                provider="mock-groq",
                model="whisper-large-v3-turbo",
                language=language or "en",
                duration_seconds=inspection.duration_seconds,
                source_format=inspection.format.value,
                sample_rate_hz=inspection.sample_rate_hz,
                channels=inspection.channels,
                diarized=False,
                segment_count=2,
            ),
            audio_sha256=audio_sha256,
        )
        self.provider_latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        return result


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    rank = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(rank)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (rank - lo)


def run_benchmark(
    *, num_calls: int = 50, duration_seconds: float = 3.0, live: bool = False
) -> None:
    """Measure audio upload/local processing latency separately from STT provider latency."""
    wav_payload = _generate_synthetic_wav(duration_seconds=duration_seconds)
    total_audio_seconds = num_calls * duration_seconds

    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = Path(tmp_dir) / "bench_audio.db"
        temp_audio_dir = Path(tmp_dir) / "audio_tmp"
        engine = create_db_engine(f"sqlite:///{db_path}")
        Base.metadata.create_all(engine)

        bench_settings = Settings(
            app_env="test",
            log_level="WARNING",
            audio_temp_directory=str(temp_audio_dir),
        )
        app = create_app(settings=bench_settings, engine=engine)
        mock_provider = _TimedMockProvider()
        app.dependency_overrides[get_settings] = lambda: bench_settings
        app.dependency_overrides[get_transcription_provider] = lambda: mock_provider

        total_latencies_ms: list[float] = []
        failures = 0

        with TestClient(app) as client:
            call_ids: list[str] = []
            for idx in range(num_calls):
                resp = client.post(
                    "/api/v1/calls",
                    json={
                        "external_call_id": f"audio-bench-{idx:04d}",
                        "started_at": datetime(2026, 12, 3, 10, 0, 0, tzinfo=UTC).isoformat(),
                        "source": "audio",
                    },
                )
                call_ids.append(str(resp.json()["call"]["id"]))

            wall_start = time.perf_counter()
            for call_id in call_ids:
                t0 = time.perf_counter()
                upload_resp = client.post(
                    f"/api/v1/calls/{call_id}/audio",
                    files={"file": ("synthetic.wav", wav_payload, "audio/wav")},
                    data={"language": "en"},
                )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                total_latencies_ms.append(elapsed_ms)
                if upload_resp.status_code != 201:
                    failures += 1
            wall_seconds = time.perf_counter() - wall_start

        engine.dispose()

    local_only_ms = [
        max(0.0, total - prov)
        for total, prov in zip(total_latencies_ms, mock_provider.provider_latencies_ms, strict=True)
    ]
    sorted_total = sorted(total_latencies_ms)
    sorted_local = sorted(local_only_ms)
    sorted_provider = sorted(mock_provider.provider_latencies_ms)

    print("=== VoxGuard Phase 2 Audio Ingestion Benchmark (Local + Mock STT) ===")
    print(
        f"Environment: {platform.platform()} | "
        f"Python {sys.version.split()[0]} | CPUs={os.cpu_count()}"
    )
    print(
        f"Dataset: {num_calls} synthetic 16kHz PCM WAV calls x {duration_seconds:.1f}s "
        f"({len(wav_payload)} bytes/call, {total_audio_seconds:.1f}s total audio)"
    )
    fail_pct = failures / num_calls
    print(f"Wall Time: {wall_seconds:.3f}s | Failures: {failures}/{num_calls} ({fail_pct:.1%})")
    print(
        f"Throughput: {num_calls / wall_seconds:.1f} calls/sec | "
        f"{total_audio_seconds / wall_seconds:.1f} audio-sec/sec"
    )
    print(
        f"Local Upload+Validation+DB ms: mean={statistics.mean(sorted_local):.2f} "
        f"p50={_percentile(sorted_local, 50):.2f} p95={_percentile(sorted_local, 95):.2f}"
    )
    print(
        f"Mock Provider ms:              mean={statistics.mean(sorted_provider):.3f} "
        f"p95={_percentile(sorted_provider, 95):.3f}"
    )
    print(
        f"Total Request ms:              mean={statistics.mean(sorted_total):.2f} "
        f"p50={_percentile(sorted_total, 50):.2f} p95={_percentile(sorted_total, 95):.2f}"
    )

    if live:
        _run_live_groq_stt_probe(wav_payload, duration_seconds)


def _run_live_groq_stt_probe(wav_payload: bytes, duration_seconds: float) -> None:
    """Measure one real Groq Whisper STT call separately when --live and GROQ_API_KEY are set."""
    settings = get_settings()
    if not settings.has_groq_api_key or settings.groq_api_key is None:
        print("\n[Live Groq STT Probe] Skipped: GROQ_API_KEY not configured.")
        return

    with tempfile.TemporaryDirectory() as tmp_dir:
        wav_path = Path(tmp_dir) / "probe.wav"
        wav_path.write_bytes(wav_payload)
        provider = GroqTranscriptionProvider(
            api_key=settings.groq_api_key.get_secret_value(),
            model=settings.groq_stt_model,
            timeout_seconds=settings.transcription_timeout_seconds,
            max_retries=settings.transcription_max_retries,
        )
        inspection = AudioInspection(
            format="wav",  # type: ignore[arg-type]
            sample_rate_hz=16000,
            channels=1,
            duration_seconds=duration_seconds,
            file_size_bytes=len(wav_payload),
        )
        t0 = time.perf_counter()
        try:
            result = provider.transcribe(
                wav_path,
                call_id=UUID("00000000-0000-0000-0000-000000000001"),
                audio_sha256="live-probe",
                inspection=inspection,
                language="en",
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            print(
                f"\n[Live Groq STT Probe] model={result.metadata.model} "
                f"provider_latency_ms={elapsed_ms:.2f} segments={len(result.segments)}"
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            print(
                f"\n[Live Groq STT Probe] Completed with {type(exc).__name__} "
                f"in {elapsed_ms:.2f} ms: {exc}"
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="VoxGuard Phase 2 Audio Ingestion Benchmark")
    parser.add_argument("--calls", type=int, default=50)
    parser.add_argument("--duration", type=float, default=3.0)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    run_benchmark(num_calls=args.calls, duration_seconds=args.duration, live=args.live)
