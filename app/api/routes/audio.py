from fastapi import APIRouter, Depends, Response

from app.api.auth import get_current_user_id
from app.api.dependencies import AppContainer, get_container
from app.domain.audio import (
    AudioBatchRequest,
    AudioBatchResponse,
    AudioSynthesizeRequest,
    AudioSynthesizeResponse,
)

router = APIRouter(prefix="/api/v1/audio", tags=["audio"])


@router.post("/synthesize", response_model=AudioSynthesizeResponse)
async def synthesize_audio(
    payload: AudioSynthesizeRequest,
    _user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> AudioSynthesizeResponse:
    return await container.synthesize_audio_uc.synthesize_one(payload)


@router.post("/synthesize-batch", response_model=AudioBatchResponse)
async def synthesize_audio_batch(
    payload: AudioBatchRequest,
    _user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> AudioBatchResponse:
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
