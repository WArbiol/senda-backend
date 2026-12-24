from typing import Literal

from pydantic import BaseModel, Field, field_validator


class ExamplePair(BaseModel):
    target: str = Field(description="Natural sentence in Spanish or English.")
    translation: str = Field(description="Natural Brazilian Portuguese translation.")

    @field_validator("target", "translation")
    @classmethod
    def strip_non_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("example text must not be empty")
        return cleaned


class Flashcard(BaseModel):
    front: str = Field(
        description="Portuguese translation matching the contextual meaning, capitalized."
    )
    word: list[str] = Field(
        min_length=1,
        description="First item is the studied word; optional short extra lines follow.",
    )
    examples: list[ExamplePair] = Field(
        min_length=5,
        max_length=5,
        description="Exactly 5 natural examples in target language with PT-BR translations.",
    )
    adjustment_note: str | None = Field(
        default=None,
        description=(
            "Short explanation only if spelling was fixed, meaning was inferred/corrected, "
            "a fragment became a sentence, or an extra sense was added."
        ),
    )

    @field_validator("front")
    @classmethod
    def strip_front(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("front must not be empty")
        return cleaned

    @field_validator("word")
    @classmethod
    def strip_word_lines(cls, value: list[str]) -> list[str]:
        cleaned = [line.strip() for line in value if line.strip()]
        if not cleaned:
            raise ValueError("word must have at least one non-empty line")
        return cleaned


class GenerationResult(BaseModel):
    language: Literal["es", "en", "ambiguous"] = Field(
        description="Detected target language: 'es', 'en', or 'ambiguous' when unclear."
    )
    cards: list[Flashcard] = Field(
        default_factory=list,
        description="Generated flashcards (empty only if language is 'ambiguous').",
    )
    user_questions_answers: list[str] = Field(
        default_factory=list,
        description="Direct answers to any questions the user wrote inside their input.",
    )


class CardGenerateRequest(BaseModel):
    text: str = Field(default="", description="Raw WhatsApp, CSV, list, or note text.")
    image_base64: str | None = Field(
        default=None, description="Optional base64-encoded image bytes."
    )
    image_mime_type: str | None = Field(
        default=None, description="MIME type for image_base64 (e.g., image/jpeg, image/png)."
    )
    forced_language: Literal["es", "en"] | None = Field(
        default=None, description="Optional explicit target language override."
    )
    existing_words: list[str] = Field(
        default_factory=list,
        description="Existing words in user's deck for duplicate flagging.",
    )


class CardGenerateResponse(GenerationResult):
    duplicate_indices: list[int] = Field(
        default_factory=list,
        description="Zero-based indices in cards that match existing_words.",
    )
    mode: str = Field(default="local_demo", description="Generator mode used: gemini | local_demo.")


class CardEditRequest(BaseModel):
    cards: list[Flashcard] = Field(min_length=1)
    language: Literal["es", "en"]
    instruction: str = Field(min_length=1)


class CardEditResponse(GenerationResult):
    mode: str = Field(default="local_demo")
