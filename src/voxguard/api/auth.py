"""HMAC-signed HttpOnly session cookie auth, lockout rate limiting, revocation, and CSRF checks.

Limitation notice: This single-operator session mechanism is intended for
demonstration and single-team deployment. Production enterprise environments
should front VoxGuard with OIDC/SSO and TLS termination (with DASHBOARD_COOKIE_SECURE=true).
"""

import base64
import hashlib
import hmac
import json
import logging
import secrets
import threading
import time
from collections import defaultdict
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import Depends, HTTPException, Request, status

from voxguard.core.config import Settings, get_settings

logger = logging.getLogger(__name__)

DASHBOARD_SESSION_COOKIE = "voxguard_session"
DASHBOARD_CSRF_COOKIE = "voxguard_csrf"
CSRF_HEADER_NAME = "X-CSRF-Token"

_MEM_LOCK = threading.Lock()
# Maps token jti -> expiry epoch seconds
_REVOKED_TOKENS: dict[str, int] = {}
# Maps bucket key -> (failure timestamps list, lockout_until epoch)
_LOGIN_ATTEMPTS: dict[str, tuple[list[float], float]] = defaultdict(lambda: ([], 0.0))


def clear_in_memory_auth_state() -> None:
    """Clear in-memory revocation and rate-limit state (used for isolated tests)."""
    with _MEM_LOCK:
        _REVOKED_TOKENS.clear()
        _LOGIN_ATTEMPTS.clear()


def _prune_revoked_locked(now: int) -> None:
    expired = [jti for jti, exp in _REVOKED_TOKENS.items() if exp < now]
    for jti in expired:
        _REVOKED_TOKENS.pop(jti, None)


def _derive_hmac_key(secret: str) -> bytes:
    return hashlib.sha256(f"voxguard-session-v2:{secret}".encode()).digest()


def _primary_signing_key(settings: Settings) -> bytes:
    """Return primary signing key strictly from DASHBOARD_SESSION_SECRET."""
    if settings.dashboard_session_secret is not None:
        raw = settings.dashboard_session_secret.get_secret_value().strip()
        if raw:
            return _derive_hmac_key(raw)
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Dashboard session secret is not configured",
    )


def _verification_keys(settings: Settings) -> list[bytes]:
    """Return primary signing key followed by rotated previous verification keys."""
    keys = [_primary_signing_key(settings)]
    for prev in settings.previous_session_secrets:
        keys.append(_derive_hmac_key(prev))
    return keys


def _get_redis_from_request(request: Request) -> Any | None:
    return getattr(request.app.state, "redis_client", None)


def _client_identifier(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        first_hop = forwarded.split(",", 1)[0].strip()
        if first_hop:
            return first_hop
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _rate_limit_bucket(request: Request, username: str) -> str:
    raw_key = f"{_client_identifier(request)}:{username.strip().lower()}"
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()[:32]


def enforce_login_rate_limit(
    request: Request,
    *,
    username: str,
    settings: Settings,
) -> None:
    """Reject login attempts with 429 when temporary lockout is active."""
    bucket = _rate_limit_bucket(request, username)
    now = time.time()
    redis_client = _get_redis_from_request(request)

    if redis_client is not None:
        lock_key = f"voxguard:auth:lock:{bucket}"
        try:
            ttl = redis_client.ttl(lock_key)
            if isinstance(ttl, int) and ttl > 0:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Too many failed login attempts. Retry in {ttl}s.",
                    headers={"Retry-After": str(ttl)},
                )
        except HTTPException:
            raise
        except Exception as exc:
            logger.debug("Redis login rate-limit check fell back to memory: %s", type(exc).__name__)

    with _MEM_LOCK:
        attempts, lock_until = _LOGIN_ATTEMPTS[bucket]
        cutoff = now - settings.dashboard_login_window_seconds
        attempts = [ts for ts in attempts if ts >= cutoff]
        if lock_until > now:
            retry_after = max(1, int(lock_until - now))
            _LOGIN_ATTEMPTS[bucket] = (attempts, lock_until)
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Too many failed login attempts. Retry in {retry_after}s.",
                headers={"Retry-After": str(retry_after)},
            )
        if lock_until and lock_until <= now:
            attempts = []
            lock_until = 0.0
        _LOGIN_ATTEMPTS[bucket] = (attempts, lock_until)


