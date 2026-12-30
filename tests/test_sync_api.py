from datetime import UTC, datetime, timedelta
from pathlib import Path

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


@pytest.mark.asyncio
async def test_supabase_sync_store_batches_50_mutations_and_keeps_keys_homogeneous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    import httpx

    from app.domain.sync import SyncMutation
    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    requests_seen: list[tuple[str, str, object]] = []
    real_async_client = httpx.AsyncClient

    def _transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        requests_seen.append((request.method, str(request.url), body))
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(201, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_transport)),
    )

    now = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    mutations = [
        SyncMutation(
            entity_type="card",
            entity_id=f"card-{i}",
            operation="upsert",
            updated_at=now,
            payload={
                "id": f"card-{i}",
                "note_id": "note-1",
                "deck_id": "deck-1",
                "state": "new",
            },
        )
        for i in range(50)
    ]

    applied, skipped, results = await store.push_detailed(
        "user-1", mutations, access_token="valid-jwt"
    )
    assert applied == 50
    assert skipped == 0
    assert len(results) == 50
    assert all(r.status == "applied" for r in results)
    # Batching: <= 2 HTTP calls for a single table (1 GET + 1 POST), never 100 calls
    assert len(requests_seen) <= 2

    # Heterogeneous keys across notes must be split per exact key signature (avoiding PGRST102)
    requests_seen.clear()
    note_mutations = [
        SyncMutation(
            entity_type="note",
            entity_id="note-no-img",
            operation="upsert",
            updated_at=now,
            payload={"id": "note-no-img", "deck_id": "deck-1", "front": "A", "word": "a"},
        ),
        SyncMutation(
            entity_type="note",
            entity_id="note-with-img",
            operation="upsert",
            updated_at=now,
            payload={
                "id": "note-with-img",
                "deck_id": "deck-1",
                "front": "B",
                "word": "b",
                "image_data": "data:image/png;base64,AAAA",
            },
        ),
    ]
    applied_notes, _, _ = await store.push_detailed(
        "user-1", note_mutations, access_token="valid-jwt"
    )
    assert applied_notes == 2
    post_bodies = [body for method, _url, body in requests_seen if method == "POST"]
    assert len(post_bodies) == 2
    for batch in post_bodies:
        assert isinstance(batch, list)
        key_sets = {frozenset(row.keys()) for row in batch}
        assert len(key_sets) == 1


@pytest.mark.asyncio
async def test_supabase_sync_store_separates_partial_upserts_and_deletes_to_patch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    import httpx

    from app.domain.sync import SyncMutation
    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    methods_seen: list[tuple[str, str, object]] = []
    real_async_client = httpx.AsyncClient
    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    t2 = t1 + timedelta(seconds=10)

    def _transport(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        methods_seen.append((request.method, str(request.url), body))
        if request.method == "GET":
            return httpx.Response(
                200,
                json=[
                    {"id": "note-existing", "updated_at": t1.isoformat()},
                    {"id": "deck-to-del", "updated_at": t1.isoformat()},
                ],
            )
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_transport)),
    )

    mutations = [
        # Partial upsert on existing note (omits deck_id/front/word) -> must use PATCH, not POST
        SyncMutation(
            entity_type="note",
            entity_id="note-existing",
            operation="upsert",
            updated_at=t2,
            payload={"id": "note-existing", "tags_json": ["leech"]},
        ),
        SyncMutation(
            entity_type="deck",
            entity_id="deck-to-del",
            operation="delete",
            updated_at=t2,
            payload={"id": "deck-to-del"},
        ),
    ]
    applied, skipped, _ = await store.push_detailed(
        "user-1", mutations, access_token="valid-jwt"
    )
    assert applied == 2
    assert skipped == 0
    assert not any(m == "POST" for m, _, _ in methods_seen)
    patch_calls = [(u, b) for m, u, b in methods_seen if m == "PATCH"]
    assert len(patch_calls) == 2


