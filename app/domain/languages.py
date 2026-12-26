from dataclasses import dataclass


@dataclass(frozen=True)
class LanguageSpec:
    code: str
    name_pt: str
    bcp47: str
    default_chirp_voice: str
    non_latin: bool = False


SUPPORTED_LANGUAGES: dict[str, LanguageSpec] = {
    "en": LanguageSpec(
        code="en",
        name_pt="inglês",
        bcp47="en-US",
        default_chirp_voice="en-US-Chirp3-HD-Charon",
    ),
    "es": LanguageSpec(
        code="es",
        name_pt="espanhol",
        bcp47="es-ES",
        default_chirp_voice="es-ES-Chirp3-HD-Aoede",
    ),
    "fr": LanguageSpec(
        code="fr",
        name_pt="francês",
        bcp47="fr-FR",
        default_chirp_voice="fr-FR-Chirp3-HD-Aoede",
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
    ),
    "pt": LanguageSpec(
        code="pt",
        name_pt="português",
        bcp47="pt-BR",
        default_chirp_voice="pt-BR-Chirp3-HD-Aoede",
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