def record_login_failure(
    request: Request,
    *,
    username: str,
    settings: Settings,
) -> None:
    """Record a failed login attempt and activate lockout once threshold is reached."""
    bucket = _rate_limit_bucket(request, username)
    now = time.time()
    max_attempts = settings.dashboard_login_max_attempts
    window = settings.dashboard_login_window_seconds
    lockout_s = settings.dashboard_login_lockout_seconds

    redis_client = _get_redis_from_request(request)
    if redis_client is not None:
        fail_key = f"voxguard:auth:fail:{bucket}"
        lock_key = f"voxguard:auth:lock:{bucket}"
        try:
            count = int(redis_client.incr(fail_key))
            if count == 1:
                redis_client.expire(fail_key, window)
            if count >= max_attempts:
                redis_client.set(lock_key, "1", ex=lockout_s)
        except Exception as exc:
            logger.debug("Redis login failure record fell back to memory: %s", type(exc).__name__)

    with _MEM_LOCK:
        attempts, lock_until = _LOGIN_ATTEMPTS[bucket]
        cutoff = now - window
        attempts = [ts for ts in attempts if ts >= cutoff]
        attempts.append(now)
        if len(attempts) >= max_attempts:
            lock_until = now + lockout_s
        _LOGIN_ATTEMPTS[bucket] = (attempts, lock_until)


def clear_login_failures(request: Request, *, username: str) -> None:
    """Clear login failure counters after successful operator authentication."""
    bucket = _rate_limit_bucket(request, username)
    redis_client = _get_redis_from_request(request)
    if redis_client is not None:
        try:
            redis_client.delete(f"voxguard:auth:fail:{bucket}", f"voxguard:auth:lock:{bucket}")
        except Exception as exc:
            logger.debug("Redis login clear fell back to memory: %s", type(exc).__name__)
    with _MEM_LOCK:
        _LOGIN_ATTEMPTS.pop(bucket, None)


