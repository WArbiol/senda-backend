import base64
import logging

import httpx

from app.application.gateways import TTSProvider
from app.domain.audio import SynthesizedAudio
from app.domain.exceptions import TTSProviderError

logger = logging.getLogger(__name__)


class GoogleChirp3TTSProvider(TTSProvider):
    """Google Cloud Text-to-Speech Chirp 3: HD REST client."""

    def __init__(
        self,
        *,
        api_key: str = "",
        access_token: str = "",
        endpoint: str = "https://texttospeech.googleapis.com/v1/text:synthesize",
        timeout_seconds: float = 20.0,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._api_key = api_key.strip()
        self._access_token = access_token.strip()
        self._endpoint = endpoint
        self._timeout_seconds = timeout_seconds
        self._http_client = http_client

    @property
    def provider_name(self) -> str:
        return "google_chirp3"

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self._access_token:
            headers["Authorization"] = f"Bearer {self._access_token}"
        elif self._api_key:
            headers["X-Goog-Api-Key"] = self._api_key
        return headers

    async def synthesize(
        self,
        text: str,
        language_code: str,
        voice_name: str,
    ) -> SynthesizedAudio:
        payload = {
            "input": {"text": text},
            "voice": {
                "languageCode": language_code,
                "name": voice_name,
            },
            "audioConfig": {
                "audioEncoding": "MP3",
            },
        }
        headers = self._build_headers()

        try:
            if self._http_client is not None:
                response = await self._http_client.post(
                    self._endpoint, json=payload, headers=headers, timeout=self._timeout_seconds
                )
            else:
                async with httpx.AsyncClient(timeout=self._timeout_seconds) as client:
                    response = await client.post(self._endpoint, json=payload, headers=headers)
        except httpx.HTTPError as exc:
            logger.error("Google Chirp 3 TTS network error: %s", exc)
            raise TTSProviderError(f"Erro de conexão com Google Chirp 3 TTS: {exc}") from exc

        if response.status_code >= 400:
            raise TTSProviderError(
                f"Google Chirp 3 TTS retornou HTTP {response.status_code}: {response.text[:300]}"
            )

        data = response.json()
        audio_b64 = data.get("audioContent")
        if not audio_b64:
            raise TTSProviderError("Google Chirp 3 TTS não retornou audioContent.")

        try:
            audio_bytes = base64.b64decode(audio_b64)
        except Exception as exc:
            raise TTSProviderError("Falha ao decodificar audioContent base64 do TTS.") from exc

        return SynthesizedAudio(
            audio_bytes=audio_bytes,
            mime_type="audio/mpeg",
            provider=self.provider_name,
        )
