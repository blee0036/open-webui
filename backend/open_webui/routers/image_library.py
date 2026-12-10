"""The Images page: the pictures a user has made, newest first."""

from __future__ import annotations

import asyncio
import io

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse, Response
from open_webui.constants import ERROR_MESSAGES
from open_webui.internal.db import get_async_session
from open_webui.models.chats import Chat
from open_webui.models.files import File
from open_webui.routers.files import get_file_content_by_id
from open_webui.utils.auth import get_verified_user
from PIL import Image, ImageOps
from pydantic import BaseModel
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter()

THUMBNAIL_SIZE = (640, 640)
# Decoding is CPU work and a page asks for a screenful at once.
_thumbnails = asyncio.Semaphore(4)


class LibraryImage(BaseModel):
    id: str
    url: str
    name: str
    content_type: str | None = None
    prompt: str = ''
    model: str = ''
    chat_id: str | None = None
    created_at: int


class LibraryPage(BaseModel):
    items: list[LibraryImage]
    next: str | None = None


@router.get('/library', response_model=LibraryPage)
async def get_library(
    before: str | None = None,
    q: str = '',
    limit: int = Query(30, ge=1, le=100),
    user=Depends(get_verified_user),
    db: AsyncSession = Depends(get_async_session),
):
    """The user's own images. `before` is the `next` of the previous page."""
    made = File.meta['data']
    query = select(File).where(
        File.user_id == user.id,
        # Images made before they were labelled are known by their name.
        or_(made['kind'].as_string() == 'generated_image', File.filename.startswith('generated-image')),
        made['temporary'].as_string().is_(None),
    )
    if q.strip():
        query = query.where(made['prompt'].as_string().icontains(q.strip(), autoescape=True))
    if before:
        created_at, _, id = before.partition('_')
        if not created_at.isdigit():
            raise HTTPException(status.HTTP_400_BAD_REQUEST, detail=ERROR_MESSAGES.DEFAULT('Invalid page'))
        query = query.where(
            or_(File.created_at < int(created_at), and_(File.created_at == int(created_at), File.id < id))
        )
    rows = (await db.execute(query.order_by(File.created_at.desc(), File.id.desc()).limit(limit + 1))).scalars().all()
    files, more = rows[:limit], len(rows) > limit

    details = {file.id: ((file.meta or {}).get('data') or {}) for file in files}
    chat_ids = {data['chat_id'] for data in details.values() if data.get('chat_id')}
    chat_ids = set((await db.execute(select(Chat.id).where(Chat.id.in_(chat_ids)))).scalars()) if chat_ids else set()

    return LibraryPage(
        items=[
            LibraryImage(
                id=file.id,
                url=f'/api/v1/files/{file.id}/content',
                name=(file.meta or {}).get('name') or file.filename,
                content_type=(file.meta or {}).get('content_type'),
                prompt=str(details[file.id].get('prompt') or ''),
                model=str(details[file.id].get('model') or ''),
                chat_id=details[file.id].get('chat_id') if details[file.id].get('chat_id') in chat_ids else None,
                created_at=file.created_at,
            )
            for file in files
        ],
        next=f'{files[-1].created_at}_{files[-1].id}' if more else None,
    )


def make_thumbnail(path: str) -> bytes:
    with Image.open(path) as image:
        # JPEG can be decoded small to begin with.
        image.draft('RGB', THUMBNAIL_SIZE)
        image = ImageOps.exif_transpose(image)
        image.thumbnail(THUMBNAIL_SIZE)
        if image.mode not in ('RGB', 'RGBA'):
            image = image.convert('RGBA' if 'transparency' in image.info else 'RGB')
        output = io.BytesIO()
        image.save(output, format='WEBP', quality=80)
        return output.getvalue()


@router.get('/library/{id}/thumbnail')
async def get_thumbnail(id: str, user=Depends(get_verified_user), db: AsyncSession = Depends(get_async_session)):
    """A small copy of an image the user may open."""
    file = await get_file_content_by_id(id, user=user, db=db)
    if not isinstance(file, FileResponse):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail=ERROR_MESSAGES.NOT_FOUND)
    try:
        async with _thumbnails:
            content = await asyncio.to_thread(make_thumbnail, file.path)
    except Exception:
        return file  # Not a format Pillow reads; let the browser try.
    return Response(content, media_type='image/webp', headers={'Cache-Control': 'private, max-age=604800, immutable'})
