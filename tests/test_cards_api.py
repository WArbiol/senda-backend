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


def _sample_flashcard_dict(word: str = "Stubble") -> dict[str, object]:
    return {
        "front": "Barba por fazer",
        "word": [word],
        "examples": [
            {"target": f"Example {i} with {word}.", "translation": f"Exemplo {i}."}
            for i in range(1, 6)
        ],
    }


@pytest.mark.asyncio
async def test_cards_request_validation_bounds_return_422(client: AsyncClient) -> None:
    # 1. text > 12000
    r_text = await client.post(
        "/api/v1/cards/generate",
        json={"text": "a" * 12001},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_text.status_code == 422

    # 2. image_base64 > 7_000_000 chars
    r_b64_len = await client.post(
        "/api/v1/cards/generate",
        json={
            "text": "",
            "image_base64": "A" * 7_000_001,
            "image_mime_type": "image/jpeg",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_b64_len.status_code == 422

    # 3. Decoded image bytes > 4_500_000 (6_000_004 chars <= 7M, but 4_500_001 decoded bytes)
    oversized_decoded_b64 = base64.b64encode(b"\x00" * 4_500_001).decode("ascii")
    assert len(oversized_decoded_b64) <= 7_000_000
    r_decoded = await client.post(
        "/api/v1/cards/generate",
        json={
            "text": "",
            "image_base64": oversized_decoded_b64,
            "image_mime_type": "image/png",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_decoded.status_code == 422

    # 4. Disallowed image_mime_type (image/gif, image/svg+xml)
    small_b64 = base64.b64encode(b"GIF89a").decode("ascii")
    for bad_mime in ("image/gif", "image/svg+xml"):
        r_mime = await client.post(
            "/api/v1/cards/generate",
            json={"text": "", "image_base64": small_b64, "image_mime_type": bad_mime},
            headers={"Authorization": "Bearer dev-local-token"},
        )
        assert r_mime.status_code == 422

    # 5. existing_words > 5000
    r_words = await client.post(
        "/api/v1/cards/generate",
        json={"text": "stubble", "existing_words": ["w"] * 5001},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_words.status_code == 422

    # 6. edit cards > 50
    r_edit_cards = await client.post(
        "/api/v1/cards/edit",
        json={
            "cards": [_sample_flashcard_dict(f"Word{i}") for i in range(51)],
            "language": "en",
            "instruction": "Mais curto",
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_edit_cards.status_code == 422

    # 7. edit instruction > 2000
    r_instr = await client.post(
        "/api/v1/cards/edit",
        json={
            "cards": [_sample_flashcard_dict()],
            "language": "en",
            "instruction": "x" * 2001,
        },
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_instr.status_code == 422


@pytest.mark.asyncio
async def test_cards_generate_and_edit_enforce_rate_limit_429_with_retry_after(
    tmp_path: object,
) -> None:
    from pathlib import Path

    from httpx import ASGITransport

    from app.core.config import Settings
    from app.main import create_app

    assert isinstance(tmp_path, Path)

    for endpoint, payload in (
        ("/api/v1/cards/generate", {"text": "stubble", "forced_language": "en"}),
        (
            "/api/v1/cards/edit",
            {
                "cards": [_sample_flashcard_dict()],
                "language": "en",
                "instruction": "Deixa mais informal",
            },
        ),
    ):
        settings = Settings(
            app_env="development",
            data_dir=str(tmp_path / endpoint.rsplit("/", 1)[-1]),
            tts_provider="local_wav",
            gemini_api_key="",
            google_tts_api_key="",
            supabase_url="",
            supabase_service_role_key="",
        )
        app = create_app(settings_override=settings)
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://testserver") as ac:
            saw_429 = False
            for _ in range(25):
                resp = await ac.post(
                    endpoint,
                    json=payload,
                    headers={"Authorization": "Bearer dev-local-token"},
                )
                if resp.status_code == 429:
                    assert int(resp.headers.get("retry-after", "0")) >= 1
                    saw_429 = True
                    break
                assert resp.status_code == 200
            assert saw_429, f"Expected HTTP 429 rate limit on {endpoint}"


@pytest.mark.asyncio
async def test_gemini_generator_markdown_fences_max_tokens_500_fallback_and_sanitized_errors() -> (
    None
):
    from google.genai import errors as genai_errors

    from app.domain.exceptions import CardGenerationError

    valid_json = GenerationResult(
        language="en",
        cards=[
            Flashcard(
                front="Barba por fazer",
                word=["Stubble"],
                examples=[
                    ExamplePair(target=f"Example {i} stubble.", translation=f"Frase {i}.")
                    for i in range(1, 6)
                ],
            )
        ],
    ).model_dump_json()

    # 1. Markdown fences + prose around JSON when response.parsed is None
    fenced_text = f"Aqui estão os flashcards:\n```json\n{valid_json}\n```\nBons estudos!"
    gen_fenced = GeminiCardGenerator(
        api_key="dummy-key",
        model="gemini-3.5-flash-lite",
        fallback_models=["gemini-3.1-flash-lite"],
        client=SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=AsyncMock(
                        return_value=SimpleNamespace(
                            parsed=None,
                            text=fenced_text,
                            candidates=[SimpleNamespace(finish_reason="STOP")],
                        )
                    )
                )
            )
        ),
    )
    res_fenced = await gen_fenced.generate(text="stubble", forced_language="en")
    assert res_fenced.language == "en"
    assert len(res_fenced.cards) == 1

    # 2. HTTP 500 APIError triggers fallback model
    mock_500_then_ok = AsyncMock(
        side_effect=[
            genai_errors.APIError(500, {"error": {"message": "Internal error"}}),
            SimpleNamespace(
                parsed=GenerationResult.model_validate_json(valid_json),
                text=None,
                candidates=[SimpleNamespace(finish_reason="STOP")],
            ),
        ]
    )
    gen_500 = GeminiCardGenerator(
        api_key="dummy-key",
        model="gemini-3.5-flash-lite",
        fallback_models=["gemini-3.1-flash-lite"],
        client=SimpleNamespace(
            aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_500_then_ok))
        ),
    )
    res_500 = await gen_500.generate(text="stubble", forced_language="en")
    assert len(res_500.cards) == 1
    assert mock_500_then_ok.await_count == 2

    # 3. finish_reason == MAX_TOKENS returns friendly PT-BR error
    gen_max_tokens = GeminiCardGenerator(
        api_key="dummy-key",
        model="gemini-3.5-flash-lite",
        fallback_models=[],
        client=SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=AsyncMock(
                        return_value=SimpleNamespace(
                            parsed=None,
                            text='{"language": "en", "cards": [',
                            candidates=[SimpleNamespace(finish_reason="MAX_TOKENS")],
                        )
                    )
                )
            )
        ),
    )
    with pytest.raises(CardGenerationError) as max_exc:
        await gen_max_tokens.generate(text="stubble")
    msg_lower = str(max_exc.value).lower()
    assert "longo" in msg_lower or "divida" in msg_lower or "menor" in msg_lower

    # 4. Technical Pydantic ValidationError details are sanitized (no raw traceback/schema dump)
    gen_bad_pydantic = GeminiCardGenerator(
        api_key="dummy-key",
        model="gemini-3.5-flash-lite",
        fallback_models=[],
        client=SimpleNamespace(
            aio=SimpleNamespace(
                models=SimpleNamespace(
                    generate_content=AsyncMock(
                        return_value=SimpleNamespace(
                            parsed=None,
                            text='{"language": "en", "cards": [{"front": ""}]}',
                            candidates=[SimpleNamespace(finish_reason="STOP")],
                        )
                    )
                )
            )
        ),
    )
    with pytest.raises(CardGenerationError) as val_exc:
        await gen_bad_pydantic.generate(text="stubble")
    assert "validation error for GenerationResult" not in str(val_exc.value)
    assert "pydantic" not in str(val_exc.value).lower()