@pytest.mark.asyncio
async def test_supabase_bulk_insert_tables_respects_1_5mb_byte_cap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    post_payload_sizes: list[int] = []
    real_async_client = httpx.AsyncClient

    def _transport(request: httpx.Request) -> httpx.Response:
        post_payload_sizes.append(len(request.content))
        return httpx.Response(201, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_transport)),
    )

    # 4 rows x 500 KB = ~2 MB total (> 1.5 MB limit) -> must split into multiple POSTs <= 1.5 MB
    big_img = "data:image/png;base64," + ("A" * 500_000)
    rows = [
        {"id": f"note-{i}", "deck_id": "d1", "front": "f", "word": "w", "image_data": big_img}
        for i in range(4)
    ]
    counts = await store.bulk_insert_tables(
        "user-1", [("notes", rows)], access_token="valid-jwt", chunk_size=200
    )
    assert counts["notes"] == 4
    assert len(post_payload_sizes) >= 2
    assert all(size <= 1_500_000 for size in post_payload_sizes)


@pytest.mark.asyncio
async def test_supabase_push_detailed_isolates_4xx_item_without_blocking_valid_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import json

    import httpx

    from app.domain.exceptions import SyncError
    from app.domain.sync import SyncMutation
    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    real_async_client = httpx.AsyncClient
    now = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)

    def _poison_transport(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json=[])
        body = json.loads(request.content.decode("utf-8"))
        # Batch POST has multiple items -> fails 400 due to poisoned item
        if isinstance(body, list):
            if len(body) > 1:
                return httpx.Response(400, json={"message": "constraint violation"})
            row = body[0]
        else:
            row = body
        if row.get("id") == "deck-bad":
            return httpx.Response(400, json={"message": "invalid constraint"})
        return httpx.Response(201, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_poison_transport)),
    )

    mutations = [
        SyncMutation(
            entity_type="deck",
            entity_id="deck-good-1",
            operation="upsert",
            updated_at=now,
            payload={"id": "deck-good-1", "name": "Good 1", "target_lang": "auto"},
        ),
        SyncMutation(
            entity_type="deck",
            entity_id="deck-bad",
            operation="upsert",
            updated_at=now,
            payload={"id": "deck-bad", "name": "Bad"},
        ),
        SyncMutation(
            entity_type="deck",
            entity_id="deck-good-2",
            operation="upsert",
            updated_at=now,
            payload={"id": "deck-good-2", "name": "Good 2", "target_lang": "fr"},
        ),
    ]
    applied, skipped, results = await store.push_detailed(
        "user-1", mutations, access_token="valid-jwt"
    )
    assert applied == 2
    assert skipped == 0
    rejected = [r for r in results if r.status == "rejected"]
    assert len(rejected) == 1
    assert rejected[0].entity_id == "deck-bad"
    assert rejected[0].http_status == 400

    # Preserves f32fbb4 hardening: 401/403/5xx STILL raises SyncError
    for fatal_code in (401, 403, 500):
        def _fatal_transport(request: httpx.Request, code: int = fatal_code) -> httpx.Response:
            if request.method == "GET":
                return httpx.Response(200, json=[])
            return httpx.Response(code, json={"message": "fatal"})

        monkeypatch.setattr(
            "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
            lambda **_kw: real_async_client(transport=httpx.MockTransport(_fatal_transport)),
        )
        with pytest.raises(SyncError):
            await store.push_detailed("user-1", mutations[:1], access_token="jwt")


