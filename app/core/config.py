from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_FALLBACK_MODELS = ("gemini-3.1-flash-lite",)

_PLACEHOLDER_MARKERS = ("your_", "_here", "your-project-ref")


def _is_real_secret(value: str) -> bool:
    cleaned = value.strip()
    if not cleaned:
        return False
    lowered = cleaned.lower()
    return not any(marker in lowered for marker in _PLACEHOLDER_MARKERS)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: Literal["development", "staging", "production"] = Field(default="production")
    app_host: str = Field(default="127.0.0.1")
    app_port: int = Field(default=8000)
    cors_origins: str = Field(default="*")
    public_base_url: str = Field(default="http://127.0.0.1:8000")
    data_dir: str = Field(default="data")
    cards_rate_limit_per_minute: int = Field(default=20, ge=1)
    fsrs_rate_limit_per_minute: int = Field(default=10, ge=1)
    import_rate_limit_per_minute: int = Field(default=10, ge=1)

    # Gemini LLM
    gemini_api_key: SecretStr = Field(default=SecretStr(""))
    gemini_model: str = Field(default="gemini-3.5-flash-lite")
    gemini_fallback_models: list[str] = Field(default_factory=lambda: list(DEFAULT_FALLBACK_MODELS))
    gemini_timeout_seconds: float = Field(default=15.0)

    # TTS Engine (auto = Kokoro-82M when model files exist -> Chirp 3 -> local_wav)
    tts_provider: Literal["auto", "kokoro", "chirp3", "local_wav"] = Field(default="auto")
    kokoro_model_path: str = Field(default="")
    kokoro_voices_path: str = Field(default="")
    kokoro_mp3_bitrate: str = Field(default="96k")
    audio_rate_limit_per_minute: int = Field(default=60, ge=1)

    # Google Cloud TTS (Chirp 3: HD — optional legacy fallback)
    google_tts_api_key: SecretStr = Field(default=SecretStr(""))
    google_tts_access_token: SecretStr = Field(default=SecretStr(""))
    google_tts_endpoint: str = Field(
        default="https://texttospeech.googleapis.com/v1/text:synthesize"
    )
    default_voice_es: str = Field(default="es-ES-Chirp3-HD-Aoede")
    default_voice_en: str = Field(default="en-US-Chirp3-HD-Charon")

    # Supabase
    supabase_url: str = Field(default="")
    supabase_anon_key: SecretStr = Field(default=SecretStr(""))
    supabase_service_role_key: SecretStr = Field(default=SecretStr(""))
    supabase_jwt_secret: SecretStr = Field(default=SecretStr(""))
    supabase_audio_bucket: str = Field(default="audio-cache")

    @field_validator("gemini_fallback_models", mode="before")
    @classmethod
    def parse_fallback_models(cls, value: object) -> list[str]:
        if isinstance(value, (list, tuple)):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return list(DEFAULT_FALLBACK_MODELS)

    @property
    def cors_origins_list(self) -> list[str]:
        raw = self.cors_origins.strip()
        if self.app_env == "production":
            if not raw or raw == "*":
                return []
            return [o.strip() for o in raw.split(",") if o.strip() and o.strip() != "*"]
        if self.app_env == "development" or raw == "*":
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    @property
    def data_path(self) -> Path:
        return Path(self.data_dir)

    @property
    def audio_cache_dir(self) -> Path:
        return self.data_path / "audio_cache"

    @property
    def sqlite_sync_path(self) -> Path:
        return self.data_path / "local_sync.db"

    @property
    def is_gemini_configured(self) -> bool:
        return _is_real_secret(self.gemini_api_key.get_secret_value())

    @property
    def resolved_kokoro_model_path(self) -> Path:
        if self.kokoro_model_path.strip():
            return Path(self.kokoro_model_path.strip())
        candidates = (
            self.data_path / "models" / "kokoro-v1.0.int8.onnx",
            Path("/app/models/kokoro-v1.0.int8.onnx"),
        )
        for path in candidates:
            if path.is_file():
                return path
        return candidates[0]

    @property
    def resolved_kokoro_voices_path(self) -> Path:
        if self.kokoro_voices_path.strip():
            return Path(self.kokoro_voices_path.strip())
        candidates = (
            self.data_path / "models" / "voices-v1.0-pruned.bin",
            self.data_path / "models" / "voices-v1.0.bin",
            Path("/app/models/voices-v1.0-pruned.bin"),
            Path("/app/models/voices-v1.0.bin"),
        )
        for path in candidates:
            if path.is_file():
                return path
        return candidates[0]

    @property
    def is_kokoro_available(self) -> bool:
        return (
            self.resolved_kokoro_model_path.is_file()
            and self.resolved_kokoro_voices_path.is_file()
        )

    @property
    def is_kokoro_configured(self) -> bool:
        if self.tts_provider == "kokoro":
            return True
        if self.tts_provider == "auto":
            return self.is_kokoro_available
        return False

    @property
    def is_chirp3_configured(self) -> bool:
        return _is_real_secret(self.google_tts_api_key.get_secret_value()) or _is_real_secret(
            self.google_tts_access_token.get_secret_value()
        )

    @property
    def is_supabase_service_role_configured(self) -> bool:
        return _is_real_secret(self.supabase_url) and _is_real_secret(
            self.supabase_service_role_key.get_secret_value()
        )

    @property
    def supabase_api_key(self) -> str:
        anon = self.supabase_anon_key.get_secret_value().strip()
        if _is_real_secret(anon):
            return anon
        service = self.supabase_service_role_key.get_secret_value().strip()
        if _is_real_secret(service):
            return service
        return ""

    @property
    def is_supabase_configured(self) -> bool:
        return _is_real_secret(self.supabase_url) and bool(self.supabase_api_key)

    @property
    def tts_provider_name(self) -> str:
        if self.tts_provider == "local_wav":
            return "local_wav"
        if self.tts_provider == "chirp3":
            return "google_chirp3" if self.is_chirp3_configured else "local_wav"
        if self.is_kokoro_configured:
            return "kokoro_82m"
        return "google_chirp3" if self.is_chirp3_configured else "local_wav"

    @property
    def llm_mode_name(self) -> str:
        return "gemini" if self.is_gemini_configured else "local_demo"

    @property
    def sync_store_name(self) -> str:
        return "supabase" if self.is_supabase_configured else "local_sqlite"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
