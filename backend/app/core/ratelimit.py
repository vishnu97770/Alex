from slowapi import Limiter
from slowapi.util import get_remote_address
from starlette.requests import Request

from app.core.config import get_settings


def client_ip(request: Request) -> str:
    """The caller's address. Behind Vercel the connection comes from Vercel's network; Vercel puts the caller's
    address in X-Forwarded-For and overwrites any value the caller sent, so it can't be spoofed there."""
    if get_settings().trust_forwarded_for:
        first = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if first:
            return first
    return get_remote_address(request)


limiter = Limiter(key_func=client_ip)
