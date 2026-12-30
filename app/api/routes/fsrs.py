import asyncio

from fastapi import APIRouter, Depends, Request

from app.api.auth import get_current_user_id
from app.api.dependencies import AppContainer, get_container
from app.domain.fsrs import FSRSOptimizeRequest, FSRSOptimizeResponse

router = APIRouter(prefix="/api/v1/fsrs", tags=["fsrs"])


def _rate_limit_key(user_id: str, request: Request) -> str:
    if user_id:
        return f"user:{user_id}"
    client_host = request.client.host if request.client else "unknown"
    return f"ip:{client_host}"


@router.post("/optimize", response_model=FSRSOptimizeResponse)
async def optimize_fsrs(
    payload: FSRSOptimizeRequest,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    container: AppContainer = Depends(get_container),
) -> FSRSOptimizeResponse:
    container.fsrs_rate_limiter.check(_rate_limit_key(user_id, request), units=1)
    return await asyncio.to_thread(container.optimize_fsrs_uc.execute, payload)
