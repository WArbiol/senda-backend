import base64
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient

from app.application.prompts import SYSTEM_PROMPT, build_generation_instruction
from app.domain.cards import ExamplePair, Flashcard, GenerationResult
from app.domain.exceptions import QuotaExceededError
from app.infrastructure.llm.gemini_card_generator import GeminiCardGenerator


@pytest.mark.asyncio
async def test_generate_cards_from_whatsapp_english_with_inline_question_and_duplicates(
    client: AsyncClient,
) -> None:
    whatsapp_text = (
        "[10:40, 03/12/2026] Walter: stubble (Barba não era beard?)\n"
        "[10:41, 03/12/2026] Walter: He had two days of stubble.\n"
        "[10:42, 03/12/2026] Walter: clutch / clutching\n"
        "[10:42, 03/12/2026] Walter: She was clutching her bag tightly."
    )
    response = await client.post(
        "/api/v1/cards/generate",
        json={
            "text": whatsapp_text,
            "existing_words": ["stubble"],
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["language"] == "en"
    assert len(body["cards"]) == 2
    assert len(body["user_questions_answers"]) >= 1
    assert any(
        "beard" in ans.lower() or "stubble" in ans.lower() for ans in body["user_questions_answers"]
    )
    assert 0 in body["duplicate_indices"]

    for card in body["cards"]:
        assert card["front"]
        assert len(card["word"]) >= 1
        assert len(card["examples"]) == 5
        for ex in card["examples"]:
            assert ex["target"].strip()
            assert ex["translation"].strip()


@pytest.mark.asyncio
async def test_generate_cards_from_spanish_csv(client: AsyncClient) -> None:
    csv_text = "vagas de emprego,vacantes\nlegenda,subtitulo\n"
    response = await client.post(
        "/api/v1/cards/generate",
        json={"text": csv_text},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["language"] == "es"
    assert len(body["cards"]) == 2
    for card in body["cards"]:
        assert len(card["examples"]) == 5


@pytest.mark.asyncio
async def test_generate_cards_accepts_forced_language_and_image_base64(client: AsyncClient) -> None:
    fake_png = base64.b64encode(b"\x89PNG\r\n\x1a\nFAKEIMAGE").decode("ascii")
    response = await client.post(
        "/api/v1/cards/generate",
        json={
            "text": "",
            "image_base64": fake_png,
            "image_mime_type": "image/png",
            "forced_language": "es",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["language"] == "es"
    assert len(body["cards"]) >= 1
    assert len(body["cards"][0]["examples"]) == 5


@pytest.mark.asyncio
async def test_edit_cards_conversational_refinement(client: AsyncClient) -> None:
    gen_resp = await client.post(
        "/api/v1/cards/generate",
        json={"text": "stubble\nattic", "forced_language": "en"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert gen_resp.status_code == 200
    cards = gen_resp.json()["cards"]
    assert len(cards) == 2

    # 1. Informal register adjustment
    edit_informal = await client.post(
        "/api/v1/cards/edit",
        json={
            "cards": cards,
            "language": "en",
            "instruction": "Deixa mais informal",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert edit_informal.status_code == 200
    edited_cards = edit_informal.json()["cards"]
    assert len(edited_cards) == 2
    assert any("informal" in " ".join(c["word"]).lower() for c in edited_cards)
    assert all(len(c["examples"]) == 5 for c in edited_cards)

    # 2. Swap example 2
    original_ex2 = edited_cards[0]["examples"][1]["target"]
    edit_ex2 = await client.post(
        "/api/v1/cards/edit",
        json={
            "cards": edited_cards,
            "language": "en",
            "instruction": "Troca o exemplo 2 do card 1",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert edit_ex2.status_code == 200
    swapped_cards = edit_ex2.json()["cards"]
    assert swapped_cards[0]["examples"][1]["target"] != original_ex2
    assert len(swapped_cards[0]["examples"]) == 5

    # 3. Remove card 2
    edit_remove = await client.post(
        "/api/v1/cards/edit",
        json={
            "cards": swapped_cards,
            "language": "en",
            "instruction": "Remover card 2",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert edit_remove.status_code == 200
    assert len(edit_remove.json()["cards"]) == 1


@pytest.mark.asyncio
async def test_gemini_card_generator_uses_client_aio_and_model_cascade() -> None:
    expected = GenerationResult(
        language="en",
        cards=[
            Flashcard(
                front="Barba por fazer",
                word=["Stubble", "≠ beard (barba cheia)"],
                examples=[
                    ExamplePair(
                        target=f"Example sentence {i} with stubble.", translation=f"Frase {i}."
                    )
                    for i in range(1, 6)
                ],
                adjustment_note=None,
            )
        ],
        user_questions_answers=[],
    )

    mock_generate = AsyncMock(
        side_effect=[
            RuntimeError("503 Service Unavailable overloaded"),
            SimpleNamespace(parsed=expected, text=None),
        ]
    )
    fake_client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )

    generator = GeminiCardGenerator(
        api_key="dummy-key",
        model="gemini-3.8-flash",
        fallback_models=["gemini-3.5-flash"],
        timeout_seconds=5.0,
        client=fake_client,
    )

    result = await generator.generate(text="stubble", forced_language="en")
    assert result.language == "en"
    assert len(result.cards) == 1
    assert mock_generate.await_count == 2
    assert mock_generate.await_args_list[0].kwargs["model"] == "gemini-3.8-flash"
    assert mock_generate.await_args_list[1].kwargs["model"] == "gemini-3.5-flash"


@pytest.mark.asyncio
async def test_gemini_card_generator_raises_quota_error_when_all_429() -> None:
    mock_generate = AsyncMock(side_effect=RuntimeError("429 RESOURCE_EXHAUSTED"))
    fake_client = SimpleNamespace(
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )

    generator = GeminiCardGenerator(
        api_key="dummy-key",
        model="gemini-3.8-flash",
        fallback_models=["gemini-3.5-flash"],
        timeout_seconds=5.0,
        client=fake_client,
    )

    with pytest.raises(QuotaExceededError):
        await generator.generate(text="stubble")


@pytest.mark.asyncio
async def test_generate_cards_supports_multilanguage_cloze_and_monolingual(
    client: AsyncClient,
) -> None:
    # 1. French auto-detection / forced language
    fr_resp = await client.post(
        "/api/v1/cards/generate",
        json={"text": "bonjour\nmerci", "forced_language": "fr", "source_language": "pt"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert fr_resp.status_code == 200
    fr_body = fr_resp.json()
    assert fr_body["language"] == "fr"
    assert len(fr_body["cards"]) == 2
    assert len(fr_body["cards"][0]["examples"]) == 5

    # 2. Japanese non-Latin auto-detection
    ja_resp = await client.post(
        "/api/v1/cards/generate",
        json={"text": "ありがとう"},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert ja_resp.status_code == 200
    assert ja_resp.json()["language"] == "ja"

    # 3. Cloze deletion style wraps target in [...]
    cloze_resp = await client.post(
        "/api/v1/cards/generate",
        json={
            "text": "stubble",
            "forced_language": "en",
            "source_language": "pt",
            "card_style": "cloze",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert cloze_resp.status_code == 200
    cloze_card = cloze_resp.json()["cards"][0]
    assert "[stubble]" in cloze_card["front"].lower()

    # 4. Monolingual EN -> EN
    mono_resp = await client.post(
        "/api/v1/cards/generate",
        json={
            "text": "stubble",
            "forced_language": "en",
            "source_language": "en",
            "card_style": "monolingual",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert mono_resp.status_code == 200
    assert mono_resp.json()["language"] == "en"
    assert "expression meaning" in mono_resp.json()["cards"][0]["front"].lower()


def test_prompts_include_bidirectional_and_false_cognate_guidelines() -> None:
    assert "falso cognato" in SYSTEM_PROMPT.lower()
    assert "card reverso" in SYSTEM_PROMPT.lower()
    assert "áudio tts" in SYSTEM_PROMPT.lower()

    es_instruction = build_generation_instruction(
        "polvo\nvaso",
        forced_language="es",
        source_language="pt",
    )
    assert "FALSOS COGNATOS" in es_instruction

    en_instruction = build_generation_instruction(
        "stubble",
        forced_language="en",
        source_language="pt",
    )
    assert "FALSOS COGNATOS" not in en_instruction
