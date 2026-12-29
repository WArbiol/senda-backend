from fastapi import APIRouter, Depends, Request, Response

from app.api.auth import get_current_user_id
from app.api.dependencies import AppContainer, get_container
from app.domain.audio import (
    AudioBatchRequest,
    AudioBatchResponse,
    AudioSynthesizeRequest,
    AudioSynthesizeResponse,
)

router = APIRouter(prefix="/api/v1/audio", tags=["audio"])


def _rate_limit_key(user_id: str, request: Request) -> str:
    if user_id:
        return f"user:{user_id}"
    client_host = request.client.host if request.client else "unknown"
    return f"ip:{client_host}"


@router.post("/synthesize", response_model=AudioSynthesizeResponse)
async def synthesize_audio(
    payload: AudioSynthesizeRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> AudioSynthesizeResponse:
    container.audio_rate_limiter.check(_rate_limit_key(user_id, request), units=1)
    return await container.synthesize_audio_uc.synthesize_one(payload)


@router.post("/synthesize-raw")
async def synthesize_audio_raw(
    payload: AudioSynthesizeRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> Response:
    """Single-round-trip synthesis returning raw audio bytes directly (no 2nd GET)."""
    container.audio_rate_limiter.check(_rate_limit_key(user_id, request), units=1)
    meta, audio_bytes = await container.synthesize_audio_uc.synthesize_one_with_bytes(payload)
    return Response(
        content=audio_bytes,
        media_type=meta.mime_type,
        headers={
            "X-Audio-Hash": meta.audio_hash,
            "X-Audio-Cached": "true" if meta.cached else "false",
            "X-Audio-Voice": meta.voice_name,
            "X-Audio-Provider": meta.provider,
            "Cache-Control": "private, max-age=31536000, immutable",
        },
    )


@router.post("/synthesize-batch", response_model=AudioBatchResponse)
async def synthesize_audio_batch(
    payload: AudioBatchRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> AudioBatchResponse:
    container.audio_rate_limiter.check(
        _rate_limit_key(user_id, request),
        units=len(payload.items),
    )
    return await container.synthesize_audio_uc.synthesize_batch(payload)


@router.get("/{audio_hash}")
async def get_cached_audio(
    audio_hash: str,
    container: AppContainer = Depends(get_container),
) -> Response:
    audio_bytes, mime_type = await container.synthesize_audio_uc.get_audio(audio_hash)
    return Response(
        content=audio_bytes,
        media_type=mime_type,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable",
            "Accept-Ranges": "bytes",
        },
    )
