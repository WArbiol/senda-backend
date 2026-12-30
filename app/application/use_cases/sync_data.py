from datetime import UTC, datetime, timedelta

from app.application.gateways import SyncStore
from app.domain.media import sanitize_card_image_data
from app.domain.sync import (
    SyncMutation,
    SyncPullResponse,
    SyncPushRequest,
    SyncPushResponse,
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _sanitize_mutations(mutations: list[SyncMutation]) -> list[SyncMutation]:
    sanitized: list[SyncMutation] = []
    for mut in mutations:
        if mut.entity_type == "note" and "image_data" in mut.payload:
            payload = dict(mut.payload)
            raw_image = payload.get("image_data")
            payload["image_data"] = (
                sanitize_card_image_data(raw_image) if isinstance(raw_image, str) else None
            )
            sanitized.append(mut.model_copy(update={"payload": payload}))
        else:
            sanitized.append(mut)
    return sanitized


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
        clean_mutations = _sanitize_mutations(request.mutations)
        applied, skipped, results = await self._store.push_detailed(
            user_id=user_id,
            mutations=clean_mutations,
            access_token=access_token,
        )
        rejected = sum(1 for item in results if item.status == "rejected")
        return SyncPushResponse(
            user_id=user_id,
            applied=applied,
            skipped=skipped,
            rejected=rejected,
            server_time=datetime.now(UTC),
            results=results,
        )

    async def pull(
        self,
        user_id: str,
        since: datetime | None = None,
        *,
        access_token: str | None = None,
    ) -> SyncPullResponse:
        pull_started_at = datetime.now(UTC)
        records = await self._store.pull(
            user_id=user_id,
            since=since,
            access_token=access_token,
        )
        if records:
            server_time = max(
                _ensure_utc(r.server_updated_at or r.updated_at) for r in records
            )
        else:
            server_time = pull_started_at - timedelta(seconds=2)
            if since is not None:
                since_utc = _ensure_utc(since)
                if server_time < since_utc:
                    server_time = since_utc

        return SyncPullResponse(
            user_id=user_id,
            server_time=server_time,
            records=records,
        )
