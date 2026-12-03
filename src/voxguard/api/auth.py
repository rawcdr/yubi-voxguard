"""HMAC-signed HttpOnly session cookie authentication for VoxGuard dashboard APIs.

Limitation notice: This lightweight operator session mechanism is intended for
demonstration and single-team deployment. Production enterprise environments
should front VoxGuard with OIDC/SSO and TLS termination (with DASHBOARD_COOKIE_SECURE=true).
"""

import base64
import hashlib
import hmac
import json
import time
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from voxguard.core.config import Settings, get_settings

DASHBOARD_SESSION_COOKIE = "voxguard_session"


def _effective_signing_key(settings: Settings) -> bytes:
    """Derive signing key from DASHBOARD_SESSION_SECRET (never a static hardcoded key)."""
    if settings.dashboard_session_secret is not None:
        raw = settings.dashboard_session_secret.get_secret_value().strip()
        if raw:
            return hashlib.sha256(raw.encode("utf-8")).digest()
    if settings.dashboard_admin_password is not None:
        pw = settings.dashboard_admin_password.get_secret_value().strip()
        if pw:
            return hashlib.sha256(f"voxguard-session:{pw}".encode()).digest()
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Dashboard authentication is enabled without configured credentials",
    )


def create_session_token(*, username: str, settings: Settings) -> str:
    """Create a short-lived HMAC-SHA256 signed session token."""
    exp = int(time.time()) + settings.dashboard_session_ttl_seconds
    payload = json.dumps(
        {"sub": username, "role": "operator", "exp": exp},
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    sig = hmac.new(
        _effective_signing_key(settings),
        payload_b64.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_session_token(token: str, *, settings: Settings) -> dict[str, str] | None:
    """Verify HMAC signature and expiry on a session token without leaking internals."""
    if "." not in token:
        return None
    payload_b64, sig = token.split(".", 1)
    try:
        expected_sig = hmac.new(
            _effective_signing_key(settings),
            payload_b64.encode("ascii"),
            hashlib.sha256,
        ).hexdigest()
    except HTTPException:
        return None

    if not hmac.compare_digest(sig, expected_sig):
        return None

    padding = "=" * (-len(payload_b64) % 4)
    try:
        decoded = base64.urlsafe_b64decode(payload_b64 + padding)
        data = json.loads(decoded.decode("utf-8"))
    except Exception:
        return None

    exp = data.get("exp")
    sub = data.get("sub")
    if not isinstance(exp, int) or exp < int(time.time()) or not isinstance(sub, str):
        return None
    return {"username": sub, "role": str(data.get("role", "operator"))}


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
    """Resolve authenticated operator info if a valid cookie is present."""
    cookie_val = request.cookies.get(DASHBOARD_SESSION_COOKIE)
    if not cookie_val:
        return None
    return verify_session_token(cookie_val, settings=settings)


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
