from fastapi import APIRouter, Depends

from app.api.auth import get_current_user_id
from app.api.dependencies import AppContainer, get_container
from app.domain.cards import (
    CardEditRequest,
    CardEditResponse,
    CardGenerateRequest,
    CardGenerateResponse,
)

router = APIRouter(prefix="/api/v1/cards", tags=["cards"])


@router.post("/generate", response_model=CardGenerateResponse)
async def generate_cards(
    payload: CardGenerateRequest,
    _user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> CardGenerateResponse:
    return await container.generate_cards_uc.execute(payload)


@router.post("/edit", response_model=CardEditResponse)
async def edit_cards(
    payload: CardEditRequest,
    _user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> CardEditResponse:
    return await container.edit_cards_uc.execute(payload)
