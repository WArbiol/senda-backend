import json
import logging
from datetime import UTC, datetime
from typing import Any

import httpx

from app.application.gateways import SyncStore
from app.domain.exceptions import SyncError
from app.domain.sync import SyncEntityType, SyncMutation, SyncRecord

logger = logging.getLogger(__name__)

_TABLE_BY_ENTITY: dict[SyncEntityType, str] = {
    "deck_options": "deck_options",
    "deck": "decks",
    "note": "notes",
    "note_example": "note_examples",
    "card": "cards",
    "review_log": "review_logs",
}

# Foreign-key dependency order so parent rows always land before children
_ENTITY_ORDER: dict[SyncEntityType, int] = {
    "deck_options": 0,
    "deck": 1,
    "note": 2,
    "note_example": 3,
    "card": 4,
    "review_log": 5,
}

_JSONB_FIELDS = frozenset(
    {"notes_json", "tags_json", "easy_days_json", "fsrs_parameters_json"}
)


def _iso_utc(dt: datetime) -> str:
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.isoformat()


def _normalize_payload(payload: dict[str, Any]) -> dict[str, Any]:
    cleaned: dict[str, Any] = {}
    for key, value in payload.items():
        if key in _JSONB_FIELDS and isinstance(value, str):
            try:
                cleaned[key] = json.loads(value)
            except json.JSONDecodeError:
                cleaned[key] = value
        else:
            cleaned[key] = value
    return cleaned


