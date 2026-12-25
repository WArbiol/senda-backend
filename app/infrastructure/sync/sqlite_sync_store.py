import asyncio
import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from app.application.gateways import SyncStore
from app.domain.sync import SyncMutation, SyncRecord


def _to_utc_ms(dt: datetime) -> int:
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return int(aware.timestamp() * 1000)


def _to_utc_iso(dt: datetime) -> str:
    aware = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return aware.isoformat()


class LocalSqliteSyncStore(SyncStore):
    """Local SQLite delta sync store with LWW conflict resolution and append-only review_logs."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def store_name(self) -> str:
        return "local_sqlite"

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS sync_records (
                    user_id         TEXT NOT NULL,
                    entity_type     TEXT NOT NULL,
                    entity_id       TEXT NOT NULL,
                    updated_at_ms   INTEGER NOT NULL,
                    updated_at_iso  TEXT NOT NULL,
                    deleted_at_iso  TEXT NULL,
                    payload_json    TEXT NOT NULL,
                    PRIMARY KEY (user_id, entity_type, entity_id)
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_sync_records_user_updated
                ON sync_records(user_id, updated_at_ms)
                """
            )

    def _push_sync(self, user_id: str, mutations: list[SyncMutation]) -> tuple[int, int]:
        applied = 0
        skipped = 0

        with self._connect() as conn:
            for mut in mutations:
                updated_ms = _to_utc_ms(mut.updated_at)
                updated_iso = _to_utc_iso(mut.updated_at)
                deleted_iso = (
                    _to_utc_iso(mut.deleted_at)
                    if mut.deleted_at is not None
                    else (updated_iso if mut.operation == "delete" else None)
                )
                payload_json = json.dumps(mut.payload, ensure_ascii=False)

                existing = conn.execute(
                    """
                    SELECT updated_at_ms FROM sync_records
                    WHERE user_id = ? AND entity_type = ? AND entity_id = ?
                    """,
                    (user_id, mut.entity_type, mut.entity_id),
                ).fetchone()

                # Append-only rule for review_log: never mutate once written
                if mut.entity_type == "review_log":
                    if existing is not None:
                        skipped += 1
                        continue
                    conn.execute(
                        """
                        INSERT INTO sync_records (
                            user_id, entity_type, entity_id,
                            updated_at_ms, updated_at_iso, deleted_at_iso, payload_json
                        ) VALUES (?, ?, ?, ?, ?, NULL, ?)
                        """,
                        (
                            user_id,
                            mut.entity_type,
                            mut.entity_id,
                            updated_ms,
                            updated_iso,
                            payload_json,
                        ),
                    )
                    applied += 1
                    continue

                # Last-Write-Wins rule for mutable entities
                if existing is not None and updated_ms <= int(existing["updated_at_ms"]):
                    skipped += 1
                    continue

                conn.execute(
                    """
                    INSERT INTO sync_records (
                        user_id, entity_type, entity_id,
                        updated_at_ms, updated_at_iso, deleted_at_iso, payload_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, entity_type, entity_id) DO UPDATE SET
                        updated_at_ms = excluded.updated_at_ms,
                        updated_at_iso = excluded.updated_at_iso,
                        deleted_at_iso = excluded.deleted_at_iso,
                        payload_json = excluded.payload_json
                    """,
                    (
                        user_id,
                        mut.entity_type,
                        mut.entity_id,
                        updated_ms,
                        updated_iso,
                        deleted_iso,
                        payload_json,
                    ),
                )
                applied += 1

        return applied, skipped

    def _pull_sync(self, user_id: str, since: datetime | None) -> list[SyncRecord]:
        with self._connect() as conn:
            if since is not None:
                since_ms = _to_utc_ms(since)
                rows = conn.execute(
                    """
                    SELECT entity_type, entity_id, updated_at_iso, deleted_at_iso, payload_json
                    FROM sync_records
                    WHERE user_id = ? AND updated_at_ms > ?
                    ORDER BY updated_at_ms ASC
                    """,
                    (user_id, since_ms),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT entity_type, entity_id, updated_at_iso, deleted_at_iso, payload_json
                    FROM sync_records
                    WHERE user_id = ?
                    ORDER BY updated_at_ms ASC
                    """,
                    (user_id,),
                ).fetchall()

        records: list[SyncRecord] = []
        for row in rows:
            records.append(
                SyncRecord(
                    entity_type=row["entity_type"],
                    entity_id=row["entity_id"],
                    updated_at=datetime.fromisoformat(row["updated_at_iso"]),
                    deleted_at=(
                        datetime.fromisoformat(row["deleted_at_iso"])
                        if row["deleted_at_iso"]
                        else None
                    ),
                    payload=json.loads(row["payload_json"]),
                )
            )
        return records

    async def push(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None = None,
    ) -> tuple[int, int]:
        _ = access_token
        return await asyncio.to_thread(self._push_sync, user_id, mutations)

    async def pull(
        self,
        user_id: str,
        since: datetime | None = None,
        *,
        access_token: str | None = None,
    ) -> list[SyncRecord]:
        _ = access_token
        return await asyncio.to_thread(self._pull_sync, user_id, since)
