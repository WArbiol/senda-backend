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

    async def push(self, user_id: str, request: SyncPushRequest) -> SyncPushResponse:
        applied, skipped = await self._store.push(user_id=user_id, mutations=request.mutations)
        return SyncPushResponse(
            user_id=user_id,
            applied=applied,
            skipped=skipped,
            server_time=datetime.now(UTC),
        )

    async def pull(self, user_id: str, since: datetime | None = None) -> SyncPullResponse:
        records = await self._store.pull(user_id=user_id, since=since)
        return SyncPullResponse(
            user_id=user_id,
            server_time=datetime.now(UTC),
            records=records,
        )
