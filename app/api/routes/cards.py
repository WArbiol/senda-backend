from fastapi import APIRouter, Depends, Request

from app.api.auth import get_current_user_id
from app.api.dependencies import AppContainer, get_container
from app.domain.cards import (
    CardEditRequest,
    CardEditResponse,
    CardGenerateRequest,
    CardGenerateResponse,
)

router = APIRouter(prefix="/api/v1/cards", tags=["cards"])


def _rate_limit_key(user_id: str, request: Request) -> str:
    if user_id:
        return f"user:{user_id}"
    client_host = request.client.host if request.client else "unknown"
    return f"ip:{client_host}"


@router.post("/generate", response_model=CardGenerateResponse)
async def generate_cards(
    payload: CardGenerateRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> CardGenerateResponse:
    container.cards_rate_limiter.check(_rate_limit_key(user_id, request), units=1)
    return await container.generate_cards_uc.execute(payload)


@router.post("/edit", response_model=CardEditResponse)
async def edit_cards(
    payload: CardEditRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> CardEditResponse:
    container.cards_rate_limiter.check(_rate_limit_key(user_id, request), units=1)
    return await container.edit_cards_uc.execute(payload)
