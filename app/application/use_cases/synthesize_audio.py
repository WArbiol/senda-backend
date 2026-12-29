import hashlib
import re

from app.application.gateways import AudioStorage, TTSProvider
from app.domain.audio import (
    AudioBatchRequest,
    AudioBatchResponse,
    AudioSynthesizeRequest,
    AudioSynthesizeResponse,
)
from app.domain.exceptions import AudioNotFoundError
from app.domain.languages import (
    VoiceGender,
    resolve_default_chirp_voice,
    resolve_kokoro_voice,
)


def normalize_tts_text(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def resolve_voice_name(
    language_code: str,
    voice_name: str | None,
    default_voice_es: str,
    default_voice_en: str,
    *,
    provider_name: str = "local_wav",
    voice_gender: VoiceGender = "female",
) -> tuple[str, str]:
    """Return (canonical_language_code, resolved_voice_name) for the active provider."""
    if provider_name == "kokoro_82m":
        bcp47, _kokoro_lang, resolved = resolve_kokoro_voice(
            language_code,
            gender=voice_gender,
            voice_name=voice_name,
        )
        return bcp47, resolved

    cleaned_lang = language_code.strip()
    if voice_name and voice_name.strip():
        return cleaned_lang, voice_name.strip()
    return cleaned_lang, resolve_default_chirp_voice(
        cleaned_lang,
        default_voice_es=default_voice_es,
        default_voice_en=default_voice_en,
    )


def compute_audio_hash(
    normalized_text: str,
    language_code: str,
    voice_name: str,
    provider: str,
) -> str:
    payload = f"{normalized_text}|{language_code.strip()}|{voice_name.strip()}|{provider.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class SynthesizeAudioUseCase:
    def __init__(
        self,
        provider: TTSProvider,
        storage: AudioStorage,
        *,
        public_base_url: str,
        default_voice_es: str = "es-ES-Chirp3-HD-Aoede",
        default_voice_en: str = "en-US-Chirp3-HD-Charon",
    ) -> None:
        self._provider = provider
        self._storage = storage
        self._public_base_url = public_base_url.rstrip("/")
        self._default_voice_es = default_voice_es
        self._default_voice_en = default_voice_en

    def _build_url(self, audio_hash: str) -> str:
        return f"{self._public_base_url}/api/v1/audio/{audio_hash}"

    async def synthesize_one_with_bytes(
        self, request: AudioSynthesizeRequest
    ) -> tuple[AudioSynthesizeResponse, bytes]:
        normalized = normalize_tts_text(request.text)
        provider_name = self._provider.provider_name
        language_code, voice_name = resolve_voice_name(
            language_code=request.language_code,
            voice_name=request.voice_name,
            default_voice_es=self._default_voice_es,
            default_voice_en=self._default_voice_en,
            provider_name=provider_name,
            voice_gender=request.voice_gender,
        )
        audio_hash = compute_audio_hash(normalized, language_code, voice_name, provider_name)

        existing = await self._storage.get(audio_hash)
        if existing is not None:
            audio_bytes, mime_type = existing
            return (
                AudioSynthesizeResponse(
                    audio_hash=audio_hash,
                    audio_url=self._build_url(audio_hash),
                    mime_type=mime_type,
                    provider=provider_name,
                    voice_name=voice_name,
                    language_code=language_code,
                    cached=True,
                    size_bytes=len(audio_bytes),
                ),
                audio_bytes,
            )

        synthesized = await self._provider.synthesize(
            text=normalized,
            language_code=language_code,
            voice_name=voice_name,
        )
        await self._storage.save(
            audio_hash=audio_hash,
            audio_bytes=synthesized.audio_bytes,
            mime_type=synthesized.mime_type,
            text=normalized,
            language_code=language_code,
            voice_name=voice_name,
            provider=synthesized.provider,
        )
        return (
            AudioSynthesizeResponse(
                audio_hash=audio_hash,
                audio_url=self._build_url(audio_hash),
                mime_type=synthesized.mime_type,
                provider=synthesized.provider,
                voice_name=voice_name,
                language_code=language_code,
                cached=False,
                size_bytes=len(synthesized.audio_bytes),
            ),
            synthesized.audio_bytes,
        )

    async def synthesize_one(self, request: AudioSynthesizeRequest) -> AudioSynthesizeResponse:
        meta, _bytes = await self.synthesize_one_with_bytes(request)
        return meta

    async def synthesize_batch(self, request: AudioBatchRequest) -> AudioBatchResponse:
        results: list[AudioSynthesizeResponse] = []
        for item in request.items:
            results.append(await self.synthesize_one(item))
        return AudioBatchResponse(items=results)

    async def get_audio(self, audio_hash: str) -> tuple[bytes, str]:
        cleaned = audio_hash.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{64}", cleaned):
            raise AudioNotFoundError("Áudio não encontrado.")
        found = await self._storage.get(cleaned)
        if found is None:
            raise AudioNotFoundError("Áudio não encontrado no cache.")
        return found
