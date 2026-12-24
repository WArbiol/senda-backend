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


class SyncPushResponse(BaseModel):
    user_id: str
    applied: int
    skipped: int
    server_time: datetime


class SyncRecord(BaseModel):
    entity_type: SyncEntityType
    entity_id: str
    updated_at: datetime
    deleted_at: datetime | None = None
    payload: dict[str, Any]


class SyncPullResponse(BaseModel):
    user_id: str
    server_time: datetime
    records: list[SyncRecord]
