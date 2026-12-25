from datetime import UTC, datetime

from app.application.gateways import SyncStore
from app.domain.sync import (
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
)


class SyncDataUseCase:
    def __init__(self, store: SyncStore) -> None:
        self._store = store

    async def push(
        self,
        user_id: str,
        request: SyncPushRequest,
        *,
        access_token: str | None = None,
    ) -> SyncPushResponse:
        applied, skipped = await self._store.push(
            user_id=user_id,
            mutations=request.mutations,
            access_token=access_token,
        )
        return SyncPushResponse(
            user_id=user_id,
            applied=applied,
            skipped=skipped,
            server_time=datetime.now(UTC),
        )

    async def pull(
        self,
        user_id: str,
        since: datetime | None = None,
        *,
        access_token: str | None = None,
    ) -> SyncPullResponse:
        records = await self._store.pull(
            user_id=user_id,
            since=since,
            access_token=access_token,
        )
        return SyncPullResponse(
            user_id=user_id,
            server_time=datetime.now(UTC),
            records=records,
        )