@pytest.mark.asyncio
async def test_sync_accepts_auto_and_french_deck_languages(client: AsyncClient) -> None:
    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    resp = await client.post(
        "/api/v1/sync/push",
        json={
            "mutations": [
                {
                    "entity_type": "deck",
                    "entity_id": "deck-auto",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "deck-auto",
                        "name": "Multilíngue",
                        "source_lang": "pt",
                        "target_lang": "auto",
                    },
                },
                {
                    "entity_type": "deck",
                    "entity_id": "deck-fr",
                    "operation": "upsert",
                    "updated_at": t1.isoformat(),
                    "payload": {
                        "id": "deck-fr",
                        "name": "Français",
                        "source_lang": "fr",
                        "target_lang": "fr",
                    },
                },
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["applied"] == 2
    assert body["rejected"] == 0
    assert len(body["results"]) == 2


@pytest.mark.asyncio
async def test_sync_same_second_lww_and_server_cursor_under_negative_clock_skew(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import httpx

    from app.application.use_cases.sync_data import SyncDataUseCase
    from app.domain.sync import SyncMutation
    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    uc = SyncDataUseCase(store)
    real_async_client = httpx.AsyncClient

    # Simulate client with -120s clock skew pushing record at updated_at=10:00:00
    # whose Postgres server_updated_at is 10:06:00 (after since=10:05:00)
    since = datetime(2026, 6, 1, 10, 5, 0, tzinfo=UTC)
    client_updated = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    server_updated = datetime(2026, 6, 1, 10, 6, 0, tzinfo=UTC)
    captured_params: list[dict[str, str]] = []

    def _skew_pull_transport(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        if request.url.path.endswith("/decks"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "deck-skew",
                        "name": "Clock Skew Deck",
                        "updated_at": client_updated.isoformat(),
                        "server_updated_at": server_updated.isoformat(),
                    }
                ],
            )
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_skew_pull_transport)),
    )

    pull_res = await uc.pull("user-1", since=since, access_token="valid-jwt")
    # Must query server_updated_at (not updated_at) so delayed/skewed inserts are never missed
    assert any("server_updated_at" in p for p in captured_params)
    assert all(p.get("order") == "server_updated_at.asc,id.asc" for p in captured_params)
    assert len(pull_res.records) == 1
    assert pull_res.server_time == server_updated

    # Empty pull: server_time = pull_started_at - 2s, clamped >= since
    def _empty_pull_transport(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_empty_pull_transport)),
    )
    before_empty = datetime.now(UTC)
    empty_res = await uc.pull("user-1", since=None, access_token="valid-jwt")
    assert empty_res.server_time <= before_empty - timedelta(seconds=1.5)

    # Clamped >= since when since is within the last 2 seconds
    recent_since = datetime.now(UTC)
    clamped_res = await uc.pull("user-1", since=recent_since, access_token="valid-jwt")
    assert clamped_res.server_time >= recent_since

    # Same-second 1ms monotonic LWW in SupabaseSyncStore
    t_base = datetime(2026, 6, 1, 10, 0, 0, 100000, tzinfo=UTC)
    t_plus_1ms = t_base + timedelta(milliseconds=1)

    def _same_sec_transport(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200, json=[{"id": "card-1", "updated_at": t_base.isoformat()}]
            )
        return httpx.Response(201, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_same_sec_transport)),
    )
    applied, skipped, _ = await store.push_detailed(
        "user-1",
        [
            SyncMutation(
                entity_type="card",
                entity_id="card-1",
                operation="upsert",
                updated_at=t_plus_1ms,
                payload={"id": "card-1", "note_id": "n1", "deck_id": "d1", "state": "new"},
            )
        ],
        access_token="valid-jwt",
    )
    assert applied == 1
    assert skipped == 0


