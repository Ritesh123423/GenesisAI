"""Signing in the way a browser does: the session is a cookie the answer sets, and no answer has the token in it."""

from audit_agent.web.platform_api import SESSION_COOKIE


def from_answer(response) -> str:
    """The cookie an answer of the server sets, as the browser sends it back."""
    return next(value.split(";")[0] for name, value in response.getheaders() if name == "Set-Cookie")


def cookie(token: str, port: int | None = None) -> str:
    """The cookie for a session made without the server, or for a request that is handed to the platform itself."""
    return f"{SESSION_COOKIE}_{port}={token}" if port else f"{SESSION_COOKIE}={token}"