class SupabaseSyncStore(SyncStore):
    """PostgREST sync store for Supabase Postgres with LWW and append-only logs.

    Forwards the authenticated user's Bearer JWT when present so Postgres RLS
    enforces strict per-user isolation without requiring a service_role key.
    """

    def __init__(
        self,
        *,
        supabase_url: str,
        api_key: str,
        service_role_key: str = "",
        timeout_seconds: float = 15.0,
    ) -> None:
        self._rest_url = f"{supabase_url.rstrip('/')}/rest/v1"
        self._api_key = api_key
        self._service_role_key = service_role_key
        self._timeout = timeout_seconds

    @property
    def store_name(self) -> str:
        return "supabase"

    def _headers(
        self,
        *,
        access_token: str | None = None,
        prefer: str | None = None,
    ) -> dict[str, str]:
        bearer = access_token or self._service_role_key or self._api_key
        apikey = self._api_key or self._service_role_key
        headers = {
            "apikey": apikey,
            "Authorization": f"Bearer {bearer}",
            "Content-Type": "application/json",
        }
        if prefer:
            headers["Prefer"] = prefer
        return headers

    async def push(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None = None,
    ) -> tuple[int, int]:
        applied = 0
        skipped = 0
        ordered = sorted(mutations, key=lambda m: (_ENTITY_ORDER[m.entity_type], m.updated_at))
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                for mut in ordered:
                    table = _TABLE_BY_ENTITY[mut.entity_type]
                    existing_resp = await client.get(
                        f"{self._rest_url}/{table}",
                        params={
                            "id": f"eq.{mut.entity_id}",
                            "user_id": f"eq.{user_id}",
                            "select": "id,updated_at",
                        },
                        headers=self._headers(access_token=access_token),
                    )
                    existing_rows = existing_resp.json() if existing_resp.status_code == 200 else []
                    normalized = _normalize_payload(mut.payload)

                    if mut.entity_type == "review_log":
                        if existing_rows:
                            skipped += 1
                            continue
                        row = {
                            **normalized,
                            "id": mut.entity_id,
                            "user_id": user_id,
                            "updated_at": _iso_utc(mut.updated_at),
                        }
                        resp = await client.post(
                            f"{self._rest_url}/{table}",
                            json=row,
                            headers=self._headers(
                                access_token=access_token,
                                prefer="resolution=ignore-duplicates",
                            ),
                        )
                        if resp.status_code < 300:
                            applied += 1
                        else:
                            logger.warning(
                                "Supabase review_log push failed for %s: %s",
                                mut.entity_id,
                                resp.text,
                            )
                            skipped += 1
                        continue

                    if existing_rows:
                        existing_updated = datetime.fromisoformat(
                            existing_rows[0]["updated_at"].replace("Z", "+00:00")
                        )
                        incoming_updated = (
                            mut.updated_at.replace(tzinfo=UTC)
                            if mut.updated_at.tzinfo is None
                            else mut.updated_at.astimezone(UTC)
                        )
                        if incoming_updated <= existing_updated:
                            skipped += 1
                            continue

                    deleted_at = (
                        _iso_utc(mut.deleted_at)
                        if mut.deleted_at is not None
                        else (_iso_utc(mut.updated_at) if mut.operation == "delete" else None)
                    )

                    if mut.operation == "delete" and not existing_rows:
                        skipped += 1
                        continue

                    if mut.operation == "delete" and existing_rows:
                        resp = await client.patch(
                            f"{self._rest_url}/{table}",
                            params={"id": f"eq.{mut.entity_id}", "user_id": f"eq.{user_id}"},
                            json={
                                "updated_at": _iso_utc(mut.updated_at),
                                "deleted_at": deleted_at,
                            },
                            headers=self._headers(access_token=access_token),
                        )
                    else:
                        row = {
                            **normalized,
                            "id": mut.entity_id,
                            "user_id": user_id,
                            "updated_at": _iso_utc(mut.updated_at),
                            "deleted_at": deleted_at,
                        }
                        resp = await client.post(
                            f"{self._rest_url}/{table}",
                            json=row,
                            headers=self._headers(
                                access_token=access_token,
                                prefer="resolution=merge-duplicates",
                            ),
                        )

                    if resp.status_code < 300:
                        applied += 1
                    else:
                        logger.warning(
                            "Supabase push failed for %s/%s: %s", table, mut.entity_id, resp.text
                        )
                        skipped += 1
        except httpx.HTTPError as exc:
            raise SyncError(f"Erro ao sincronizar com Supabase: {exc}") from exc

        return applied, skipped

    async def pull(
        self,
        user_id: str,
        since: datetime | None = None,
        *,
        access_token: str | None = None,
    ) -> list[SyncRecord]:
        records: list[SyncRecord] = []
        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                for entity_type, table in _TABLE_BY_ENTITY.items():
                    params: dict[str, str] = {
                        "user_id": f"eq.{user_id}",
                        "order": "updated_at.asc",
                    }
                    if since is not None:
                        params["updated_at"] = f"gt.{_iso_utc(since)}"

                    resp = await client.get(
                        f"{self._rest_url}/{table}",
                        params=params,
                        headers=self._headers(access_token=access_token),
                    )
                    if resp.status_code in (401, 403):
                        raise SyncError(
                            "Sessão expirada ou sem permissão no Supabase "
                            f"(HTTP {resp.status_code})."
                        )
                    if resp.status_code != 200:
                        logger.warning(
                            "Supabase pull skipped table %s (HTTP %s): %s",
                            table,
                            resp.status_code,
                            resp.text[:200],
                        )
                        continue
                    for row in resp.json():
                        updated_raw = str(row.get("updated_at") or datetime.now(UTC).isoformat())
                        deleted_raw = row.get("deleted_at")
                        records.append(
                            SyncRecord(
                                entity_type=entity_type,
                                entity_id=str(row["id"]),
                                updated_at=datetime.fromisoformat(
                                    updated_raw.replace("Z", "+00:00")
                                ),
                                deleted_at=(
                                    datetime.fromisoformat(str(deleted_raw).replace("Z", "+00:00"))
                                    if deleted_raw
                                    else None
                                ),
                                payload=row,
                            )
                        )
        except httpx.HTTPError as exc:
            raise SyncError(f"Erro ao puxar deltas do Supabase: {exc}") from exc

        records.sort(key=lambda r: (_ENTITY_ORDER[r.entity_type], r.updated_at))
        return records
