import json
import logging
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import httpx

from app.application.gateways import SyncStore
from app.domain.exceptions import SyncError
from app.domain.sync import SyncEntityType, SyncMutation, SyncPushItemResult, SyncRecord

logger = logging.getLogger(__name__)

_MAX_GET_IDS = 150
_MAX_POST_ROWS = 100
_MAX_POST_BYTES = 1_500_000
_FATAL_SYNC_STATUS_CODES = frozenset({401, 403, 408, 429})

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

# Columns required on INSERT for each table; partial upserts omitting any of these use PATCH
_REQUIRED_INSERT_FIELDS: dict[SyncEntityType, frozenset[str]] = {
    "deck_options": frozenset({"name"}),
    "deck": frozenset({"name"}),
    "note": frozenset({"deck_id", "front", "word"}),
    "note_example": frozenset({"note_id", "sentence"}),
    "card": frozenset({"note_id", "deck_id"}),
    "review_log": frozenset({"card_id", "deck_id", "rating", "state_before"}),
}

_JSONB_FIELDS = frozenset(
    {"notes_json", "tags_json", "easy_days_json", "fsrs_parameters_json"}
)


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def _iso_utc(dt: datetime) -> str:
    return _ensure_utc(dt).isoformat()


def _parse_iso_utc(raw: str) -> datetime:
    return _ensure_utc(datetime.fromisoformat(raw.replace("Z", "+00:00")))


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


def _json_bytes_len(obj: Any) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))


def _split_batches_by_count_and_bytes(
    items: list[dict[str, Any]],
    *,
    max_rows: int = _MAX_POST_ROWS,
    max_bytes: int = _MAX_POST_BYTES,
) -> list[list[dict[str, Any]]]:
    batches: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    current_bytes = 2  # JSON array brackets '[]'

    for row in items:
        row_bytes = _json_bytes_len(row)
        comma = 1 if current else 0
        if current and (
            len(current) >= max_rows or (current_bytes + comma + row_bytes) > max_bytes
        ):
            batches.append(current)
            current = [row]
            current_bytes = 2 + row_bytes
        else:
            current.append(row)
            current_bytes += comma + row_bytes

    if current:
        batches.append(current)
    return batches


def _raise_for_fatal_status(resp: httpx.Response, context: str) -> None:
    if resp.status_code in (401, 403):
        raise SyncError(
            f"Sessão expirada ou sem permissão no Supabase (HTTP {resp.status_code})."
        )
    if resp.status_code in _FATAL_SYNC_STATUS_CODES or resp.status_code >= 500:
        raise SyncError(
            f"Falha em {context} no Supabase (HTTP {resp.status_code}): {resp.text[:200]}"
        )


