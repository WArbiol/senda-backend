from datetime import UTC, datetime, timedelta

import fsrs
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_fsrs_optimize_returns_default_when_insufficient_data(client: AsyncClient) -> None:
    now = datetime.now(UTC)
    logs = [
        {
            "card_id": f"card-{i}",
            "rating": 3,
            "state_before": "new",
            "scheduled_days": 1.0,
            "elapsed_days": 1.0,
            "reviewed_at": (now - timedelta(days=5 - i)).isoformat(),
        }
        for i in range(5)
    ]

    resp = await client.post(
        "/api/v1/fsrs/optimize",
        json={"deck_id": "deck-1", "review_logs": logs},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["method"] == "default_insufficient_data"
    assert body["review_count"] == 5
    assert len(body["parameters"]) == len(fsrs.Scheduler().parameters)
    assert "20" in body["message"]
    # Validate compatibility with fsrs.Scheduler
    scheduler = fsrs.Scheduler(parameters=tuple(body["parameters"]))
    assert len(scheduler.parameters) == len(body["parameters"])


@pytest.mark.asyncio
async def test_fsrs_optimize_calibrates_weights_with_sufficient_review_logs(
    client: AsyncClient,
) -> None:
    now = datetime.now(UTC)
    logs = []
    # 40 reviews across 10 cards with realistic progression and lapses
    for card_idx in range(10):
        card_id = f"card-{card_idx}"
        day_offset = 40
        for step in range(4):
            rating = 1 if (card_idx % 4 == 0 and step == 2) else (4 if card_idx % 3 == 0 else 3)
            elapsed = 0.0 if step == 0 else float(2**step)
            logs.append(
                {
                    "card_id": card_id,
                    "rating": rating,
                    "state_before": "new" if step == 0 else "review",
                    "scheduled_days": max(1.0, elapsed),
                    "elapsed_days": elapsed,
                    "reviewed_at": (now - timedelta(days=day_offset)).isoformat(),
                }
            )
            day_offset -= max(1, int(elapsed) + 1)

    resp = await client.post(
        "/api/v1/fsrs/optimize",
        json={"deck_id": "deck-1", "review_logs": logs},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["method"] == "gradient_retention_calibration"
    assert body["review_count"] == 40
    assert len(body["parameters"]) == len(fsrs.Scheduler().parameters)
    assert body["loss_after"] <= body["loss_before"] + 1e-6

    # Resulting parameters MUST be accepted by official fsrs.Scheduler
    scheduler = fsrs.Scheduler(parameters=tuple(body["parameters"]))
    card = fsrs.Card()
    next_card, _ = scheduler.review_card(card, fsrs.Rating.Good)
    assert next_card.due is not None
