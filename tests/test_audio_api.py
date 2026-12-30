import base64
import struct
from pathlib import Path

import httpx
import numpy as np
import pytest
from httpx import ASGITransport, AsyncClient

from app.application.use_cases.synthesize_audio import SynthesizeAudioUseCase
from app.core.config import DEFAULT_FALLBACK_MODELS, Settings
from app.domain.exceptions import UnsupportedTTSLanguageError
from app.domain.languages import KOKORO_ACTIVE_VOICES, resolve_kokoro_voice
from app.infrastructure.tts.audio_storage import LocalDiskAudioStorage, SupabaseAudioStorage
from app.infrastructure.tts.google_chirp3_tts import GoogleChirp3TTSProvider
from app.infrastructure.tts.kokoro_tts import (
    KokoroTTSProvider,
    clear_kokoro_singleton_cache,
    encode_pcm_to_mp3,
)
from app.main import create_app


@pytest.mark.asyncio
async def test_audio_synthesize_and_hash_cache_hit(client: AsyncClient) -> None:
    payload = {
        "text": "He had two days of stubble.",
        "language_code": "en-US",
        "voice_name": "en-US-Chirp3-HD-Charon",
    }
    first = await client.post(
        "/api/v1/audio/synthesize",
        json=payload,
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert first.status_code == 200
    body1 = first.json()
    assert len(body1["audio_hash"]) == 64
    assert body1["cached"] is False
    assert body1["mime_type"] == "audio/wav"
    assert body1["provider"] == "local_wav"
    assert body1["size_bytes"] > 44
    assert body1["audio_url"].endswith(f"/api/v1/audio/{body1['audio_hash']}")

    # Second call with extra whitespace -> same normalized SHA-256 hash & cache hit!
    second = await client.post(
        "/api/v1/audio/synthesize",
        json={
            "text": "  He had two   days of stubble. ",
            "language_code": "en-US",
            "voice_name": "en-US-Chirp3-HD-Charon",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert second.status_code == 200
    body2 = second.json()
    assert body2["audio_hash"] == body1["audio_hash"]
    assert body2["cached"] is True

    # Fetch actual audio bytes and validate valid 16-bit PCM RIFF WAV header
    audio_resp = await client.get(f"/api/v1/audio/{body1['audio_hash']}")
    assert audio_resp.status_code == 200
    assert audio_resp.headers["content-type"].startswith("audio/wav")
    raw = audio_resp.content
    assert raw[:4] == b"RIFF"
    assert raw[8:12] == b"WAVE"
    assert raw[12:16] == b"fmt "
    audio_format, num_channels, sample_rate, _, _, bits_per_sample = struct.unpack(
        "<HHIIHH", raw[20:36]
    )
    assert audio_format == 1  # PCM
    assert num_channels == 1
    assert sample_rate >= 16000
    assert bits_per_sample == 16


@pytest.mark.asyncio
async def test_audio_get_missing_returns_404(client: AsyncClient) -> None:
    resp = await client.get("/api/v1/audio/" + ("a" * 64))
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_audio_synthesize_batch_deduplicates_items(client: AsyncClient) -> None:
    resp = await client.post(
        "/api/v1/audio/synthesize-batch",
        json={
            "items": [
                {
                    "text": "Hay dos vacantes abiertas.",
                    "language_code": "es-ES",
                    "voice_name": "es-ES-Chirp3-HD-Aoede",
                },
                {
                    "text": "Hay dos vacantes abiertas.",
                    "language_code": "es-ES",
                    "voice_name": "es-ES-Chirp3-HD-Aoede",
                },
                {
                    "text": "Activa los subtítulos en español.",
                    "language_code": "es-ES",
                    "voice_name": "es-ES-Chirp3-HD-Aoede",
                },
            ]
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 3
    assert items[0]["audio_hash"] == items[1]["audio_hash"]
    assert items[0]["cached"] is False
    assert items[1]["cached"] is True
    assert items[2]["audio_hash"] != items[0]["audio_hash"]


@pytest.mark.asyncio
async def test_google_chirp3_tts_provider_sends_expected_rest_payload() -> None:
    captured: dict[str, object] = {}
    fake_mp3_bytes = b"ID3FAKECHIRP3MP3DATA"

    async def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["json"] = request.read().decode("utf-8")
        return httpx.Response(
            200,
            json={"audioContent": base64.b64encode(fake_mp3_bytes).decode("ascii")},
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        provider = GoogleChirp3TTSProvider(
            api_key="dummy-tts-key",
            http_client=http_client,
        )
        result = await provider.synthesize(
            text="Consúltalo con la almohada.",
            language_code="es-ES",
            voice_name="es-ES-Chirp3-HD-Aoede",
        )

    assert result.audio_bytes == fake_mp3_bytes
    assert result.mime_type == "audio/mpeg"
    assert result.provider == "google_chirp3"
    assert "text:synthesize" in str(captured["url"])
    assert '"es-ES-Chirp3-HD-Aoede"' in str(captured["json"])
    assert '"MP3"' in str(captured["json"])


@pytest.mark.asyncio
async def test_audio_synthesize_resolves_multilanguage_chirp3_voices(client: AsyncClient) -> None:
    fr_resp = await client.post(
        "/api/v1/audio/synthesize",
        json={"text": "Bonjour tout le monde.", "language_code": "fr-FR"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert fr_resp.status_code == 200
    assert fr_resp.json()["voice_name"] == "fr-FR-Chirp3-HD-Aoede"

    ja_resp = await client.post(
        "/api/v1/audio/synthesize",
        json={"text": "ありがとうございます。", "language_code": "ja-JP"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert ja_resp.status_code == 200
    assert ja_resp.json()["voice_name"] == "ja-JP-Chirp3-HD-Aoede"


def test_kokoro_voice_resolution_all_5_languages_female_and_male() -> None:
    expected = {
        "en": ("en-US", "en-us", "af_heart", "am_michael"),
        "en-US": ("en-US", "en-us", "af_heart", "am_michael"),
        "es": ("es-ES", "es", "ef_dora", "em_alex"),
        "es-ES": ("es-ES", "es", "ef_dora", "em_alex"),
        "pt": ("pt-BR", "pt-br", "pf_dora", "pm_alex"),
        "pt-BR": ("pt-BR", "pt-br", "pf_dora", "pm_alex"),
        "fr": ("fr-FR", "fr-fr", "ff_siwis", "ff_siwis"),
        "it": ("it-IT", "it", "if_sara", "im_nicola"),
    }
    for code, (bcp47, kokoro_lang, female_voice, male_voice) in expected.items():
        assert resolve_kokoro_voice(code, gender="female") == (bcp47, kokoro_lang, female_voice)
        assert resolve_kokoro_voice(code, gender="male") == (bcp47, kokoro_lang, male_voice)

    # Legacy Chirp3 voice names from older cards are ignored in favor of requested gender
    assert resolve_kokoro_voice(
        "en-US", gender="female", voice_name="en-US-Chirp3-HD-Charon"
    ) == ("en-US", "en-us", "af_heart")

    # Explicit valid Kokoro voice is honored
    assert resolve_kokoro_voice("en-US", gender="female", voice_name="am_michael") == (
        "en-US",
        "en-us",
        "am_michael",
    )

    assert len(KOKORO_ACTIVE_VOICES) == 9

    # Languages outside the 5 native Kokoro languages raise UnsupportedTTSLanguageError
    for unsupported in ("de", "ja", "ko", "zh", "ru", "nl", "ar", "general"):
        with pytest.raises(UnsupportedTTSLanguageError):
            resolve_kokoro_voice(unsupported)


@pytest.mark.asyncio
async def test_kokoro_tts_provider_lazy_singleton_and_mp3_output(tmp_path: Path) -> None:
    clear_kokoro_singleton_cache()
    load_calls = 0
    synth_calls: list[tuple[str, str, str]] = []

    class _FakeKokoroEngine:
        def create(
            self,
            text: str,
            *,
            voice: str,
            speed: float = 1.0,
            lang: str = "en-us",
        ) -> tuple[np.ndarray, int]:
            synth_calls.append((text, voice, lang))
            return np.zeros(2400, dtype=np.float32), 24000

    def _factory(_model_path: str, _voices_path: str) -> _FakeKokoroEngine:
        nonlocal load_calls
        load_calls += 1
        return _FakeKokoroEngine()

    def _fake_encoder(samples: np.ndarray, sample_rate: int, bitrate: str) -> bytes:
        assert sample_rate == 24000
        assert bitrate == "96k"
        assert len(samples) == 2400
        return b"ID3FAKEKOKOROMP3"

    provider = KokoroTTSProvider(
        model_path=tmp_path / "kokoro.onnx",
        voices_path=tmp_path / "voices.bin",
        engine_factory=_factory,
        mp3_encoder=_fake_encoder,
    )
    # Lazy: constructor must NOT load ONNX engine
    assert load_calls == 0

    first = await provider.synthesize("Clutching", "en-US", "af_heart")
    second = await provider.synthesize("Bonjour", "fr-FR", "ff_siwis")

    assert load_calls == 1
    assert first.mime_type == "audio/mpeg"
    assert first.provider == "kokoro_82m"
    assert first.audio_bytes == b"ID3FAKEKOKOROMP3"
    assert second.provider == "kokoro_82m"
    assert synth_calls == [
        ("Clutching", "af_heart", "en-us"),
        ("Bonjour", "ff_siwis", "fr-fr"),
    ]
    clear_kokoro_singleton_cache()


@pytest.mark.asyncio
async def test_kokoro_api_female_male_cache_and_unsupported_language(tmp_path: Path) -> None:
    clear_kokoro_singleton_cache()
    calls: list[tuple[str, str, str]] = []

    class _FakeKokoroEngine:
        def create(
            self,
            text: str,
            *,
            voice: str,
            speed: float = 1.0,
            lang: str = "en-us",
        ) -> tuple[np.ndarray, int]:
            calls.append((text, voice, lang))
            return np.zeros(1200, dtype=np.float32), 24000

    settings = Settings(
        app_env="development",
        data_dir=str(tmp_path / "data"),
        public_base_url="http://testserver",
        tts_provider="local_wav",
        gemini_api_key="",
        google_tts_api_key="",
        supabase_url="",
        supabase_service_role_key="",
    )
    app = create_app(settings_override=settings)
    kokoro = KokoroTTSProvider(
        model_path=tmp_path / "kokoro-api.onnx",
        voices_path=tmp_path / "voices-api.bin",
        engine_factory=lambda _m, _v: _FakeKokoroEngine(),
        mp3_encoder=lambda _s, _sr, _b: b"ID3KOKOROMP3BYTES",
    )
    storage = LocalDiskAudioStorage(settings.audio_cache_dir)
    app.state.container.tts_provider = kokoro
    app.state.container.synthesize_audio_uc = SynthesizeAudioUseCase(
        provider=kokoro,
        storage=storage,
        public_base_url=settings.public_base_url,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        # 1. Default female voice for en-US
        r1 = await ac.post(
            "/api/v1/audio/synthesize",
            json={"text": "Clutching her bag.", "language_code": "en-US"},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert r1.status_code == 200
        b1 = r1.json()
        assert b1["provider"] == "kokoro_82m"
        assert b1["voice_name"] == "af_heart"
        assert b1["language_code"] == "en-US"
        assert b1["mime_type"] == "audio/mpeg"
        assert b1["cached"] is False

        # 2. Calling with short code "en" hits the EXACT same SHA-256 cache entry
        r2 = await ac.post(
            "/api/v1/audio/synthesize",
            json={"text": "Clutching her bag.", "language_code": "en"},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert r2.status_code == 200
        b2 = r2.json()
        assert b2["audio_hash"] == b1["audio_hash"]
        assert b2["cached"] is True

        # 3. Male voice produces distinct hash & voice
        r3 = await ac.post(
            "/api/v1/audio/synthesize",
            json={
                "text": "Clutching her bag.",
                "language_code": "en-US",
                "voice_gender": "male",
            },
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["voice_name"] == "am_michael"
        assert b3["audio_hash"] != b1["audio_hash"]
        assert b3["cached"] is False

        # 4. French male falls back to ff_siwis
        r_fr = await ac.post(
            "/api/v1/audio/synthesize",
            json={"text": "Bonjour.", "language_code": "fr", "voice_gender": "male"},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert r_fr.status_code == 200
        assert r_fr.json()["voice_name"] == "ff_siwis"

        # 5. Unsupported language returns HTTP 400
        r_de = await ac.post(
            "/api/v1/audio/synthesize",
            json={"text": "Guten Tag.", "language_code": "de-DE"},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert r_de.status_code == 400

    assert len(calls) == 3
    clear_kokoro_singleton_cache()


@pytest.mark.asyncio
async def test_audio_hardening_limits_text_300_and_batch_6(client: AsyncClient) -> None:
    too_long = await client.post(
        "/api/v1/audio/synthesize",
        json={"text": "a" * 301, "language_code": "en-US"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert too_long.status_code == 422

    exact_300 = await client.post(
        "/api/v1/audio/synthesize",
        json={"text": "a" * 300, "language_code": "en-US"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert exact_300.status_code == 200

    too_many = await client.post(
        "/api/v1/audio/synthesize-batch",
        json={"items": [{"text": f"Sentence {i}", "language_code": "en-US"} for i in range(7)]},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert too_many.status_code == 422

    exact_6 = await client.post(
        "/api/v1/audio/synthesize-batch",
        json={"items": [{"text": f"Sentence {i}", "language_code": "en-US"} for i in range(6)]},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert exact_6.status_code == 200
    assert len(exact_6.json()["items"]) == 6


@pytest.mark.asyncio
async def test_audio_rate_limit_returns_429_with_retry_after(tmp_path: Path) -> None:
    settings = Settings(
        app_env="development",
        data_dir=str(tmp_path / "data"),
        public_base_url="http://testserver",
        tts_provider="local_wav",
        audio_rate_limit_per_minute=3,
        gemini_api_key="",
        google_tts_api_key="",
        supabase_url="",
        supabase_service_role_key="",
    )
    app = create_app(settings_override=settings)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
        for i in range(3):
            ok = await ac.post(
                "/api/v1/audio/synthesize",
                json={"text": f"Hello {i}", "language_code": "en-US"},
                headers={"Authorization": "Bearer dev-local-token"},
            )
            assert ok.status_code == 200

        blocked = await ac.post(
            "/api/v1/audio/synthesize",
            json={"text": "Hello 4", "language_code": "en-US"},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert blocked.status_code == 429
        assert int(blocked.headers.get("retry-after", "0")) >= 1


def test_default_fallback_models_excludes_gemini_3_8_flash() -> None:
    settings = Settings(_env_file=None)
    assert settings.gemini_model == "gemini-3.5-flash-lite"
    assert "gemini-3.8-flash" not in DEFAULT_FALLBACK_MODELS
    assert "gemini-3.8-flash" not in settings.gemini_fallback_models


def test_encode_pcm_to_mp3_produces_valid_mp3_bytes() -> None:
    sample_rate = 24000
    t = np.linspace(0.0, 0.25, int(sample_rate * 0.25), endpoint=False, dtype=np.float32)
    sine = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
    mp3_bytes = encode_pcm_to_mp3(sine, sample_rate, bitrate="96k")
    assert len(mp3_bytes) > 500
    assert mp3_bytes.startswith(b"ID3") or mp3_bytes[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")


def test_supabase_audio_storage_headers_support_modern_secret_key(tmp_path: Path) -> None:
    local = LocalDiskAudioStorage(tmp_path / "cache")

    modern = SupabaseAudioStorage(
        local_cache=local,
        supabase_url="https://example.supabase.co",
        service_role_key="sb_secret_dummy_test_value_123456",
    )
    modern_headers = modern._headers("audio/mpeg")
    assert modern_headers["apikey"] == "sb_secret_dummy_test_value_123456"
    assert "Authorization" not in modern_headers
    assert modern_headers["Content-Type"] == "audio/mpeg"

    legacy = SupabaseAudioStorage(
        local_cache=local,
        supabase_url="https://example.supabase.co",
        service_role_key="legacy.jwt.token",
    )
    legacy_headers = legacy._headers()
    assert legacy_headers["apikey"] == "legacy.jwt.token"
    assert legacy_headers["Authorization"] == "Bearer legacy.jwt.token"


@pytest.mark.asyncio
async def test_audio_synthesize_raw_single_round_trip_and_cache(client: AsyncClient) -> None:
    payload = {"text": "Single round trip audio.", "language_code": "en-US"}
    first = await client.post(
        "/api/v1/audio/synthesize-raw",
        json=payload,
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert first.status_code == 200
    assert first.headers["content-type"].startswith("audio/wav")
    assert first.headers["x-audio-cached"] == "false"
    assert len(first.headers["x-audio-hash"]) == 64
    assert first.content[:4] == b"RIFF"

    second = await client.post(
        "/api/v1/audio/synthesize-raw",
        json=payload,
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert second.status_code == 200
    assert second.headers["x-audio-cached"] == "true"
    assert second.headers["x-audio-hash"] == first.headers["x-audio-hash"]
    assert second.content == first.content


@pytest.mark.asyncio
async def test_kokoro_tts_provider_empty_samples_raises_tts_provider_error(
    tmp_path: Path,
) -> None:
    from app.domain.exceptions import TTSProviderError

    clear_kokoro_singleton_cache()

    class _EmptySamplesEngine:
        def create(
            self,
            _text: str,
            *,
            voice: str,
            speed: float = 1.0,
            lang: str = "en-us",
        ) -> tuple[np.ndarray, int]:
            return np.array([], dtype=np.float32), 24000

    encoder_called = False

    def _fail_if_called(_samples: np.ndarray, _sr: int, _bitrate: str) -> bytes:
        nonlocal encoder_called
        encoder_called = True
        return b"SHOULD_NOT_ENCODE"

    provider = KokoroTTSProvider(
        model_path=tmp_path / "kokoro-empty.onnx",
        voices_path=tmp_path / "voices-empty.bin",
        engine_factory=lambda _m, _v: _EmptySamplesEngine(),
        mp3_encoder=_fail_if_called,
    )
    try:
        with pytest.raises(TTSProviderError):
            await provider.synthesize("...", "en-US", "af_heart")
        assert encoder_called is False
    finally:
        clear_kokoro_singleton_cache()


@pytest.mark.asyncio
async def test_local_disk_audio_storage_enforces_lru_caps_and_atomic_write(
    tmp_path: Path,
) -> None:
    # 1. max_entries LRU eviction (get() refreshes recency)
    cache_dir = tmp_path / "lru_entries"
    storage = LocalDiskAudioStorage(cache_dir, max_entries=3, max_bytes=10_000)

    for idx in range(3):
        await storage.save(
            f"{idx:064x}",
            b"audio-" + bytes([idx]) * 10,
            "audio/mpeg",
            text=f"w{idx}",
            language_code="en-US",
            voice_name="af_heart",
            provider="kokoro_82m",
        )

    # Touch entry 0 so entry 1 becomes the least recently used
    assert await storage.get(f"{0:064x}") is not None

    # Save entry 3 -> must evict entry 1 (LRU), keeping 0, 2, 3
    await storage.save(
        f"{3:064x}",
        b"audio-" + b"\x03" * 10,
        "audio/mpeg",
        text="w3",
        language_code="en-US",
        voice_name="af_heart",
        provider="kokoro_82m",
    )
    assert await storage.get(f"{0:064x}") is not None
    assert await storage.get(f"{1:064x}") is None
    assert await storage.get(f"{2:064x}") is not None
    assert await storage.get(f"{3:064x}") is not None

    # 2. max_bytes eviction
    bytes_dir = tmp_path / "lru_bytes"
    byte_storage = LocalDiskAudioStorage(bytes_dir, max_entries=100, max_bytes=100)
    await byte_storage.save(
        "a" * 64,
        b"x" * 60,
        "audio/mpeg",
        text="a",
        language_code="en-US",
        voice_name="af_heart",
        provider="kokoro_82m",
    )
    await byte_storage.save(
        "b" * 64,
        b"y" * 60,
        "audio/mpeg",
        text="b",
        language_code="en-US",
        voice_name="af_heart",
        provider="kokoro_82m",
    )
    assert await byte_storage.get("a" * 64) is None
    assert await byte_storage.get("b" * 64) is not None

    # 3. Atomic write leaves no stray .tmp files
    assert list(cache_dir.glob("*.tmp*")) == []
    assert list(bytes_dir.glob("*.tmp*")) == []
