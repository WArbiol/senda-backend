import base64
import struct

import httpx
import pytest
from httpx import AsyncClient

from app.infrastructure.tts.google_chirp3_tts import GoogleChirp3TTSProvider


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
