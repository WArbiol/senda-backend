from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.api.auth import AuthContext, get_auth_context
from app.api.dependencies import AppContainer, get_container
from app.domain.sync import SyncPullResponse, SyncPushRequest, SyncPushResponse

router = APIRouter(prefix="/api/v1/sync", tags=["sync"])


@router.post("/push", response_model=SyncPushResponse)
async def push_sync_mutations(
    payload: SyncPushRequest,
    auth: AuthContext = Depends(get_auth_context),
    container: AppContainer = Depends(get_container),
) -> SyncPushResponse:
    return await container.sync_data_uc.push(
        user_id=auth.user_id,
        request=payload,
        access_token=auth.access_token,
    )


@router.get("/pull", response_model=SyncPullResponse)
async def pull_sync_deltas(
    since: datetime | None = Query(default=None, description="ISO-8601 UTC timestamp"),
    auth: AuthContext = Depends(get_auth_context),
    container: AppContainer = Depends(get_container),
) -> SyncPullResponse:
    return await container.sync_data_uc.pull(
        user_id=auth.user_id,
        since=since,
        access_token=auth.access_token,
    )