def create_session_token(*, username: str, settings: Settings) -> str:
    """Create a short-lived HMAC-SHA256 signed session token with jti."""
    now = int(time.time())
    exp = now + settings.dashboard_session_ttl_seconds
    payload = json.dumps(
        {
            "sub": username,
            "role": "operator",
            "jti": uuid4().hex,
            "iat": now,
            "exp": exp,
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(
        _primary_signing_key(settings),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig}"


def generate_csrf_token() -> str:
    """Generate a high-entropy URL-safe double-submit CSRF token."""
    return secrets.token_urlsafe(24)


def _decode_and_verify_payload(
    token: str,
    *,
    settings: Settings,
) -> dict[str, object] | None:
    if "." not in token:
        return None
    payload_b64, sig = token.split(".", 1)
    if not payload_b64 or not sig:
        return None
    try:
        keys = _verification_keys(settings)
    except HTTPException:
        return None

    sig_valid = False
    for key in keys:
        expected_sig = hmac.new(
            key,
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(sig, expected_sig):
            sig_valid = True
            break
    if not sig_valid:
        return None

    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(decoded.decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None

    now = int(time.time())
    exp = data.get("exp")
    sub = data.get("sub")
    jti = data.get("jti")
    if not isinstance(exp, int) or exp < now or not isinstance(sub, str) or not sub:
        return None
    if jti is not None and not isinstance(jti, str):
        return None
    return data


def is_token_revoked(
    jti: str | None,
    *,
    redis_client: Any | None = None,
) -> bool:
    """Return True if a session token identifier has been explicitly invalidated."""
    if not jti:
        return False
    now = int(time.time())
    with _MEM_LOCK:
        _prune_revoked_locked(now)
        exp = _REVOKED_TOKENS.get(jti)
        if exp is not None and exp >= now:
            return True
    if redis_client is not None:
        try:
            if redis_client.exists(f"voxguard:auth:revoked:{jti}"):
                return True
        except Exception as exc:
            logger.debug("Redis token revocation lookup failed: %s", type(exc).__name__)
    return False


def revoke_session_token(
    token: str | None,
    *,
    settings: Settings,
    redis_client: Any | None = None,
) -> None:
    """Invalidate a signed session token server-side until its natural expiration."""
    if not token:
        return
    data = _decode_and_verify_payload(token, settings=settings)
    if data is None:
        return
    jti = data.get("jti")
    exp = data.get("exp")
    if not isinstance(jti, str) or not isinstance(exp, int):
        return
    now = int(time.time())
    ttl = max(1, exp - now)
    with _MEM_LOCK:
        _prune_revoked_locked(now)
        _REVOKED_TOKENS[jti] = exp
    if redis_client is not None:
        try:
            redis_client.set(f"voxguard:auth:revoked:{jti}", "1", ex=ttl)
        except Exception as exc:
            logger.debug("Redis token revocation store fell back to memory: %s", type(exc).__name__)


def verify_session_token(
    token: str,
    *,
    settings: Settings,
    redis_client: Any | None = None,
) -> dict[str, str] | None:
    """Verify HMAC signature (supporting rotated secrets), expiry, and logout revocation."""
    data = _decode_and_verify_payload(token, settings=settings)
    if data is None:
        return None
    jti_raw = data.get("jti")
    jti = jti_raw if isinstance(jti_raw, str) else None
    if is_token_revoked(jti, redis_client=redis_client):
        return None
    return {"username": str(data["sub"]), "role": str(data.get("role", "operator"))}


def verify_operator_credentials(*, username: str, password: str, settings: Settings) -> bool:
    """Constant-time credential check against environment-configured admin credentials."""
    if settings.dashboard_admin_password is None:
        return False
    expected_user = settings.dashboard_admin_username
    expected_pass = settings.dashboard_admin_password.get_secret_value()
    user_ok = hmac.compare_digest(username.strip(), expected_user)
    pass_ok = hmac.compare_digest(password, expected_pass)
    return user_ok and pass_ok


def resolve_optional_session(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str] | None:
    """Resolve authenticated operator info if a valid non-revoked cookie is present."""
    cookie_val = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    if not cookie_val:
        return None
    return verify_session_token(
        cookie_val,
        settings=settings,
        redis_client=_get_redis_from_request(request),
    )


def require_dashboard_operator(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, str]:
    """Enforce operator authentication on protected endpoints when configured."""
    if not settings.is_dashboard_auth_enforced:
        return {"username": "local-demo", "role": "operator"}

    session_info = resolve_optional_session(request, settings)
    if session_info is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Operator authentication required",
        )
    return session_info


def _trusted_origins(request: Request, settings: Settings) -> set[str]:
    origins = {origin.rstrip("/") for origin in settings.cors_allowed_origins if origin.strip()}
    host = request.headers.get("host")
    if host:
        origins.add(f"{request.url.scheme}://{host}".rstrip("/"))
    base_origin = f"{request.url.scheme}://{request.url.netloc}".rstrip("/")
    if base_origin:
        origins.add(base_origin)
    return origins


def require_trusted_origin(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    """Validate Origin/Referer/Sec-Fetch-Site and CSRF double-submit token on unsafe requests."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return

    sec_fetch_site = request.headers.get("sec-fetch-site", "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-site state-changing request rejected",
        )

    allowed = _trusted_origins(request, settings)
    origin = request.headers.get("origin")
    if origin is not None:
        normalized_origin = origin.strip().rstrip("/")
        if not normalized_origin or normalized_origin == "null" or normalized_origin not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Untrusted request Origin",
            )
    else:
        referer = request.headers.get("referer")
        if referer is not None:
            parsed = urlparse(referer.strip())
            ref_origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
            if not parsed.scheme or not parsed.netloc or ref_origin not in allowed:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Untrusted request Referer",
                )

    csrf_cookie = request.cookies.get(DASHBOARD_CSRF_COOKIE)
    csrf_header = request.headers.get(CSRF_HEADER_NAME)
    if (
        settings.is_dashboard_auth_enforced
        and csrf_cookie is not None
        and origin is not None
        and (not csrf_header or not hmac.compare_digest(csrf_header, csrf_cookie))
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing or invalid CSRF token",
        )
