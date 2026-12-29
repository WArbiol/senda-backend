from datetime import UTC, datetime, timedelta

import jwt
import pytest
from httpx import AsyncClient

from app.core.config import Settings


@pytest.mark.asyncio
async def test_sync_push_pull_lww_and_append_only_review_logs(client: AsyncClient) -> None:
    t1 = datetime(2026, 5, 1, 10, 0, 0, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=5)
    t0 = t1 - timedelta(minutes=5)

    # Push initial entities across all 6 syncable types
    push_resp = await client.post(
        "/api/v1/sync/push",
        json={
            "mutations": [
                {
                    "entity_type": "deck_options",
                    "entity_id": "opt-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "opt-1",
                        "name": "Padrão Senda",
                        "desired_retention": 0.90,
                        "new_cards_per_day": 20,
                    },
                },
                {
                    "entity_type": "deck",
                    "entity_id": "deck-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "deck-1",
                        "options_id": "opt-1",
                        "name": "Inglês Diário",
                        "target_lang": "en",
                    },
                },
                {
                    "entity_type": "note",
                    "entity_id": "note-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "note-1",
                        "deck_id": "deck-1",
                        "front": "Barba por fazer",
                        "word": "Stubble",
                    },
                },
                {
                    "entity_type": "note_example",
                    "entity_id": "ex-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "ex-1",
                        "note_id": "note-1",
                        "position": 0,
                        "sentence": "He had two days of stubble.",
                        "translation": "Ele estava com a barba por fazer há dois dias.",
                    },
                },
                {
                    "entity_type": "card",
                    "entity_id": "card-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "card-1",
                        "note_id": "note-1",
                        "deck_id": "deck-1",
                        "state": "review",
                        "reps": 1,
                    },
                },
                {
                    "entity_type": "review_log",
                    "entity_id": "rev-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "rev-1",
                        "card_id": "card-1",
                        "deck_id": "deck-1",
                        "rating": 3,
                        "state_before": "new",
                        "reviewed_at": t1.isoformat(),
                    },
                },
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert push_resp.status_code == 200
    assert push_resp.json()["applied"] == 6
    assert push_resp.json()["skipped"] == 0

    # Push stale update (t0 < t1) for deck-1 and duplicate review_log rev-1 -> both skipped!
    stale_resp = await client.post(
        "/api/v1/sync/push",
        json={
            "mutations": [
                {
                    "entity_type": "deck",
                    "entity_id": "deck-1",
                    "operation": "upsert",
                    "updated_at": t0.isoformat(),
                    "payload": {"id": "deck-1", "name": "Nome Antigo Stale"},
                },
                {
                    "entity_type": "review_log",
                    "entity_id": "rev-1",
                    "operation": "upsert",
                    "updated_at": t2.isoformat(),
                    "payload": {
                        "id": "rev-1",
                        "card_id": "card-1",
                        "deck_id": "deck-1",
                        "rating": 1,
                        "state_before": "review",
                    },
                },
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert stale_resp.status_code == 200
    assert stale_resp.json()["applied"] == 0
    assert stale_resp.json()["skipped"] == 2

    # Pull all and verify deck still has t1 name and review_log still has rating=3
    pull_all = await client.get(
        "/api/v1/sync/pull",
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert pull_all.status_code == 200
    records = pull_all.json()["records"]
    assert len(records) == 6
    deck_rec = next(r for r in records if r["entity_type"] == "deck" and r["entity_id"] == "deck-1")
    assert deck_rec["payload"]["name"] == "Inglês Diário"
    rev_rec = next(
        r for r in records if r["entity_type"] == "review_log" and r["entity_id"] == "rev-1"
    )
    assert rev_rec["payload"]["rating"] == 3

    # Push newer update (t2 > t1) -> wins LWW!
    newer_resp = await client.post(
        "/api/v1/sync/push",
        json={
            "mutations": [
                {
                    "entity_type": "deck",
                    "entity_id": "deck-1",
                    "operation": "upsert",
                    "updated_at": t2.isoformat(),
                    "payload": {"id": "deck-1", "name": "Inglês Avançado"},
                }
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert newer_resp.status_code == 200
    assert newer_resp.json()["applied"] == 1

    # Delta pull since t1 -> returns ONLY deck-1 updated at t2!
    delta = await client.get(
        "/api/v1/sync/pull",
        params={"since": t1.isoformat()},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert delta.status_code == 200
    delta_records = delta.json()["records"]
    assert len(delta_records) == 1
    assert delta_records[0]["entity_id"] == "deck-1"
    assert delta_records[0]["payload"]["name"] == "Inglês Avançado"


@pytest.mark.asyncio
async def test_sync_isolates_records_between_users(
    client: AsyncClient, test_settings: Settings
) -> None:
    t1 = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    secret = test_settings.supabase_jwt_secret.get_secret_value()
    token_user_b = jwt.encode(
        {
            "sub": "99999999-9999-9999-9999-999999999999",
            "aud": "authenticated",
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        secret,
        algorithm="HS256",
    )

    # User A pushes a deck
    await client.post(
        "/api/v1/sync/push",
        json={
            "mutations": [
                {
                    "entity_type": "deck",
                    "entity_id": "deck-user-a",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {"id": "deck-user-a", "name": "Privado A"},
                }
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )

    # User B pulls -> sees zero records from User A
    pull_b = await client.get(
        "/api/v1/sync/pull",
        headers={"Authorization": f"Bearer {token_user_b}"},
    )
    assert pull_b.status_code == 200
    assert pull_b.json()["user_id"] == "99999999-9999-9999-9999-999999999999"
    assert pull_b.json()["records"] == []


def test_supabase_sync_store_forwards_user_jwt_and_normalizes_jsonb() -> None:
    from app.infrastructure.sync.supabase_sync_store import (
        SupabaseSyncStore,
        _normalize_payload,
    )

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    headers = store._headers(access_token="user-jwt-abc", prefer="resolution=merge-duplicates")
    assert headers["apikey"] == "sb_publishable_test"
    assert headers["Authorization"] == "Bearer user-jwt-abc"
    assert headers["Prefer"] == "resolution=merge-duplicates"

    normalized = _normalize_payload(
        {
            "easy_days_json": '{"1": 1.0, "6": 0.5, "7": 0.0}',
            "notes_json": '["nota 1"]',
            "name": "Anki FSRS",
        }
    )
    assert normalized["easy_days_json"] == {"1": 1.0, "6": 0.5, "7": 0.0}
    assert normalized["notes_json"] == ["nota 1"]
    assert normalized["name"] == "Anki FSRS"


@pytest.mark.asyncio
async def test_supabase_sync_store_raises_on_401_pull_and_skips_missing_delete(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from app.domain.exceptions import SyncError
    from app.domain.sync import SyncMutation
    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )

    real_async_client = httpx.AsyncClient

    # 1. Pull receiving HTTP 401 -> raises SyncError (never silently empty)
    def _unauth_transport(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"message": "JWT expired"})

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_unauth_transport)),
    )
    with pytest.raises(SyncError):
        await store.pull("user-1", access_token="expired-jwt")

    # 2. Delete of a local-only row that doesn't exist in Supabase -> cleanly skipped without POST
    methods_called: list[str] = []

    def _delete_transport(request: httpx.Request) -> httpx.Response:
        methods_called.append(request.method)
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_delete_transport)),
    )
    applied, skipped = await store.push(
        "user-1",
        [
            SyncMutation(
                entity_type="deck",
                entity_id="local-only-deck",
                operation="delete",
                updated_at=datetime.now(UTC),
                payload={"id": "local-only-deck"},
            )
        ],
        access_token="valid-jwt",
    )
    assert applied == 0
    assert skipped == 1
    assert methods_called == ["GET"]

    # 3. Push failure (HTTP 500 or constraint 400) -> raises SyncError (never silently skipped!)
    def _failing_post_transport(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(500, json={"message": "temporary database error"})

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_failing_post_transport)),
    )
    with pytest.raises(SyncError):
        await store.push(
            "user-1",
            [
                SyncMutation(
                    entity_type="card",
                    entity_id="card-sibling-1",
                    operation="upsert",
                    updated_at=datetime.now(UTC),
                    payload={
                        "id": "card-sibling-1",
                        "buried_until": datetime.now(UTC).isoformat(),
                    },
                )
            ],
            access_token="valid-jwt",
        )

    # 4. Pull receiving HTTP 500 -> raises SyncError (never silently skips a table)
    def _failing_pull_transport(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "upstream unavailable"})

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_failing_pull_transport)),
    )
    with pytest.raises(SyncError):
        await store.pull("user-1", access_token="valid-jwt")


