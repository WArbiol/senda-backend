from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.api.auth import DEV_LOCAL_USER_ID
from app.core.config import Settings
from app.main import create_app


@pytest.mark.asyncio
async def test_health_endpoint_returns_expected_metadata(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["env"] == "development"
    assert body["tts_provider"] == "local_wav"
    assert body["llm_mode"] == "local_demo"
    assert body["sync_store"] == "local_sqlite"


@pytest.mark.asyncio
async def test_cors_allows_flutter_web_localhost_origin(client: AsyncClient) -> None:
    response = await client.options(
        "/api/v1/cards/generate",
        headers={
            "Origin": "http://localhost:54321",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "Authorization,Content-Type",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") in ("*", "http://localhost:54321")


@pytest.mark.asyncio
async def test_auth_dev_local_token_and_optional_header(client: AsyncClient) -> None:
    # With explicit dev-local-token
    resp1 = await client.get(
        "/api/v1/sync/pull",
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp1.status_code == 200
    assert resp1.json()["user_id"] == DEV_LOCAL_USER_ID

    # Without header in development mode
    resp2 = await client.get("/api/v1/sync/pull")
    assert resp2.status_code == 200
    assert resp2.json()["user_id"] == DEV_LOCAL_USER_ID


@pytest.mark.asyncio
async def test_auth_production_requires_valid_jwt(tmp_path: Path) -> None:
    secret = "super-secret-test-key-with-at-least-32-chars"
    prod_settings = Settings(
        app_env="production",
        data_dir=str(tmp_path / "data"),
        supabase_jwt_secret=secret,
        gemini_api_key="",
        google_tts_api_key="",
        supabase_url="",
        supabase_service_role_key="",
    )
    app = create_app(settings_override=prod_settings)
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        # Missing header -> 401
        no_auth = await ac.get("/api/v1/sync/pull")
        assert no_auth.status_code == 401

        # Dev token rejected in production -> 401
        dev_auth = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert dev_auth.status_code == 401

        # Valid HS256 Supabase-style JWT -> 200 with exact sub
        user_uuid = "11111111-2222-3333-4444-555555555555"
        token = jwt.encode(
            {
                "sub": user_uuid,
                "aud": "authenticated",
                "exp": datetime.now(UTC) + timedelta(hours=1),
            },
            secret,
            algorithm="HS256",
        )
        ok_resp = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert ok_resp.status_code == 200
        assert ok_resp.json()["user_id"] == user_uuid


def test_supabase_sync_activates_with_publishable_key_only(tmp_path: Path) -> None:
    settings = Settings(
        app_env="production",
        data_dir=str(tmp_path / "data"),
        supabase_url="https://example.supabase.co",
        supabase_anon_key="sb_publishable_demo_key_123456",
        supabase_service_role_key="",
        gemini_api_key="",
        google_tts_api_key="",
    )
    assert settings.is_supabase_configured is True
    assert settings.is_supabase_service_role_configured is False
    assert settings.sync_store_name == "supabase"
    app = create_app(settings_override=settings)
    assert app.state.container.sync_store.store_name == "supabase"
