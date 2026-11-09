"""CSRF protection (ADR-0004, "CSRF"): Fetch Metadata plus a session-bound HMAC token.

1. `FetchMetadataMiddleware` rejects every state-changing request that a browser did
   not mark as same-origin. It also covers login, which has no session yet.
2. `issue_token` / `verify_token` implement OWASP's "HMAC CSRF Tokens": nothing is
   stored, the token is bound to the internal session id, which never leaves the server
   and does not appear in the token.
"""

import base64
import binascii
import hashlib
import hmac
import secrets
import uuid
from collections.abc import Sequence

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

_RANDOM_BYTES = 16
_MAC_BYTES = hashlib.sha256().digest_size


class FetchMetadataMiddleware:
    """Allow unsafe methods only for same-origin requests.

    `Sec-Fetch-Site` must be `same-origin`. Without it (older or non-browser clients)
    `Origin` must equal the allowed origin. Neither header, or `Origin: null`, is rejected.
    """

    def __init__(self, app: ASGIApp, allowed_origin: str) -> None:
        self.app = app
        self.allowed_origin = allowed_origin

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["method"] not in SAFE_METHODS:
            headers = Headers(scope=scope)
            if not self._is_same_origin(headers):
                response = JSONResponse(
                    status_code=403, content={"error": {"code": "cross_site_request"}}
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)

    def _is_same_origin(self, headers: Headers) -> bool:
        site = headers.get("sec-fetch-site")
        if site is not None:
            return site == "same-origin"
        origin = headers.get("origin")
        return origin is not None and origin != "null" and origin == self.allowed_origin


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _mac(secret: bytes, session_id: uuid.UUID, random: bytes) -> bytes:
    sid = session_id.bytes
    # Length-prefixed fields, so different (sid, random) pairs never give the same input.
    message = len(sid).to_bytes(4, "big") + sid + len(random).to_bytes(4, "big") + random
    return hmac.new(secret, message, hashlib.sha256).digest()


def issue_token(secret: bytes, session_id: uuid.UUID) -> str:
    random = secrets.token_bytes(_RANDOM_BYTES)
    return f"{_b64encode(random)}.{_b64encode(_mac(secret, session_id, random))}"


def verify_token(token: str, session_id: uuid.UUID, accepted_secrets: Sequence[bytes]) -> bool:
    """True if any accepted secret (current, then previous) produced this token for the session."""
    random_part, sep, mac_part = token.partition(".")
    if not sep:
        return False
    try:
        random, mac = _b64decode(random_part), _b64decode(mac_part)
    except (binascii.Error, ValueError):
        return False
    if len(random) != _RANDOM_BYTES or len(mac) != _MAC_BYTES:
        return False
    return any(
        hmac.compare_digest(mac, _mac(secret, session_id, random)) for secret in accepted_secrets
    )