class SupabaseSyncStore(SyncStore):
    """PostgREST sync store for Supabase Postgres with batching, LWW, and 4xx isolation.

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

    async def _fetch_existing_by_id(
        self,
        client: httpx.AsyncClient,
        *,
        table: str,
        user_id: str,
        entity_ids: list[str],
        access_token: str | None,
    ) -> dict[str, datetime]:
        existing_by_id: dict[str, datetime] = {}
        unique_ids = list(dict.fromkeys(entity_ids))
        for start in range(0, len(unique_ids), _MAX_GET_IDS):
            chunk = unique_ids[start : start + _MAX_GET_IDS]
            id_filter = ",".join(chunk)
            resp = await client.get(
                f"{self._rest_url}/{table}",
                params={
                    "id": f"in.({id_filter})",
                    "user_id": f"eq.{user_id}",
                    "select": "id,updated_at",
                },
                headers=self._headers(access_token=access_token),
            )
            if resp.status_code in (401, 403):
                raise SyncError(
                    f"Sessão expirada ou sem permissão no Supabase (HTTP {resp.status_code})."
                )
            if resp.status_code >= 300:
                raise SyncError(
                    f"Falha ao consultar {table} no Supabase "
                    f"(HTTP {resp.status_code}): {resp.text[:200]}"
                )
            rows = resp.json()
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and "id" in row and "updated_at" in row:
                        existing_by_id[str(row["id"])] = _parse_iso_utc(str(row["updated_at"]))
        return existing_by_id

    async def _execute_post_batch(
        self,
        client: httpx.AsyncClient,
        *,
        table: str,
        prefer: str,
        batch_entries: list[tuple[int, SyncMutation, dict[str, Any]]],
        access_token: str | None,
        isolate_4xx: bool,
        results_by_idx: dict[int, SyncPushItemResult],
    ) -> tuple[int, int]:
        applied = 0
        rows = [entry[2] for entry in batch_entries]
        resp = await client.post(
            f"{self._rest_url}/{table}",
            json=rows,
            headers=self._headers(access_token=access_token, prefer=prefer),
        )
        _raise_for_fatal_status(resp, f"POST {table}")
        if resp.status_code < 300:
            for orig_idx, mut, _row in batch_entries:
                results_by_idx[orig_idx] = SyncPushItemResult(
                    entity_type=mut.entity_type,
                    entity_id=mut.entity_id,
                    status="applied",
                )
            return len(batch_entries), 0

        if not isolate_4xx:
            raise SyncError(
                f"Falha ao salvar {table} no Supabase "
                f"(HTTP {resp.status_code}): {resp.text[:200]}"
            )

        if len(batch_entries) == 1:
            orig_idx, mut, _row = batch_entries[0]
            results_by_idx[orig_idx] = SyncPushItemResult(
                entity_type=mut.entity_type,
                entity_id=mut.entity_id,
                status="rejected",
                error=resp.text[:200],
                http_status=resp.status_code,
            )
            return 0, 0

        # Batch failed with 4xx: retry each row individually to isolate poisoned item
        for orig_idx, mut, row in batch_entries:
            item_resp = await client.post(
                f"{self._rest_url}/{table}",
                json=[row],
                headers=self._headers(access_token=access_token, prefer=prefer),
            )
            _raise_for_fatal_status(item_resp, f"POST {table}/{mut.entity_id}")
            if item_resp.status_code < 300:
                applied += 1
                results_by_idx[orig_idx] = SyncPushItemResult(
                    entity_type=mut.entity_type,
                    entity_id=mut.entity_id,
                    status="applied",
                )
            else:
                logger.warning(
                    "Supabase rejected %s/%s (HTTP %s): %s",
                    table,
                    mut.entity_id,
                    item_resp.status_code,
                    item_resp.text[:200],
                )
                results_by_idx[orig_idx] = SyncPushItemResult(
                    entity_type=mut.entity_type,
                    entity_id=mut.entity_id,
                    status="rejected",
                    error=item_resp.text[:200],
                    http_status=item_resp.status_code,
                )
        return applied, 0

    async def _push_impl(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None,
        isolate_4xx: bool,
    ) -> tuple[int, int, list[SyncPushItemResult]]:
        if not mutations:
            return 0, 0, []

        results_by_idx: dict[int, SyncPushItemResult] = {}

        # Coalesce duplicate (entity_type, entity_id) in the same chunk
        winners_by_key: dict[tuple[SyncEntityType, str], tuple[int, SyncMutation]] = {}
        for idx, mut in enumerate(mutations):
            key = (mut.entity_type, mut.entity_id)
            prev = winners_by_key.get(key)
            if prev is None:
                winners_by_key[key] = (idx, mut)
                continue
            prev_idx, prev_mut = prev
            prev_rank = (
                _ensure_utc(prev_mut.updated_at),
                1 if prev_mut.operation == "delete" else 0,
                prev_idx,
            )
            cur_rank = (
                _ensure_utc(mut.updated_at),
                1 if mut.operation == "delete" else 0,
                idx,
            )
            if cur_rank >= prev_rank:
                results_by_idx[prev_idx] = SyncPushItemResult(
                    entity_type=prev_mut.entity_type,
                    entity_id=prev_mut.entity_id,
                    status="skipped",
                )
                winners_by_key[key] = (idx, mut)
            else:
                results_by_idx[idx] = SyncPushItemResult(
                    entity_type=mut.entity_type,
                    entity_id=mut.entity_id,
                    status="skipped",
                )

        # Group winners by entity_type in FK dependency order
        grouped: dict[SyncEntityType, list[tuple[int, SyncMutation]]] = defaultdict(list)
        for orig_idx, mut in sorted(
            winners_by_key.values(),
            key=lambda item: (
                _ENTITY_ORDER[item[1].entity_type],
                _ensure_utc(item[1].updated_at),
                item[0],
            ),
        ):
            grouped[mut.entity_type].append((orig_idx, mut))

        applied = 0
        skipped = sum(1 for r in results_by_idx.values() if r.status == "skipped")

        try:
            async with httpx.AsyncClient(timeout=self._timeout) as client:
                for entity_type in sorted(grouped.keys(), key=lambda et: _ENTITY_ORDER[et]):
                    table = _TABLE_BY_ENTITY[entity_type]
                    entries = grouped[entity_type]
                    existing_by_id = await self._fetch_existing_by_id(
                        client,
                        table=table,
                        user_id=user_id,
                        entity_ids=[mut.entity_id for _, mut in entries],
                        access_token=access_token,
                    )

                    post_entries_by_keys: dict[
                        frozenset[str], list[tuple[int, SyncMutation, dict[str, Any]]]
                    ] = defaultdict(list)
                    patch_entries: list[tuple[int, SyncMutation, dict[str, Any]]] = []

                    for orig_idx, mut in entries:
                        existing_updated = existing_by_id.get(mut.entity_id)
                        incoming_updated = _ensure_utc(mut.updated_at)
                        normalized = _normalize_payload(mut.payload)
                        deleted_at = (
                            _iso_utc(mut.deleted_at)
                            if mut.deleted_at is not None
                            else (_iso_utc(mut.updated_at) if mut.operation == "delete" else None)
                        )

                        if entity_type == "review_log":
                            if mut.operation == "delete":
                                if (
                                    existing_updated is None
                                    or incoming_updated <= existing_updated
                                ):
                                    skipped += 1
                                    results_by_idx[orig_idx] = SyncPushItemResult(
                                        entity_type=entity_type,
                                        entity_id=mut.entity_id,
                                        status="skipped",
                                    )
                                    continue
                                patch_entries.append(
                                    (
                                        orig_idx,
                                        mut,
                                        {
                                            "updated_at": _iso_utc(mut.updated_at),
                                            "deleted_at": deleted_at,
                                        },
                                    )
                                )
                                continue

                            if existing_updated is not None:
                                skipped += 1
                                results_by_idx[orig_idx] = SyncPushItemResult(
                                    entity_type=entity_type,
                                    entity_id=mut.entity_id,
                                    status="skipped",
                                )
                                continue

                            row = {
                                **normalized,
                                "id": mut.entity_id,
                                "user_id": user_id,
                                "updated_at": _iso_utc(mut.updated_at),
                            }
                            post_entries_by_keys[frozenset(row.keys())].append(
                                (orig_idx, mut, row)
                            )
                            continue

                        # Mutable entities
                        if existing_updated is not None and incoming_updated <= existing_updated:
                            skipped += 1
                            results_by_idx[orig_idx] = SyncPushItemResult(
                                entity_type=entity_type,
                                entity_id=mut.entity_id,
                                status="skipped",
                            )
                            continue

                        if mut.operation == "delete":
                            if existing_updated is None:
                                skipped += 1
                                results_by_idx[orig_idx] = SyncPushItemResult(
                                    entity_type=entity_type,
                                    entity_id=mut.entity_id,
                                    status="skipped",
                                )
                                continue
                            patch_entries.append(
                                (
                                    orig_idx,
                                    mut,
                                    {
                                        "updated_at": _iso_utc(mut.updated_at),
                                        "deleted_at": deleted_at,
                                    },
                                )
                            )
                            continue

                        required_fields = _REQUIRED_INSERT_FIELDS[entity_type]
                        is_partial_existing = (
                            existing_updated is not None
                            and not required_fields.issubset(normalized.keys())
                        )
                        if is_partial_existing:
                            patch_body = {
                                k: v
                                for k, v in normalized.items()
                                if k not in ("id", "user_id")
                            }
                            patch_body["updated_at"] = _iso_utc(mut.updated_at)
                            if mut.deleted_at is not None:
                                patch_body["deleted_at"] = deleted_at
                            patch_entries.append((orig_idx, mut, patch_body))
                        else:
                            row = {
                                **normalized,
                                "id": mut.entity_id,
                                "user_id": user_id,
                                "updated_at": _iso_utc(mut.updated_at),
                                "deleted_at": deleted_at,
                            }
                            post_entries_by_keys[frozenset(row.keys())].append(
                                (orig_idx, mut, row)
                            )

                    # Execute homogeneous POST batches
                    prefer = (
                        "resolution=ignore-duplicates"
                        if entity_type == "review_log"
                        else "resolution=merge-duplicates"
                    )
                    for key_group in post_entries_by_keys.values():
                        row_to_entry = list(key_group)
                        batches_rows = _split_batches_by_count_and_bytes(
                            [entry[2] for entry in row_to_entry],
                            max_rows=_MAX_POST_ROWS,
                            max_bytes=_MAX_POST_BYTES,
                        )
                        cursor = 0
                        for b_rows in batches_rows:
                            sub_entries = row_to_entry[cursor : cursor + len(b_rows)]
                            cursor += len(b_rows)
                            b_applied, b_skipped = await self._execute_post_batch(
                                client,
                                table=table,
                                prefer=prefer,
                                batch_entries=sub_entries,
                                access_token=access_token,
                                isolate_4xx=isolate_4xx,
                                results_by_idx=results_by_idx,
                            )
                            applied += b_applied
                            skipped += b_skipped

                    # Execute PATCH mutations (deletes & partial upserts on existing rows)
                    for orig_idx, mut, patch_body in patch_entries:
                        resp = await client.patch(
                            f"{self._rest_url}/{table}",
                            params={"id": f"eq.{mut.entity_id}", "user_id": f"eq.{user_id}"},
                            json=patch_body,
                            headers=self._headers(access_token=access_token),
                        )
                        _raise_for_fatal_status(resp, f"PATCH {table}/{mut.entity_id}")
                        if resp.status_code < 300:
                            applied += 1
                            results_by_idx[orig_idx] = SyncPushItemResult(
                                entity_type=entity_type,
                                entity_id=mut.entity_id,
                                status="applied",
                            )
                        elif isolate_4xx:
                            results_by_idx[orig_idx] = SyncPushItemResult(
                                entity_type=entity_type,
                                entity_id=mut.entity_id,
                                status="rejected",
                                error=resp.text[:200],
                                http_status=resp.status_code,
                            )
                        else:
                            raise SyncError(
                                f"Falha ao salvar {table}/{mut.entity_id} no Supabase "
                                f"(HTTP {resp.status_code}): {resp.text[:200]}"
                            )
        except httpx.HTTPError as exc:
            raise SyncError(f"Erro ao sincronizar com Supabase: {exc}") from exc

        ordered_results = [results_by_idx[i] for i in range(len(mutations))]
        return applied, skipped, ordered_results

    async def push(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None = None,
    ) -> tuple[int, int]:
        applied, skipped, _ = await self._push_impl(
            user_id,
            mutations,
            access_token=access_token,
            isolate_4xx=False,
        )
        return applied, skipped

    async def push_detailed(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None = None,
    ) -> tuple[int, int, list[SyncPushItemResult]]:
        return await self._push_impl(
            user_id,
            mutations,
            access_token=access_token,
            isolate_4xx=True,
        )

    async def bulk_insert_tables(
        self,
        user_id: str,
        tables: list[tuple[str, list[dict[str, Any]]]],
        *,
        access_token: str | None = None,
        chunk_size: int = 200,
    ) -> dict[str, int]:
        """Fast bulk insert/upsert into Supabase PostgREST respecting user RLS and 1.5MB cap."""
        counts: dict[str, int] = {}
        try:
            async with httpx.AsyncClient(timeout=max(self._timeout, 30.0)) as client:
                for table, rows in tables:
                    inserted = 0
                    if not rows:
                        counts[table] = 0
                        continue
                    prefer = (
                        "resolution=ignore-duplicates"
                        if table == "review_logs"
                        else "resolution=merge-duplicates"
                    )
                    normalized_rows = [
                        {**_normalize_payload(r), "user_id": user_id}
                        for r in rows
                    ]
                    batches = _split_batches_by_count_and_bytes(
                        normalized_rows,
                        max_rows=max(1, chunk_size),
                        max_bytes=_MAX_POST_BYTES,
                    )
                    for batch in batches:
                        resp = await client.post(
                            f"{self._rest_url}/{table}",
                            json=batch,
                            headers=self._headers(
                                access_token=access_token,
                                prefer=prefer,
                            ),
                        )
                        if resp.status_code in (401, 403):
                            raise SyncError(
                                "Sessão expirada ou sem permissão no Supabase "
                                f"(HTTP {resp.status_code})."
                            )
                        if resp.status_code >= 300:
                            raise SyncError(
                                f"Falha ao importar tabela {table} no Supabase "
                                f"(HTTP {resp.status_code}): {resp.text[:250]}"
                            )
                        inserted += len(batch)
                    counts[table] = inserted
        except httpx.HTTPError as exc:
            raise SyncError(f"Erro de conexão ao importar para Supabase: {exc}") from exc
        return counts

    async def pull(
        self,
        user_id: str,
        since: datetime | None = None,
        *,
        access_token: str | None = None,
    ) -> list[SyncRecord]:
        records: list[SyncRecord] = []
        page_size = 1000
        try:
            async with httpx.AsyncClient(timeout=max(self._timeout, 25.0)) as client:
                for entity_type, table in _TABLE_BY_ENTITY.items():
                    offset = 0
                    while True:
                        params: dict[str, str] = {
                            "user_id": f"eq.{user_id}",
                            "order": "server_updated_at.asc,id.asc",
                        }
                        if since is not None:
                            params["server_updated_at"] = f"gt.{_iso_utc(since)}"

                        headers = self._headers(access_token=access_token)
                        headers["Range-Unit"] = "items"
                        headers["Range"] = f"{offset}-{offset + page_size - 1}"

                        resp = await client.get(
                            f"{self._rest_url}/{table}",
                            params=params,
                            headers=headers,
                        )
                        if resp.status_code in (401, 403):
                            raise SyncError(
                                "Sessão expirada ou sem permissão no Supabase "
                                f"(HTTP {resp.status_code})."
                            )
                        if resp.status_code == 416:
                            break
                        if resp.status_code not in (200, 206):
                            logger.warning(
                                "Supabase pull failed for table %s (HTTP %s): %s",
                                table,
                                resp.status_code,
                                resp.text[:200],
                            )
                            raise SyncError(
                                f"Falha ao puxar tabela {table} do Supabase "
                                f"(HTTP {resp.status_code}): {resp.text[:200]}"
                            )
                        batch = resp.json()
                        if not isinstance(batch, list) or not batch:
                            break
                        for row in batch:
                            updated_raw = str(
                                row.get("updated_at") or datetime.now(UTC).isoformat()
                            )
                            server_updated_raw = row.get("server_updated_at")
                            deleted_raw = row.get("deleted_at")
                            updated_dt = _parse_iso_utc(updated_raw)
                            server_updated_dt = (
                                _parse_iso_utc(str(server_updated_raw))
                                if server_updated_raw
                                else updated_dt
                            )
                            records.append(
                                SyncRecord(
                                    entity_type=entity_type,
                                    entity_id=str(row["id"]),
                                    updated_at=updated_dt,
                                    deleted_at=(
                                        _parse_iso_utc(str(deleted_raw))
                                        if deleted_raw
                                        else None
                                    ),
                                    payload=row,
                                    server_updated_at=server_updated_dt,
                                )
                            )
                        if len(batch) < page_size:
                            break
                        offset += page_size
        except httpx.HTTPError as exc:
            raise SyncError(f"Erro ao puxar deltas do Supabase: {exc}") from exc

        records.sort(
            key=lambda r: (
                _ENTITY_ORDER[r.entity_type],
                r.server_updated_at or r.updated_at,
                r.entity_id,
            )
        )
        return records
