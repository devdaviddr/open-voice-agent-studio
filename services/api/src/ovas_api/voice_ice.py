"""ICE servers for a browser voice call (voice/1.2.0 FR-11, DD-5).

Containers behind a TCP-only port forwarder (macOS with Colima) cannot receive the call's UDP media
directly, so the stack runs a TURN relay the browser reaches over TCP. It uses TURN REST
credentials (the coturn ``use-auth-secret`` scheme): the username is ``<expiry>:<session id>`` and
the password is the base64 HMAC-SHA1 of it under the shared secret. They are valid for one hour and
for nothing but the relay.
"""

import base64
import hashlib
import hmac
import time


def turn_credentials(secret: str, session_id: str, ttl_seconds: int, now: float | None = None):
    username = f"{int((time.time() if now is None else now) + ttl_seconds)}:{session_id}"
    digest = hmac.new(secret.encode(), username.encode(), hashlib.sha1).digest()
    return username, base64.b64encode(digest).decode()


def ice_servers(
    *,
    secret: str | None,
    host: str,
    port: int,
    session_id: str,
    ttl_seconds: int,
    now: float | None = None,
) -> list[dict]:
    """The browser's ``iceServers``: one TCP TURN entry, or none when no secret is configured."""
    if not secret:
        return []
    username, credential = turn_credentials(secret, session_id, ttl_seconds, now)
    shown = f"[{host}]" if ":" in host else host  # an IPv6 literal needs brackets in a URL
    return [
        {
            "urls": [f"turn:{shown}:{port}?transport=tcp"],
            "username": username,
            "credential": credential,
        }
    ]
