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


@pytest.mark.asyncio
async def test_auth_production_verifies_real_es256_jwks_and_rejects_expired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()
    supabase_url = "https://qozqdvytejmxfcfnsyon.supabase.co"

    prod_settings = Settings(
        app_env="production",
        data_dir=str(tmp_path / "data"),
        supabase_url=supabase_url,
        supabase_anon_key="",
        supabase_jwt_secret="",
        supabase_service_role_key="",
        gemini_api_key="",
        google_tts_api_key="",
    )

    class _FakeJwksClient:
        def get_signing_key_from_jwt(self, _token: str) -> SimpleNamespace:
            return SimpleNamespace(key=public_key)

    monkeypatch.setattr("app.api.auth._get_jwks_client", lambda _url: _FakeJwksClient())

    app = create_app(settings_override=prod_settings)
    transport = ASGITransport(app=app)

    user_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    valid_es256 = jwt.encode(
        {
            "sub": user_uuid,
            "aud": "authenticated",
            "iss": f"{supabase_url}/auth/v1",
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        private_key,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )
    expired_es256 = jwt.encode(
        {
            "sub": user_uuid,
            "aud": "authenticated",
            "iss": f"{supabase_url}/auth/v1",
            "exp": datetime.now(UTC) - timedelta(minutes=5),
        },
        private_key,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )

    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        ok = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": f"Bearer {valid_es256}"},
        )
        assert ok.status_code == 200
        assert ok.json()["user_id"] == user_uuid

        exp = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": f"Bearer {expired_es256}"},
        )
        assert exp.status_code == 401


@pytest.mark.asyncio
async def test_auth_falls_back_to_supabase_user_endpoint_when_jwks_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prod_settings = Settings(
        app_env="production",
        data_dir=str(tmp_path / "data"),
        supabase_url="https://example.supabase.co",
        supabase_anon_key="sb_publishable_demo_key",
        supabase_jwt_secret="",
        supabase_service_role_key="",
        gemini_api_key="",
        google_tts_api_key="",
    )

    def _broken_jwks(_url: str) -> object:
        raise OSError("temporary jwks dns hiccup")

    async def _fake_verify_api(_token: str, _settings: Settings) -> str | None:
        return "22222222-3333-4444-5555-666666666666"

    monkeypatch.setattr("app.api.auth._get_jwks_client", _broken_jwks)
    monkeypatch.setattr("app.api.auth._verify_via_supabase_auth_api", _fake_verify_api)

    # Use local_sqlite sync store by clearing supabase_anon_key only for sync_store after init
    app = create_app(settings_override=prod_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        resp = await ac.post(
            "/api/v1/cards/generate",
            json={"text": "stubble"},
            headers={"Authorization": "Bearer some.es256.jwt"},
        )
        assert resp.status_code == 200


@pytest.mark.asyncio
async def test_settings_default_production_fail_closed_and_empty_cors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("CORS_ORIGINS", raising=False)

    default_settings = Settings(_env_file=None, data_dir=str(tmp_path / "data"))
    assert default_settings.app_env == "production"
    assert default_settings.cors_origins_list == []

    wildcard_prod = Settings(
        _env_file=None,
        app_env="production",
        cors_origins="*",
        data_dir=str(tmp_path / "data"),
    )
    assert wildcard_prod.cors_origins_list == []

    app = create_app(settings_override=default_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        no_header = await ac.get("/api/v1/sync/pull")
        assert no_header.status_code == 401

        dev_token = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert dev_token.status_code == 401


@pytest.mark.asyncio
async def test_expired_and_invalid_sig_es256_jwt_skip_supabase_auth_api_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from cryptography.hazmat.primitives.asymmetric import ec

    private_key = ec.generate_private_key(ec.SECP256R1())
    other_private_key = ec.generate_private_key(ec.SECP256R1())
    public_key = private_key.public_key()
    supabase_url = "https://qozqdvytejmxfcfnsyon.supabase.co"

    prod_settings = Settings(
        _env_file=None,
        app_env="production",
        data_dir=str(tmp_path / "data"),
        supabase_url=supabase_url,
        supabase_anon_key="sb_publishable_demo_key",
        supabase_jwt_secret="",
        supabase_service_role_key="",
        gemini_api_key="",
        google_tts_api_key="",
    )

    class _FakeJwksClient:
        def get_signing_key_from_jwt(self, _token: str) -> SimpleNamespace:
            return SimpleNamespace(key=public_key)

    mock_verify_api = AsyncMock(return_value="should-never-be-called")
    monkeypatch.setattr("app.api.auth._get_jwks_client", lambda _url: _FakeJwksClient())
    monkeypatch.setattr("app.api.auth._verify_via_supabase_auth_api", mock_verify_api)

    app = create_app(settings_override=prod_settings)
    transport = ASGITransport(app=app)

    user_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    expired_es256 = jwt.encode(
        {
            "sub": user_uuid,
            "aud": "authenticated",
            "iss": f"{supabase_url}/auth/v1",
            "exp": datetime.now(UTC) - timedelta(minutes=5),
        },
        private_key,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )
    bad_sig_es256 = jwt.encode(
        {
            "sub": user_uuid,
            "aud": "authenticated",
            "iss": f"{supabase_url}/auth/v1",
            "exp": datetime.now(UTC) + timedelta(hours=1),
        },
        other_private_key,
        algorithm="ES256",
        headers={"kid": "test-es256-kid"},
    )

    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        r_exp = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": f"Bearer {expired_es256}"},
        )
        assert r_exp.status_code == 401
        assert mock_verify_api.await_count == 0

        r_sig = await ac.get(
            "/api/v1/sync/pull",
            headers={"Authorization": f"Bearer {bad_sig_es256}"},
        )
        assert r_sig.status_code == 401
        assert mock_verify_api.await_count == 0
