"""Redis connectivity checks and bounded worker heartbeat helpers."""

import json
import os
from datetime import UTC, datetime
from typing import Any

from redis import Redis
from redis.exceptions import RedisError

from voxguard.core.config import Settings

_HEARTBEAT_PREFIX = "voxguard:worker:heartbeat:"


def create_redis_client(settings: Settings) -> Redis:
    """Build a timeout-bounded Redis client from application settings."""
    return Redis.from_url(
        settings.redis_url,
        socket_timeout=settings.redis_socket_timeout_seconds,
        socket_connect_timeout=settings.redis_connect_timeout_seconds,
        decode_responses=True,
    )


def check_redis_health(client: Redis) -> tuple[bool, str | None]:
    """Check Redis responsiveness safely without exposing credentials."""
    try:
        pong = bool(client.ping())
        return (True, None) if pong else (False, "redis_ping_false")
    except RedisError as exc:
        return False, type(exc).__name__
    except Exception as exc:
        return False, type(exc).__name__


def record_worker_heartbeat(
    client: Redis,
    *,
    worker_id: str,
    ttl_seconds: int,
    queue_name: str,
    concurrency: int,
) -> bool:
    """Publish a bounded-TTL worker heartbeat into Redis for readiness/ops visibility."""
    payload = {
        "worker_id": worker_id,
        "pid": os.getpid(),
        "queue": queue_name,
        "concurrency": concurrency,
        "updated_at": datetime.now(UTC).isoformat(),
    }
    try:
        client.setex(f"{_HEARTBEAT_PREFIX}{worker_id}", ttl_seconds, json.dumps(payload))
        return True
    except RedisError:
        return False


def list_active_workers(client: Redis) -> tuple[bool, list[dict[str, Any]]]:
    """List active worker heartbeats from Redis; returns (redis_ok, worker_list)."""
    workers: list[dict[str, Any]] = []
    try:
        if not bool(client.ping()):
            return False, []
        for key in client.scan_iter(match=f"{_HEARTBEAT_PREFIX}*", count=100):
            raw = client.get(key)
            if isinstance(raw, str):
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        workers.append(parsed)
                except json.JSONDecodeError:
                    continue
        return True, workers
    except RedisError:
        return False, []
    except Exception:
        return False, []
