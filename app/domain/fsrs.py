from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ReviewLogInput(BaseModel):
    card_id: str = Field(min_length=1)
    rating: int = Field(ge=1, le=4, description="1=Again, 2=Hard, 3=Good, 4=Easy")
    state_before: Literal["new", "learning", "review", "relearning"] = "review"
    stability_before: float | None = None
    difficulty_before: float | None = None
    scheduled_days: float = Field(default=0.0, ge=0.0)
    elapsed_days: float = Field(default=0.0, ge=0.0)
    duration_ms: int = Field(default=0, ge=0)
    reviewed_at: datetime


class FSRSOptimizeRequest(BaseModel):
    deck_id: str = Field(min_length=1)
    review_logs: list[ReviewLogInput] = Field(default_factory=list, max_length=25000)


class FSRSOptimizeResponse(BaseModel):
    deck_id: str
    parameters: list[float]
    method: Literal["default_insufficient_data", "gradient_retention_calibration"]
    review_count: int
    loss_before: float | None = None
    loss_after: float | None = None
    message: str
