"""Sign-in gate for reads: every GET under /api/ and the /ws socket need a valid access token.

Enforced once, in front of routing, rather than per route: a new GET route is private by default
and has to be listed in PUBLIC_READS to be open. Writes are untouched -- they keep their own
`require_permission` checks (auth/dependencies.py).

Setting ALFR3D_OPEN_READS=true restores anonymous reads for a household that relies on them (for
example a wall display nobody signs in to). Never set it on a box reachable from outside the home.
"""

import os
import re

from fastapi.responses import JSONResponse

from auth import jwt_utils
from common import card_audience

# What has to work before anyone can sign in, or for a client that cannot send a token.
PUBLIC_READS = (
    # First-run onboarding and the public CA certificate the Deck pairs with.
    re.compile(r"^/api/auth/"),
    re.compile(r"^/api/tls/"),
    # Container healthcheck, and the daily quote shown behind the sign-in screen.
    re.compile(r"^/api/health$"),
    re.compile(r"^/api/kanji/today$"),
    # Spotify redirects the browser here with a one-time code.
    re.compile(r"^/api/music/spotify/callback$"),
    # <audio> elements and network speakers can't send a header. Names carry a random suffix and
    # are only announced over the gated event stream.
    re.compile(r"^/api/audio/[^/]+$"),
)

# Deck builds up to 1.2.6 probe the connection with a token-less GET /api/devices and report the
# whole backend as broken unless it answers 200. An empty list keeps them connected without
# revealing anything. A bad or expired token still gets 401, which is what triggers a refresh.
_LEGACY_PROBE_PATH = "/api/devices"

WS_BEARER_PROTOCOL = "alfr3d.bearer"

# "shared" on a screen people pass by, such as a kitchen tablet: it gets the house's cards only,
# and cannot answer them, whoever is signed in there.
SCREEN_HEADER = "X-Alfr3d-Screen"


def open_reads():
    return os.environ.get("ALFR3D_OPEN_READS", "").strip().lower() in ("1", "true", "yes")


def _bearer(headers):
    """The token from an Authorization header value list, or None when there is no header."""
    for name, value in headers:
        if name.lower() == b"authorization":
            scheme, _, token = value.decode("latin-1").partition(" ")
            return token.strip() if scheme.lower() == "bearer" else ""
    return None


def _is_public(path):
    return any(pattern.match(path) for pattern in PUBLIC_READS)


def shared_screen_header(value):
    """Whether a client asked to be treated as a shared screen (SCREEN_HEADER, or ?screen= on
    /ws, where a browser can't set headers)."""
    return (value or "").strip().lower() == "shared"


def websocket_auth(websocket):
    """(allowed, subprotocol, viewer) for an incoming /ws handshake; `viewer` is whose cards the
    socket gets (common/card_audience.py).

    A browser can't set headers on a WebSocket, so it offers the token as a second subprotocol:
    `new WebSocket(url, ["alfr3d.bearer", token])`. It isn't put in the URL because URLs end up in
    access logs. Only the marker is echoed back, never the token.
    """
    offered = websocket.scope.get("subprotocols") or []
    subprotocol = WS_BEARER_PROTOCOL if WS_BEARER_PROTOCOL in offered else None
    if subprotocol and len(offered) == 2:
        token = next(p for p in offered if p != WS_BEARER_PROTOCOL)
    else:
        token = _bearer(websocket.scope["headers"])
    payload = jwt_utils.decode_access_token(token) if token else None
    viewer = card_audience.SHARED_SCREEN
    if payload:
        shared = shared_screen_header(websocket.query_params.get("screen"))
        viewer = card_audience.viewer_for(int(payload["sub"]), payload["type"], shared)
    return bool(payload) or open_reads(), subprotocol, viewer


class ReadGateMiddleware:
    """Plain ASGI rather than BaseHTTPMiddleware, which would sit in the middle of the
    server-sent-events and camera segment responses."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("GET", "HEAD"):
            return await self.app(scope, receive, send)
        path = scope["path"]
        if not path.startswith("/api/") or _is_public(path) or open_reads():
            return await self.app(scope, receive, send)

        token = _bearer(scope["headers"])
        if token and jwt_utils.decode_access_token(token):
            return await self.app(scope, receive, send)

        if token is None and path == _LEGACY_PROBE_PATH:
            response = JSONResponse([])
        else:
            response = JSONResponse({"detail": "Authentication required"}, status_code=401)
        await response(scope, receive, send)
