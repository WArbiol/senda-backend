class DomainError(Exception):
    """Base domain exception."""


class AuthenticationError(DomainError):
    """Raised when credentials are missing or invalid."""


class CardGenerationError(DomainError):
    """Raised when card generation or editing fails."""


class QuotaExceededError(CardGenerationError):
    """Raised when all upstream LLM models hit quota limits (429)."""


class TTSProviderError(DomainError):
    """Raised when text-to-speech synthesis fails."""


class UnsupportedTTSLanguageError(TTSProviderError):
    """Raised when the active TTS provider does not support the requested language."""


class RateLimitExceededError(DomainError):
    """Raised when a caller exceeds the endpoint rate limit."""

    def __init__(self, message: str, retry_after_seconds: int = 60) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


class AudioNotFoundError(DomainError):
    """Raised when a requested audio hash does not exist in cache."""


class SyncError(DomainError):
    """Raised when delta synchronization encounters a persistence error."""
