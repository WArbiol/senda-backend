import asyncio
import json
import logging
from collections.abc import Sequence
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from app.application.gateways import CardGenerator
from app.application.prompts import (
    SYSTEM_PROMPT,
    build_edit_instruction,
    build_generation_instruction,
)
from app.core.config import DEFAULT_FALLBACK_MODELS
from app.domain.cards import CardStyle, Flashcard, GenerationResult
from app.domain.exceptions import CardGenerationError, QuotaExceededError

logger = logging.getLogger(__name__)

OVERLOAD_KEYWORDS = (
    "503",
    "429",
    "overloaded",
    "resource_exhausted",
    "unavailable",
    "spikes",
    "timeout",
)


def is_overload_or_spike(exception: Exception) -> bool:
    """Return True for transient availability/quota/timeout or retired-model (404) errors."""
    if isinstance(exception, (TimeoutError, asyncio.TimeoutError)):
        return True
    if isinstance(exception, genai_errors.APIError):
        return getattr(exception, "code", None) in (404, 429, 502, 503, 504)
    err_str = str(exception).lower()
    return any(keyword in err_str for keyword in OVERLOAD_KEYWORDS)


def _is_quota_error(exception: Exception) -> bool:
    if isinstance(exception, genai_errors.APIError) and getattr(exception, "code", None) == 429:
        return True
    err_str = str(exception).lower()
    return "429" in err_str or "resource_exhausted" in err_str


def _build_model_cascade(primary_model: str, fallback_models: Sequence[str] | None) -> list[str]:
    ordered = [
        primary_model,
        *(fallback_models if fallback_models is not None else DEFAULT_FALLBACK_MODELS),
    ]
    seen: set[str] = set()
    cascade: list[str] = []
    for name in ordered:
        cleaned = name.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            cascade.append(cleaned)
    return cascade


class GeminiCardGenerator(CardGenerator):
    """Gemini structured card generator ported from anki_ai using native client.aio."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        fallback_models: Sequence[str] | None = None,
        timeout_seconds: float = 15.0,
        client: Any | None = None,
    ) -> None:
        self._models = _build_model_cascade(model, fallback_models)
        self._timeout_seconds = timeout_seconds
        self._client = (
            client
            if client is not None
            else genai.Client(
                api_key=api_key,
                http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)),
            )
        )

    @property
    def mode_name(self) -> str:
        return "gemini"

    @property
    def models(self) -> list[str]:
        return list(self._models)

    @staticmethod
    def _thinking_config_for(model: str) -> types.ThinkingConfig | None:
        if "lite" in model:
            return None
        if model.startswith("gemini-4") or model.startswith("gemini-3."):
            return types.ThinkingConfig(thinking_level="LOW")
        return None

    async def generate(
        self,
        text: str = "",
        image_bytes: bytes | None = None,
        image_mime_type: str | None = None,
        forced_language: str | None = None,
        source_language: str = "pt",
        card_style: CardStyle = "standard",
    ) -> GenerationResult:
        contents: list[Any] = [
            build_generation_instruction(
                text,
                forced_language=forced_language,
                source_language=source_language,
                card_style=card_style,
            )
        ]
        if image_bytes:
            contents.append(
                types.Part.from_bytes(
                    data=image_bytes,
                    mime_type=image_mime_type or "image/jpeg",
                )
            )
        return await self._call_structured(contents)

    async def edit(
        self,
        current_cards: list[Flashcard],
        language: str,
        instruction: str,
        source_language: str = "pt",
        card_style: CardStyle = "standard",
    ) -> GenerationResult:
        serialized = json.dumps(
            [card.model_dump(mode="json") for card in current_cards],
            ensure_ascii=False,
            indent=2,
        )
        prompt = build_edit_instruction(
            serialized,
            language=language,
            instruction=instruction,
            source_language=source_language,
            card_style=card_style,
        )
        return await self._call_structured([prompt])

    async def _execute_generate_content(
        self,
        model: str,
        contents: list[Any],
        config: types.GenerateContentConfig,
    ) -> Any:
        try:
            return await asyncio.wait_for(
                self._client.aio.models.generate_content(
                    model=model,
                    contents=contents,
                    config=config,
                ),
                timeout=self._timeout_seconds,
            )
        except TimeoutError as exc:
            logger.warning(
                "[LLM Call Timeout] Modelo %s não respondeu em %.0fs. Disparando fallback...",
                model,
                self._timeout_seconds,
            )
            raise TimeoutError(
                f"Timeout de {self._timeout_seconds:.0f}s aguardando resposta do modelo {model}"
            ) from exc

    async def _call_structured(self, contents: list[Any]) -> GenerationResult:
        response: Any = None
        last_error: Exception | None = None
        all_quota_errors = True

        for idx, model in enumerate(self._models):
            config = types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=GenerationResult,
                temperature=0.4,
                thinking_config=self._thinking_config_for(model),
            )
            try:
                response = await self._execute_generate_content(
                    model=model,
                    contents=contents,
                    config=config,
                )
                logger.info("Gemini structured output succeeded with model=%s", model)
                break
            except Exception as exc:
                last_error = exc
                if not _is_quota_error(exc):
                    all_quota_errors = False

                if not is_overload_or_spike(exc):
                    logger.error("Erro irrecuperável no Gemini com modelo %s: %s", model, exc)
                    raise CardGenerationError(f"Erro na API do Gemini: {exc}") from exc

                next_model = self._models[idx + 1] if idx + 1 < len(self._models) else None
                if next_model:
                    logger.warning(
                        "[LLM JSON Fallback] Modelo %s indisponível (%s). Tentando %s...",
                        model,
                        getattr(exc, "code", "spikes/timeout"),
                        next_model,
                    )

        if response is None:
            if last_error is not None and all_quota_errors:
                raise QuotaExceededError(
                    "Cota da API do Gemini atingida em todos os modelos da cascata (429). "
                    "Tente novamente mais tarde."
                ) from last_error
            raise CardGenerationError(
                f"Todos os modelos da cascata Gemini falharam. Último erro: {last_error}"
            ) from last_error

        parsed = getattr(response, "parsed", None)
        if isinstance(parsed, GenerationResult):
            return parsed

        raw_text = getattr(response, "text", None)
        if not raw_text:
            raise CardGenerationError("Gemini retornou resposta vazia.")

        try:
            return GenerationResult.model_validate_json(raw_text)
        except Exception as exc:
            raise CardGenerationError(f"Resposta inválida do Gemini: {exc}") from exc