@pytest.mark.asyncio
async def test_sync_sanitizes_and_roundtrips_note_image_data(client: AsyncClient) -> None:
    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    unsafe_svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 60">'
        '<script>alert(1)</script><rect width="120" height="60" onclick="evil()"/>'
        "</svg>"
    )
    push_resp = await client.post(
        "/api/v1/sync/push",
        json={
            "mutations": [
                {
                    "entity_type": "note",
                    "entity_id": "note-img-1",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "note-img-1",
                        "deck_id": "deck-1",
                        "front": "Lista expansível",
                        "word": "Accordion",
                        "image_data": unsafe_svg,
                    },
                },
                {
                    "entity_type": "note",
                    "entity_id": "note-img-invalid",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "note-img-invalid",
                        "deck_id": "deck-1",
                        "front": "Teste",
                        "word": "Test",
                        "image_data": "javascript:alert(1)",
                    },
                },
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert push_resp.status_code == 200
    assert push_resp.json()["applied"] == 2

    pull_resp = await client.get(
        "/api/v1/sync/pull",
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert pull_resp.status_code == 200
    records = pull_resp.json()["records"]
    img_note = next(r for r in records if r["entity_id"] == "note-img-1")
    image_data = img_note["payload"]["image_data"]
    assert image_data.startswith("data:image/svg+xml;utf8,")
    assert "script" not in image_data.lower()
    assert "onclick" not in image_data.lower()

    invalid_note = next(r for r in records if r["entity_id"] == "note-img-invalid")
    assert invalid_note["payload"]["image_data"] is None
