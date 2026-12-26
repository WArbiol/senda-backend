import base64
import binascii
import re
import unicodedata

from app.application.gateways import CardGenerator
from app.domain.cards import (
    CardEditRequest,
    CardEditResponse,
    CardGenerateRequest,
    CardGenerateResponse,
    Flashcard,
)
from app.domain.exceptions import CardGenerationError


def _normalize_word_token(raw: str) -> str:
    cleaned = unicodedata.normalize("NFKD", raw.strip().lower())
    cleaned = "".join(ch for ch in cleaned if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_word_variants(headword: str) -> set[str]:
    parts = re.split(r"[/,;()]", headword)
    variants: set[str] = set()
    for part in parts:
        token = _normalize_word_token(part)
        if token:
            variants.add(token)
    full = _normalize_word_token(headword)
    if full:
        variants.add(full)
    return variants


def find_duplicate_indices(cards: list[Flashcard], existing_words: list[str]) -> list[int]:
    if not existing_words:
        return []
    existing_set: set[str] = set()
    for word in existing_words:
        existing_set.update(_extract_word_variants(word))
    if not existing_set:
        return []

    duplicates: list[int] = []
    for idx, card in enumerate(cards):
        card_variants = _extract_word_variants(card.word[0])
        if card_variants & existing_set:
            duplicates.append(idx)
    return duplicates


class GenerateCardsUseCase:
    def __init__(self, generator: CardGenerator) -> None:
        self._generator = generator

    async def execute(self, request: CardGenerateRequest) -> CardGenerateResponse:
        if not request.text.strip() and not request.image_base64:
            raise CardGenerationError("Envie texto ou uma imagem para gerar os cartões.")

        image_bytes: bytes | None = None
        if request.image_base64:
            try:
                raw_b64 = request.image_base64.split(",")[-1].strip()
                image_bytes = base64.b64decode(raw_b64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise CardGenerationError("Imagem base64 inválida.") from exc

        result = await self._generator.generate(
            text=request.text,
            image_bytes=image_bytes,
            image_mime_type=request.image_mime_type,
            forced_language=request.forced_language,
            source_language=request.source_language,
            card_style=request.card_style,
        )
        duplicates = find_duplicate_indices(result.cards, request.existing_words)
        return CardGenerateResponse(
            language=result.language,
            cards=result.cards,
            user_questions_answers=result.user_questions_answers,
            duplicate_indices=duplicates,
            mode=self._generator.mode_name,
        )


class EditCardsUseCase:
    def __init__(self, generator: CardGenerator) -> None:
        self._generator = generator

    async def execute(self, request: CardEditRequest) -> CardEditResponse:
        result = await self._generator.edit(
            current_cards=request.cards,
            language=request.language,
            instruction=request.instruction,
            source_language=request.source_language,
            card_style=request.card_style,
        )
        return CardEditResponse(
            language=result.language,
            cards=result.cards,
            user_questions_answers=result.user_questions_answers,
            mode=self._generator.mode_name,
        )
