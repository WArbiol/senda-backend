from fastapi import APIRouter, Depends

from app.api.auth import get_current_user_id
from app.api.dependencies import AppContainer, get_container
from app.domain.fsrs import FSRSOptimizeRequest, FSRSOptimizeResponse

router = APIRouter(prefix="/api/v1/fsrs", tags=["fsrs"])


@router.post("/optimize", response_model=FSRSOptimizeResponse)
async def optimize_fsrs(
    payload: FSRSOptimizeRequest,
    _user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> FSRSOptimizeResponse:
    return container.optimize_fsrs_uc.execute(payload)
