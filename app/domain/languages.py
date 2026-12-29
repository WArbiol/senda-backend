from dataclasses import dataclass
from typing import Literal

from app.domain.exceptions import UnsupportedTTSLanguageError

VoiceGender = Literal["female", "male"]


@dataclass(frozen=True)
class LanguageSpec:
    code: str
    name_pt: str
    bcp47: str
    default_chirp_voice: str
    non_latin: bool = False
    kokoro_lang: str | None = None
    kokoro_female_voice: str | None = None
    kokoro_male_voice: str | None = None


SUPPORTED_LANGUAGES: dict[str, LanguageSpec] = {
    "en": LanguageSpec(
        code="en",
        name_pt="inglês",
        bcp47="en-US",
        default_chirp_voice="en-US-Chirp3-HD-Charon",
        kokoro_lang="en-us",
        kokoro_female_voice="af_heart",
        kokoro_male_voice="am_michael",
    ),
    "es": LanguageSpec(
        code="es",
        name_pt="espanhol",
        bcp47="es-ES",
        default_chirp_voice="es-ES-Chirp3-HD-Aoede",
        kokoro_lang="es",
        kokoro_female_voice="ef_dora",
        kokoro_male_voice="em_alex",
    ),
    "fr": LanguageSpec(
        code="fr",
        name_pt="francês",
        bcp47="fr-FR",
        default_chirp_voice="fr-FR-Chirp3-HD-Aoede",
        kokoro_lang="fr-fr",
        kokoro_female_voice="ff_siwis",
        kokoro_male_voice="ff_siwis",
    ),
    "de": LanguageSpec(
        code="de",
        name_pt="alemão",
        bcp47="de-DE",
        default_chirp_voice="de-DE-Chirp3-HD-Charon",
    ),
    "it": LanguageSpec(
        code="it",
        name_pt="italiano",
        bcp47="it-IT",
        default_chirp_voice="it-IT-Chirp3-HD-Aoede",
        kokoro_lang="it",
        kokoro_female_voice="if_sara",
        kokoro_male_voice="im_nicola",
    ),
    "pt": LanguageSpec(
        code="pt",
        name_pt="português",
        bcp47="pt-BR",
        default_chirp_voice="pt-BR-Chirp3-HD-Aoede",
        kokoro_lang="pt-br",
        kokoro_female_voice="pf_dora",
        kokoro_male_voice="pm_alex",
    ),
    "ja": LanguageSpec(
        code="ja",
        name_pt="japonês",
        bcp47="ja-JP",
        default_chirp_voice="ja-JP-Chirp3-HD-Aoede",
        non_latin=True,
    ),
    "ko": LanguageSpec(
        code="ko",
        name_pt="coreano",
        bcp47="ko-KR",
        default_chirp_voice="ko-KR-Chirp3-HD-Aoede",
        non_latin=True,
    ),
    "zh": LanguageSpec(
        code="zh",
        name_pt="chinês (mandarim)",
        bcp47="cmn-CN",
        default_chirp_voice="cmn-CN-Chirp3-HD-Aoede",
        non_latin=True,
    ),
    "ru": LanguageSpec(
        code="ru",
        name_pt="russo",
        bcp47="ru-RU",
        default_chirp_voice="ru-RU-Chirp3-HD-Charon",
        non_latin=True,
    ),
    "nl": LanguageSpec(
        code="nl",
        name_pt="holandês",
        bcp47="nl-NL",
        default_chirp_voice="nl-NL-Chirp3-HD-Charon",
    ),
    "ar": LanguageSpec(
        code="ar",
        name_pt="árabe",
        bcp47="ar-XA",
        default_chirp_voice="ar-XA-Chirp3-HD-Charon",
        non_latin=True,
    ),
    "general": LanguageSpec(
        code="general",
        name_pt="geral",
        bcp47="pt-BR",
        default_chirp_voice="pt-BR-Chirp3-HD-Aoede",
    ),
}

KOKORO_SUPPORTED_CODES: frozenset[str] = frozenset(
    code for code, spec in SUPPORTED_LANGUAGES.items() if spec.kokoro_lang is not None
)

KOKORO_ACTIVE_VOICES: tuple[str, ...] = tuple(
    dict.fromkeys(
        voice
        for spec in SUPPORTED_LANGUAGES.values()
        for voice in (spec.kokoro_female_voice, spec.kokoro_male_voice)
        if voice is not None
    )
)


def is_kokoro_supported(language_code: str | None) -> bool:
    spec = get_language_spec(language_code)
    return spec is not None and spec.kokoro_lang is not None


def resolve_kokoro_voice(
    language_code: str,
    *,
    gender: VoiceGender = "female",
    voice_name: str | None = None,
) -> tuple[str, str, str]:
    """Resolve (canonical_bcp47, kokoro_lang, kokoro_voice_name) for Kokoro-82M.

    Raises UnsupportedTTSLanguageError for languages outside the 5 native Kokoro
    languages (en, es, pt, fr, it). Ignores legacy non-Kokoro voice names (e.g. Chirp3).
    """
    spec = get_language_spec(language_code)
    if spec is None or spec.kokoro_lang is None or spec.kokoro_female_voice is None:
        raise UnsupportedTTSLanguageError(
            f"Idioma '{language_code}' não é suportado pelo Kokoro-82M "
            f"(suportados: {', '.join(sorted(KOKORO_SUPPORTED_CODES))}). "
            "Use o TTS nativo do dispositivo."
        )

    cleaned_voice = (voice_name or "").strip()
    allowed_for_lang = {
        v for v in (spec.kokoro_female_voice, spec.kokoro_male_voice) if v is not None
    }
    if cleaned_voice in allowed_for_lang:
        return spec.bcp47, spec.kokoro_lang, cleaned_voice

    if gender == "male" and spec.kokoro_male_voice is not None:
        return spec.bcp47, spec.kokoro_lang, spec.kokoro_male_voice
    return spec.bcp47, spec.kokoro_lang, spec.kokoro_female_voice


def normalize_lang_code(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().lower().replace("_", "-")
    if not cleaned or cleaned == "auto":
        return None
    if cleaned == "general":
        return "general"
    if cleaned.startswith("cmn"):
        return "zh"
    prefix = cleaned.split("-")[0]
    if prefix in SUPPORTED_LANGUAGES:
        return prefix
    return prefix[:8]


def get_language_spec(code: str | None) -> LanguageSpec | None:
    normalized = normalize_lang_code(code)
    if normalized is None:
        return None
    return SUPPORTED_LANGUAGES.get(normalized)


def resolve_language_name_pt(code: str) -> str:
    spec = get_language_spec(code)
    if spec is not None:
        return f"{spec.name_pt} (`{spec.code}`)"
    return f"`{code}`"


def resolve_default_chirp_voice(
    language_code: str,
    *,
    default_voice_es: str = "es-ES-Chirp3-HD-Aoede",
    default_voice_en: str = "en-US-Chirp3-HD-Charon",
) -> str:
    normalized = normalize_lang_code(language_code) or "en"
    if normalized == "es":
        return default_voice_es
    if normalized == "en":
        return default_voice_en
    spec = SUPPORTED_LANGUAGES.get(normalized)
    if spec is not None:
        return spec.default_chirp_voice
    return default_voice_en