@pytest.mark.asyncio
async def test_review_log_soft_delete_sqlite_and_supabase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import httpx

    from app.domain.sync import SyncMutation
    from app.infrastructure.sync.sqlite_sync_store import LocalSqliteSyncStore
    from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

    t1 = datetime(2026, 6, 1, 10, 0, 0, tzinfo=UTC)
    t2 = t1 + timedelta(milliseconds=1)

    # 1. LocalSqliteSyncStore: push review_log then soft-delete it -> pull returns deleted_at
    sqlite_store = LocalSqliteSyncStore(tmp_path / "sync.db")
    await sqlite_store.push(
        "user-1",
        [
            SyncMutation(
                entity_type="review_log",
                entity_id="rev-undo-1",
                operation="upsert",
                updated_at=t1,
                payload={"id": "rev-undo-1", "card_id": "c1", "deck_id": "d1", "rating": 3},
            )
        ],
    )
    del_applied, del_skipped = await sqlite_store.push(
        "user-1",
        [
            SyncMutation(
                entity_type="review_log",
                entity_id="rev-undo-1",
                operation="delete",
                updated_at=t2,
                deleted_at=t2,
                payload={"id": "rev-undo-1"},
            )
        ],
    )
    assert del_applied == 1
    assert del_skipped == 0

    pulled = await sqlite_store.pull("user-1", since=t1)
    assert len(pulled) == 1
    assert pulled[0].entity_id == "rev-undo-1"
    assert pulled[0].deleted_at is not None

    # 2. SupabaseSyncStore: review_log delete sends PATCH and pull forwards deleted_at
    sb_store = SupabaseSyncStore(
        supabase_url="https://demo.supabase.co",
        api_key="sb_publishable_test",
    )
    methods: list[str] = []
    real_async_client = httpx.AsyncClient

    def _sb_transport(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        if request.method == "GET":
            if "id=in." in str(request.url):
                return httpx.Response(
                    200, json=[{"id": "rev-undo-1", "updated_at": t1.isoformat()}]
                )
            if request.url.path.endswith("/review_logs"):
                return httpx.Response(
                    200,
                    json=[
                        {
                            "id": "rev-undo-1",
                            "updated_at": t2.isoformat(),
                            "server_updated_at": t2.isoformat(),
                            "deleted_at": t2.isoformat(),
                        }
                    ],
                )
            return httpx.Response(200, json=[])
        return httpx.Response(200, json=[])

    monkeypatch.setattr(
        "app.infrastructure.sync.supabase_sync_store.httpx.AsyncClient",
        lambda **_kw: real_async_client(transport=httpx.MockTransport(_sb_transport)),
    )
    sb_applied, sb_skipped, _ = await sb_store.push_detailed(
        "user-1",
        [
            SyncMutation(
                entity_type="review_log",
                entity_id="rev-undo-1",
                operation="delete",
                updated_at=t2,
                deleted_at=t2,
                payload={"id": "rev-undo-1"},
            )
        ],
        access_token="valid-jwt",
    )
    assert sb_applied == 1
    assert sb_skipped == 0
    assert "PATCH" in methods

    sb_pulled = await sb_store.pull("user-1", access_token="valid-jwt")
    rev = next(r for r in sb_pulled if r.entity_id == "rev-undo-1")
    assert rev.deleted_at is not None


def test_supabase_migrations_008_to_011_contracts() -> None:
    from pathlib import Path

    migrations_dir = Path(__file__).resolve().parents[1] / "supabase" / "migrations"
    m008 = sorted(migrations_dir.glob("008_*.sql"))
    m009 = sorted(migrations_dir.glob("009_*.sql"))
    m010 = sorted(migrations_dir.glob("010_*.sql"))
    m011 = sorted(migrations_dir.glob("011_*.sql"))
    assert len(m008) == 1, "Missing 008_*.sql migration"
    assert len(m009) == 1, "Missing 009_*.sql migration"
    assert len(m010) == 1, "Missing 010_*.sql migration"
    assert len(m011) == 1, "Missing 011_*.sql migration"

    sql_008 = m008[0].read_text(encoding="utf-8")
    for col in ("default_direction", "audio_first", "type_answer"):
        assert col in sql_008

    sql_009 = m009[0].read_text(encoding="utf-8")
    assert "decks_source_lang_check" in sql_009
    assert "decks_target_lang_check" in sql_009
    for lang in ("'auto'", "'general'", "'fr'", "'ja'", "'zh'", "'ar'"):
        assert lang in sql_009

    sql_010 = m010[0].read_text(encoding="utf-8")
    assert "REVOKE UPDATE ON public.users" in sql_010
    assert "trg_users_protect_privileged_columns" in sql_010
    assert "42501" in sql_010
    for policy in (
        "own_decks",
        "own_notes",
        "own_note_examples",
        "own_cards",
        "own_review_logs_insert",
    ):
        assert policy in sql_010
    assert "authenticated_read_audio_assets" in sql_010

    sql_011 = m011[0].read_text(encoding="utf-8")
    assert "server_updated_at" in sql_011
    assert "touch_server_updated_at" in sql_011
    assert "review_logs" in sql_011
    assert "deleted_at" in sql_011
    assert "own_review_logs_soft_delete" in sql_011
    assert "trg_review_logs_immutable_fields" in sql_011
