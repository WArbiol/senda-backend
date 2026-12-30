from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

SyncEntityType = Literal[
    "deck_options",
    "deck",
    "note",
    "note_example",
    "card",
    "review_log",
]

SyncOperation = Literal["upsert", "delete"]


class SyncMutation(BaseModel):
    entity_type: SyncEntityType
    entity_id: str = Field(min_length=1)
    operation: SyncOperation = "upsert"
    updated_at: datetime
    deleted_at: datetime | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class SyncPushRequest(BaseModel):
    mutations: list[SyncMutation] = Field(default_factory=list, max_length=2000)


class SyncPushItemResult(BaseModel):
    entity_type: SyncEntityType
    entity_id: str
    status: Literal["applied", "skipped", "rejected"]
    error: str | None = None
    http_status: int | None = None


class SyncPushResponse(BaseModel):
    user_id: str
    applied: int
    skipped: int
    rejected: int = 0
    server_time: datetime
    results: list[SyncPushItemResult] = Field(default_factory=list)


class SyncRecord(BaseModel):
    entity_type: SyncEntityType
    entity_id: str
    updated_at: datetime
    deleted_at: datetime | None = None
    payload: dict[str, Any]
    server_updated_at: datetime | None = Field(default=None, exclude=True)


class SyncPullResponse(BaseModel):
    user_id: str
    server_time: datetime
    records: list[SyncRecord]
