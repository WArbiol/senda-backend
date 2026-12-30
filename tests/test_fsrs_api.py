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


@pytest.mark.asyncio
async def test_fsrs_optimize_high_lapse_deck_lowers_w11_and_post_lapse_stability(
    client: AsyncClient,
) -> None:
    now = datetime.now(UTC)
    logs = []
    # 25 cards, each initially learned then lapsed (rating=1) repeatedly in review
    for card_idx in range(25):
        card_id = f"lapse-card-{card_idx}"
        t0 = now - timedelta(days=40)
        logs.append(
            {
                "card_id": card_id,
                "rating": 3,
                "state_before": "new",
                "scheduled_days": 1.0,
                "elapsed_days": 0.0,
                "reviewed_at": t0.isoformat(),
            }
        )
        for step in range(1, 4):
            logs.append(
                {
                    "card_id": card_id,
                    "rating": 1,
                    "state_before": "review",
                    "scheduled_days": 5.0,
                    "elapsed_days": 5.0,
                    "reviewed_at": (t0 + timedelta(days=step * 5)).isoformat(),
                }
            )

    resp = await client.post(
        "/api/v1/fsrs/optimize",
        json={"deck_id": "deck-lapses", "review_logs": logs},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    body = resp.json()
    default_params = list(fsrs.Scheduler().parameters)
    optimized = body["parameters"]

    # High-lapse deck MUST lower w11 (never increase it)
    assert optimized[11] < default_params[11]

    # Verify lower post-lapse stability in official fsrs.Scheduler
    default_sched = fsrs.Scheduler(parameters=tuple(default_params))
    opt_sched = fsrs.Scheduler(parameters=tuple(optimized))
    base_card = fsrs.Card(state=fsrs.State.Review, stability=10.0, difficulty=6.0)
    base_card.last_review = now - timedelta(days=5)
    after_default, _ = default_sched.review_card(base_card, fsrs.Rating.Again, now)
    after_opt, _ = opt_sched.review_card(base_card, fsrs.Rating.Again, now)
    assert after_opt.stability < after_default.stability


@pytest.mark.asyncio
async def test_fsrs_optimize_respects_official_bounds_and_honest_fallback(
    client: AsyncClient,
) -> None:
    import fsrs.scheduler as fsrs_sched

    from app.application.use_cases import optimize_fsrs as opt_mod
    from app.application.use_cases.optimize_fsrs import OptimizeFSRSUseCase
    from app.domain.fsrs import FSRSOptimizeRequest, ReviewLogInput

    # Optimizer bounds must match official fsrs.scheduler bounds (w20 >= 0.1, w5/w6 <= 4.0)
    for i, (lo, hi, off_lo, off_hi) in enumerate(
        zip(
            opt_mod._LOWER_BOUNDS,
            opt_mod._UPPER_BOUNDS,
            fsrs_sched.LOWER_BOUNDS_PARAMETERS,
            fsrs_sched.UPPER_BOUNDS_PARAMETERS,
            strict=True,
        )
    ):
        assert lo >= off_lo, f"_LOWER_BOUNDS[{i}]={lo} < official {off_lo}"
        assert hi <= off_hi, f"_UPPER_BOUNDS[{i}]={hi} > official {off_hi}"

    now = datetime.now(UTC)
    # Long easy recalls that previously pushed w20 < 0.1 and triggered fake success fallback
    easy_logs = []
    for card_idx in range(30):
        card_id = f"easy-card-{card_idx}"
        t0 = now - timedelta(days=120)
        easy_logs.append(
            {
                "card_id": card_id,
                "rating": 4,
                "state_before": "new",
                "scheduled_days": 8.0,
                "elapsed_days": 0.0,
                "reviewed_at": t0.isoformat(),
            }
        )
        for step in range(1, 4):
            easy_logs.append(
                {
                    "card_id": card_id,
                    "rating": 4,
                    "state_before": "review",
                    "scheduled_days": 30.0,
                    "elapsed_days": 30.0,
                    "reviewed_at": (t0 + timedelta(days=step * 30)).isoformat(),
                }
            )

    resp = await client.post(
        "/api/v1/fsrs/optimize",
        json={"deck_id": "deck-easy", "review_logs": easy_logs},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    body = resp.json()
    params = body["parameters"]
    assert len(params) == 21
    for i, (val, lo, hi) in enumerate(
        zip(
            params,
            fsrs_sched.LOWER_BOUNDS_PARAMETERS,
            fsrs_sched.UPPER_BOUNDS_PARAMETERS,
            strict=True,
        )
    ):
        assert lo <= val <= hi, f"w{i}={val} out of bounds [{lo}, {hi}]"
    assert params[20] >= 0.1
    assert params[5] <= 4.0
    assert params[6] <= 4.0

    # If all logs are same-day learning steps (elapsed_days=0), optimizer cannot meaningfully
    # calibrate long-term stability -> must NOT report fake "sucesso" calibration
    intraday_logs = [
        ReviewLogInput(
            card_id=f"intra-{i // 2}",
            rating=3,
            state_before="learning",
            scheduled_days=0.0,
            elapsed_days=0.0,
            reviewed_at=now - timedelta(minutes=30 - i),
        )
        for i in range(25)
    ]
    uc_res = OptimizeFSRSUseCase().execute(
        FSRSOptimizeRequest(deck_id="deck-intraday", review_logs=intraday_logs)
    )
    assert uc_res.method == "default_insufficient_data"
    assert "sucesso" not in uc_res.message.lower()


@pytest.mark.asyncio
async def test_fsrs_optimize_rejects_over_25000_logs_and_enforces_rate_limit(
    tmp_path: object,
) -> None:
    from pathlib import Path

    from httpx import ASGITransport

    from app.core.config import Settings
    from app.main import create_app

    assert isinstance(tmp_path, Path)
    now_iso = datetime.now(UTC).isoformat()

    # 1. > 25,000 review_logs -> 422 Unprocessable Entity
    settings = Settings(
        app_env="development",
        data_dir=str(tmp_path / "data"),
        tts_provider="local_wav",
        gemini_api_key="",
        google_tts_api_key="",
        supabase_url="",
        supabase_service_role_key="",
    )
    app = create_app(settings_override=settings)
    transport = ASGITransport(app=app)
    too_many_logs = [
        {
            "card_id": "c-1",
            "rating": 3,
            "state_before": "review",
            "scheduled_days": 1.0,
            "elapsed_days": 1.0,
            "reviewed_at": now_iso,
        }
    ] * 25001

    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        over_resp = await ac.post(
            "/api/v1/fsrs/optimize",
            json={"deck_id": "deck-huge", "review_logs": too_many_logs},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert over_resp.status_code == 422

        # 2. Rate limit (10/min) -> 11th request returns 429 with Retry-After
        saw_429 = False
        for _ in range(15):
            r = await ac.post(
                "/api/v1/fsrs/optimize",
                json={"deck_id": "deck-rl", "review_logs": []},
                headers={"Authorization": "Bearer dev-local-token"},
            )
            if r.status_code == 429:
                assert int(r.headers.get("retry-after", "0")) >= 1
                saw_429 = True
                break
            assert r.status_code == 200
        assert saw_429, "Expected HTTP 429 rate limit on /api/v1/fsrs/optimize"
