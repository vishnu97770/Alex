import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth_deps import get_user_for_uid
from app.api.v1.auth import user_out
from app.core.config import Settings, get_settings
from app.core.errors import AppError, NotFound
from app.db.models import User, UserAvatar
from app.db.session import get_session
from app.schemas.account import UserOut

router = APIRouter(prefix="/users/{uid}", tags=["users"])

# magic bytes -> (extension, media type); the client-declared content type is never trusted
_SNIFF = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"GIF87a", "gif", "image/gif"),
    (b"GIF89a", "gif", "image/gif"),
)
_MEDIA = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp"}
_HEADERS = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}


class BadImage(AppError):
    status_code, code = 422, "bad_image"


def _legacy_file(settings: Settings, name: str) -> Path:
    """Where pictures uploaded before they moved into the database were saved (UPLOAD_DIR/avatars)."""
    return Path(settings.upload_dir) / "avatars" / os.path.basename(name)


def _sniff(data: bytes) -> str | None:
    for magic, ext, _ in _SNIFF:
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


@router.get("", response_model=UserOut)
async def get_user(user: User = Depends(get_user_for_uid), session: AsyncSession = Depends(get_session)) -> UserOut:
    return await user_out(session, user)


@router.put("/avatar", response_model=UserOut)
async def upload_avatar(
    request: Request,
    user: User = Depends(get_user_for_uid),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> UserOut:
    """Raw image bytes in the body (png, jpeg, gif or webp, up to AVATAR_MAX_BYTES). Stored in the database, so it
    works where servers have no disk of their own (Vercel)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > settings.avatar_max_bytes:
        raise BadImage("Image is too large")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > settings.avatar_max_bytes:
            raise BadImage("Image is too large")
    ext = _sniff(bytes(data))
    if ext is None:
        raise BadImage("Only PNG, JPEG, GIF or WebP images are allowed")
    picture = await session.get(UserAvatar, user.uid)
    if picture is None:
        picture = UserAvatar(uid=user.uid)
        session.add(picture)
    picture.media_type, picture.data, picture.updated_at = _MEDIA[ext], bytes(data), datetime.now(UTC)
    old = user.avatar_path
    # a fresh non-guessable name each time, never derived from user input; it changes the picture's URL (cache busting)
    user.avatar_path, user.avatar_updated_at = f"{uuid.uuid4().hex}.{ext}", datetime.now(UTC)
    await session.commit()
    if old:  # a picture from before they were kept in the database
        try:
            _legacy_file(settings, old).unlink(missing_ok=True)
        except OSError:  # read-only or missing upload directory: nothing to clean up
            pass
    return await user_out(session, user)


@router.get("/avatar", response_model=None)
async def get_avatar(
    user: User = Depends(get_user_for_uid),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
) -> Response:
    if not user.avatar_path:
        raise NotFound("No avatar")
    picture = await session.get(UserAvatar, user.uid)
    if picture is not None:
        return Response(picture.data, media_type=picture.media_type, headers=_HEADERS)
    path = _legacy_file(settings, user.avatar_path)
    if not path.is_file():
        raise NotFound("No avatar")
    return FileResponse(
        path, media_type=_MEDIA.get(path.suffix.lstrip("."), "application/octet-stream"), headers=_HEADERS
    )
