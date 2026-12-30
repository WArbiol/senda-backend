import asyncio
import logging
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from app.application.gateways import TTSProvider
from app.domain.audio import SynthesizedAudio
from app.domain.exceptions import TTSProviderError
from app.domain.languages import resolve_kokoro_voice

logger = logging.getLogger(__name__)

_ENGINE_LOCK = threading.Lock()
_LOADED_ENGINES: dict[tuple[str, str], Any] = {}

EngineFactory = Callable[[str, str], Any]
Mp3Encoder = Callable[[np.ndarray, int, str], bytes]


def _default_engine_factory(model_path: str, voices_path: str) -> Any:
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    os.environ.setdefault("ORT_INTRA_OP_NUM_THREADS", "1")
    os.environ.setdefault("ORT_INTER_OP_NUM_THREADS", "1")

    from kokoro_onnx import Kokoro

    return Kokoro(model_path, voices_path)


def encode_pcm_to_mp3(samples: np.ndarray, sample_rate: int, bitrate: str = "96k") -> bytes:
    """Encode mono float32 PCM samples to MP3 via ffmpeg without temporary disk files."""
    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    pcm_int16 = (clipped * 32767.0).astype("<i2").tobytes()

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-i",
        "pipe:0",
        "-codec:a",
        "libmp3lame",
        "-b:a",
        bitrate,
        "-ac",
        "1",
        "-f",
        "mp3",
        "pipe:1",
    ]
    try:
        proc = subprocess.run(
            cmd,
            input=pcm_int16,
            capture_output=True,
            check=False,
            timeout=20,
        )
    except FileNotFoundError as exc:
        raise TTSProviderError("ffmpeg não encontrado no ambiente para codificar MP3.") from exc
    except subprocess.TimeoutExpired as exc:
        raise TTSProviderError("Timeout ao codificar áudio MP3 via ffmpeg.") from exc

    if proc.returncode != 0 or not proc.stdout:
        stderr = proc.stderr.decode("utf-8", errors="ignore").strip()[:300]
        raise TTSProviderError(f"Falha ao codificar MP3 via ffmpeg: {stderr}")

    return proc.stdout


def clear_kokoro_singleton_cache() -> None:
    """Clear loaded Kokoro singleton instances (primarily for tests)."""
    with _ENGINE_LOCK:
        _LOADED_ENGINES.clear()


class KokoroTTSProvider(TTSProvider):
    """On-premise Kokoro-82M ONNX (int8) TTS provider with lazy singleton loading."""

    def __init__(
        self,
        *,
        model_path: str | Path,
        voices_path: str | Path,
        mp3_bitrate: str = "96k",
        max_concurrency: int = 1,
        engine_factory: EngineFactory | None = None,
        mp3_encoder: Mp3Encoder | None = None,
    ) -> None:
        self._model_path = str(model_path)
        self._voices_path = str(voices_path)
        self._mp3_bitrate = mp3_bitrate
        self._engine_factory = engine_factory or _default_engine_factory
        self._mp3_encoder = mp3_encoder or encode_pcm_to_mp3
        self._semaphore = asyncio.Semaphore(max(1, max_concurrency))

    @property
    def provider_name(self) -> str:
        return "kokoro_82m"

    def _get_or_load_engine(self) -> Any:
        key = (self._model_path, self._voices_path)
        engine = _LOADED_ENGINES.get(key)
        if engine is not None:
            return engine

        with _ENGINE_LOCK:
            engine = _LOADED_ENGINES.get(key)
            if engine is not None:
                return engine

            if self._engine_factory is _default_engine_factory:
                if not Path(self._model_path).is_file():
                    raise TTSProviderError(
                        f"Modelo Kokoro ONNX não encontrado em '{self._model_path}'."
                    )
                if not Path(self._voices_path).is_file():
                    raise TTSProviderError(
                        f"Arquivo de vozes Kokoro não encontrado em '{self._voices_path}'."
                    )

            logger.info(
                "Loading Kokoro-82M ONNX model lazily (%s, %s)",
                self._model_path,
                self._voices_path,
            )
            engine = self._engine_factory(self._model_path, self._voices_path)
            _LOADED_ENGINES[key] = engine
            return engine

    def _synthesize_sync(self, text: str, kokoro_lang: str, resolved_voice: str) -> bytes:
        engine = self._get_or_load_engine()
        try:
            samples, sample_rate = engine.create(
                text,
                voice=resolved_voice,
                speed=1.0,
                lang=kokoro_lang,
            )
        except Exception as exc:
            logger.error("Kokoro-82M inference error: %s", exc)
            raise TTSProviderError(f"Erro na síntese Kokoro-82M: {exc}") from exc

        if samples is None or len(samples) == 0:
            raise TTSProviderError("Kokoro-82M retornou áudio vazio para o texto informado.")

        return self._mp3_encoder(samples, int(sample_rate), self._mp3_bitrate)

    async def synthesize(
        self,
        text: str,
        language_code: str,
        voice_name: str,
    ) -> SynthesizedAudio:
        _bcp47, kokoro_lang, resolved_voice = resolve_kokoro_voice(
            language_code,
            voice_name=voice_name,
        )
        # Offload CPU-bound ONNX + ffmpeg work to a worker thread (ADR-3: native asyncio loop)
        async with self._semaphore:
            mp3_bytes = await asyncio.to_thread(
                self._synthesize_sync,
                text,
                kokoro_lang,
                resolved_voice,
            )

        return SynthesizedAudio(
            audio_bytes=mp3_bytes,
            mime_type="audio/mpeg",
            provider=self.provider_name,
        )
