from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings
from app.main import create_app


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        app_env="development",
        data_dir=str(tmp_path / "data"),
        public_base_url="http://testserver",
        tts_provider="local_wav",
        gemini_api_key="",
        google_tts_api_key="",
        google_tts_access_token="",
        supabase_url="",
        supabase_service_role_key="",
        supabase_jwt_secret="test-jwt-secret-for-unit-tests-only-32bytes",
    )


@pytest.fixture
async def client(test_settings: Settings) -> AsyncIterator[AsyncClient]:
    app = create_app(settings_override=test_settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        yield ac
