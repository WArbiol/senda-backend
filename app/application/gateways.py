from abc import ABC, abstractmethod
from datetime import datetime

from app.domain.audio import SynthesizedAudio
from app.domain.cards import CardStyle, Flashcard, GenerationResult
from app.domain.sync import SyncMutation, SyncPushItemResult, SyncRecord


class CardGenerator(ABC):
    @property
    @abstractmethod
    def mode_name(self) -> str:
        """Identifier of the active generator (e.g. 'gemini' or 'local_demo')."""

    @abstractmethod
    async def generate(
        self,
        text: str = "",
        image_bytes: bytes | None = None,
        image_mime_type: str | None = None,
        forced_language: str | None = None,
        source_language: str = "pt",
        card_style: CardStyle = "standard",
    ) -> GenerationResult:
        """Generate structured flashcards from raw text and/or image."""

    @abstractmethod
    async def edit(
        self,
        current_cards: list[Flashcard],
        language: str,
        instruction: str,
        source_language: str = "pt",
        card_style: CardStyle = "standard",
    ) -> GenerationResult:
        """Apply conversational edits to existing draft cards."""


class TTSProvider(ABC):
    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Provider identifier used in global cache keys."""

    @abstractmethod
    async def synthesize(
        self,
        text: str,
        language_code: str,
        voice_name: str,
    ) -> SynthesizedAudio:
        """Synthesize spoken audio bytes for the given text and voice."""


class AudioStorage(ABC):
    @abstractmethod
    async def get(self, audio_hash: str) -> tuple[bytes, str] | None:
        """Return (audio_bytes, mime_type) if cached, else None."""

    @abstractmethod
    async def save(
        self,
        audio_hash: str,
        audio_bytes: bytes,
        mime_type: str,
        *,
        text: str,
        language_code: str,
        voice_name: str,
        provider: str,
    ) -> None:
        """Persist audio bytes and metadata under audio_hash."""


class SyncStore(ABC):
    @property
    @abstractmethod
    def store_name(self) -> str:
        """Identifier of the active sync store ('local_sqlite' or 'supabase')."""

    @abstractmethod
    async def push(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None = None,
    ) -> tuple[int, int]:
        """Apply mutations for user_id respecting LWW and append-only review_logs.
        Returns (applied_count, skipped_count).
        """

    async def push_detailed(
        self,
        user_id: str,
        mutations: list[SyncMutation],
        *,
        access_token: str | None = None,
    ) -> tuple[int, int, list[SyncPushItemResult]]:
        """Apply mutations and return (applied, skipped, per_item_results)."""
        applied, skipped = await self.push(
            user_id,
            mutations,
            access_token=access_token,
        )
        return applied, skipped, []

    @abstractmethod
    async def pull(
        self,
        user_id: str,
        since: datetime | None = None,
        *,
        access_token: str | None = None,
    ) -> list[SyncRecord]:
        """Fetch all records for user_id updated strictly after `since` (or all if None)."""
