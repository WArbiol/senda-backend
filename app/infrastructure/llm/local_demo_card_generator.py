import re

from app.application.gateways import CardGenerator
from app.domain.cards import CardStyle, ExamplePair, Flashcard, GenerationResult
from app.domain.languages import normalize_lang_code

_WHATSAPP_BRACKET_RE = re.compile(
    r"^\[\d{1,2}:\d{2}(?::\d{2})?,\s*\d{1,2}/\d{1,2}/\d{2,4}\]\s*[^:]+:\s*"
)
_WHATSAPP_DASH_RE = re.compile(
    r"^\d{1,2}/\d{1,2}/\d{2,4},?\s+\d{1,2}:\d{2}(?:\s*[APap][Mm])?\s*-\s*[^:]+:\s*"
)
_INLINE_QUESTION_RE = re.compile(r"\(([^()]*\?)\)")

_SPANISH_HINTS = {
    "el",
    "la",
    "los",
    "las",
    "un",
    "una",
    "con",
    "para",
    "por",
    "pero",
    "muy",
    "más",
    "hay",
    "están",
    "está",
    "tengo",
    "vacantes",
    "subtitulo",
    "subtítulos",
    "empleo",
    "almohada",
    "postularse",
    "puesto",
    "trabajo",
    "mañana",
    "noche",
    "calma",
    "palabra",
    "camino",
    "senda",
    "entrevista",
    "empresa",
    "película",
    "español",
}
_ENGLISH_HINTS = {
    "the",
    "and",
    "was",
    "were",
    "have",
    "has",
    "had",
    "she",
    "he",
    "they",
    "her",
    "his",
    "with",
    "from",
    "that",
    "this",
    "there",
    "tightly",
    "stubble",
    "beard",
    "clutch",
    "clutching",
    "attic",
    "upstairs",
    "frame",
    "bag",
    "days",
    "two",
    "very",
    "about",
}

_CURATED_CARDS: dict[str, dict[str, object]] = {
    "stubble": {
        "lang": "en",
        "front": "Barba por fazer / Barba rala",
        "word": ["Stubble", "≠ beard (barba cheia e crescida)"],
        "note": "Diferenciado de 'beard' (barba cheia).",
        "examples": [
            ("He had two days of stubble.", "Ele estava com dois dias de barba por fazer."),
            (
                "His chin was rough with dark stubble.",
                "O queixo dele estava áspero com uma barba rala escura.",
            ),
            (
                "She liked the look of his short stubble.",
                "Ela gostava do visual da barba por fazer dele.",
            ),
            (
                "He decided to shave off his stubble before the interview.",
                "Ele decidiu raspar a barba por fazer antes da entrevista.",
            ),
            (
                "After a long flight, he looked tired and covered in stubble.",
                "Depois de um voo longo, ele parecia cansado e com a barba por fazer.",
            ),
        ],
    },
    "clutch": {
        "lang": "en",
        "front": "Agarrar (com força) / Segurar firme",
        "word": ["Clutch / Clutching", "Também: embreagem (do carro)"],
        "note": "Inclui o sentido comum de embreagem como linha extra.",
        "examples": [
            ("She was clutching her bag tightly.", "Ela estava segurando a bolsa com força."),
            (
                "He clutched the railing to keep from falling.",
                "Ele se agarrou ao corrimão para não cair.",
            ),
            (
                "The child clutched her mother's hand in the crowd.",
                "A criança segurou firme a mão da mãe no meio da multidão.",
            ),
            (
                "Don't forget to press the clutch before shifting gears.",
                "Não esqueça de pisar na embreagem antes de trocar de marcha.",
            ),
            (
                "She clutched the letter to her chest and smiled.",
                "Ela apertou a carta contra o peito e sorriu.",
            ),
        ],
    },
    "attic": {
        "lang": "en",
        "front": "Sótão",
        "word": ["Attic"],
        "note": None,
        "examples": [
            ("There is an attic upstairs.", "Tem um sótão lá em cima."),
            (
                "We stored the old photo albums in the attic.",
                "Guardamos os álbuns de fotos antigos no sótão.",
            ),
            ("The attic gets really hot in the summer.", "O sótão fica muito quente no verão."),
            (
                "They converted the dusty attic into a quiet study.",
                "Eles transformaram o sótão empoeirado em um escritório silencioso.",
            ),
            (
                "I heard footsteps coming from the attic last night.",
                "Ouvi passos vindo do sótão ontem à noite.",
            ),
        ],
    },
    "vacantes": {
        "lang": "es",
        "front": "Vagas (de emprego)",
        "word": ["Vacantes", "Singular: una vacante"],
        "note": "Frente ajustada para o sentido de vagas de emprego.",
        "examples": [
            (
                "La empresa abrió tres vacantes esta semana.",
                "A empresa abriu três vagas esta semana.",
            ),
            (
                "¿Todavía hay vacantes para el equipo de diseño?",
                "Ainda há vagas para a equipe de design?",
            ),
            (
                "Me postulé a una de las vacantes que publicaron ayer.",
                "Me candidatei a uma das vagas que publicaram ontem.",
            ),
            (
                "Cubrieron todas las vacantes antes de fin de mes.",
                "Eles preencheram todas as vagas antes do fim do mês.",
            ),
            (
                "Puedes consultar las vacantes disponibles en nuestra página web.",
                "Você pode conferir as vagas disponíveis no nosso site.",
            ),
        ],
    },
    "subtitulo": {
        "lang": "es",
        "front": "Legendas",
        "word": ["Subtítulos", "Singular: subtítulo"],
        "note": "Grafia corrigida de 'subtitulo' para 'Subtítulos'.",
        "examples": [
            (
                "Prefiero ver películas en español con subtítulos.",
                "Prefiro assistir filmes em espanhol com legendas.",
            ),
            (
                "¿Puedes activar los subtítulos, por favor?",
                "Você pode ativar as legendas, por favor?",
            ),
            (
                "Los subtítulos estaban desincronizados con el audio.",
                "As legendas estavam fora de sincronia com o áudio.",
            ),
            (
                "Sin subtítulos todavía me cuesta entender algunos acentos.",
                "Sem legendas ainda tenho dificuldade para entender alguns sotaques.",
            ),
            (
                "La serie tiene subtítulos en portugués y en español.",
                "A série tem legendas em português e em espanhol.",
            ),
        ],
    },
    "subtitulos": {
        "lang": "es",
        "front": "Legendas",
        "word": ["Subtítulos", "Singular: subtítulo"],
        "note": None,
        "examples": [
            (
                "Prefiero ver películas en español con subtítulos.",
                "Prefiro assistir filmes em espanhol com legendas.",
            ),
            (
                "¿Puedes activar los subtítulos, por favor?",
                "Você pode ativar as legendas, por favor?",
            ),
            (
                "Los subtítulos estaban desincronizados con el audio.",
                "As legendas estavam fora de sincronia com o áudio.",
            ),
            (
                "Sin subtítulos todavía me cuesta entender algunos acentos.",
                "Sem legendas ainda tenho dificuldade para entender alguns sotaques.",
            ),
            (
                "La serie tiene subtítulos en portugués y en español.",
                "A série tem legendas em português e em español.",
            ),
        ],
    },
}


def _strip_whatsapp_prefix(line: str) -> str:
    cleaned = _WHATSAPP_BRACKET_RE.sub("", line.strip())
    cleaned = _WHATSAPP_DASH_RE.sub("", cleaned)
    return cleaned.strip()


_FRENCH_HINTS = {
    "bonjour",
    "merci",
    "avec",
    "pour",
    "dans",
    "mais",
    "très",
    "toujours",
    "maison",
    "travail",
    "aujourd'hui",
    "demain",
    "français",
}
_GERMAN_HINTS = {
    "und",
    "nicht",
    "ich",
    "wir",
    "haben",
    "sein",
    "danke",
    "bitte",
    "arbeit",
    "deutsch",
    "heute",
    "morgen",
    "zeit",
}
_ITALIAN_HINTS = {
    "ciao",
    "grazie",
    "perché",
    "sempre",
    "molto",
    "lavoro",
    "domani",
    "oggi",
    "italiano",
    "buongiorno",
}


def _detect_language(text: str, forced_language: str | None) -> str:
    norm_forced = normalize_lang_code(forced_language)
    if norm_forced:
        return norm_forced

    # Non-Latin script detection first
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\uac00-\ud7af]", text):
        return "ko"
    if re.search(r"[\u4e00-\u9fff]", text):
        return "zh"
    if re.search(r"[\u0400-\u04ff]", text):
        return "ru"
    if re.search(r"[\u0600-\u06ff]", text):
        return "ar"

    lowered = text.lower()
    scores = {"es": 0, "en": 0, "fr": 0, "de": 0, "it": 0}

    if any(ch in lowered for ch in "¿¡ñ"):
        scores["es"] += 4
    if any(ch in lowered for ch in "ßäöü"):
        scores["de"] += 4
    if any(ch in lowered for ch in "œçêèàù"):
        scores["fr"] += 3

    tokens = re.findall(r"[a-zA-ZÀ-ÿß]+", lowered)
    for tok in tokens:
        if tok in _SPANISH_HINTS:
            scores["es"] += 2
        if tok in _ENGLISH_HINTS:
            scores["en"] += 2
        if tok in _FRENCH_HINTS:
            scores["fr"] += 3
        if tok in _GERMAN_HINTS:
            scores["de"] += 3
        if tok in _ITALIAN_HINTS:
            scores["it"] += 3
        if tok.endswith(("ción", "sión", "mente", "dad", "ando", "iendo")):
            scores["es"] += 1
        if tok.endswith(("ing", "tion", "ed", "ly", "ness")):
            scores["en"] += 1

    best_lang = max(scores, key=lambda k: scores[k])
    return best_lang if scores[best_lang] > 0 else "en"


def _is_sentence(line: str) -> bool:
    words = line.split()
    return len(words) >= 4 or line.endswith((".", "!", "?"))


def _answer_inline_question(word: str, question: str) -> str:
    q_low = question.lower()
    w_low = word.lower()
    if "beard" in q_low or "stubble" in w_low:
        return (
            "Sobre sua dúvida: 'beard' é a barba cheia e crescida, enquanto 'stubble' "
            "é a barba por fazer (aqueles pelos curtos de 1 a 3 dias sem barbear)."
        )
    return (
        f"Sobre '{word}' ({question.strip()}): o uso varia conforme o contexto; "
        "incluímos a diferença principal e 5 frases naturais para fixar o sentido."
    )


def _normalize_lookup_key(raw: str) -> str:
    first = re.split(r"[/,]", raw)[0].strip().lower()
    first = (
        first.replace("á", "a")
        .replace("é", "e")
        .replace("í", "i")
        .replace("ó", "o")
        .replace("ú", "u")
    )
    return re.sub(r"[^a-z]", "", first)


def _build_generic_examples(
    word: str,
    lang: str,
    user_example: str | None = None,
) -> list[ExamplePair]:
    base = re.split(r"[/,]", word)[0].strip()
    lower = base.lower()

    if lang == "es":
        generated = [
            ExamplePair(
                target=f"Hoy escuché la palabra «{lower}» durante la conversación.",
                translation=f"Hoje ouvi a palavra '{lower}' durante a conversa.",
            ),
            ExamplePair(
                target=f"¿Cómo usarías «{lower}» en una frase cotidiana?",
                translation=f"Como você usaria '{lower}' em uma frase do dia a dia?",
            ),
            ExamplePair(
                target=f"Anoté «{lower}» en mi cuaderno para repasarlo mañana.",
                translation=f"Anotei '{lower}' no meu caderno para revisar amanhã.",
            ),
            ExamplePair(
                target=f"Con un poco de práctica, «{lower}» sale de forma muy natural.",
                translation=f"Com um pouco de prática, '{lower}' sai de forma bem natural.",
            ),
            ExamplePair(
                target=f"¡Qué buena expresión es «{lower}» en este contexto!",
                translation=f"Que boa expressão é '{lower}' neste contexto!",
            ),
        ]
    elif lang == "fr":
        generated = [
            ExamplePair(
                target=f"J'ai entendu le mot « {lower} » dans une conversation aujourd'hui.",
                translation=f"Ouvi a palavra '{lower}' em uma conversa hoje.",
            ),
            ExamplePair(
                target=f"Comment utiliserais-tu « {lower} » dans une phrase simple ?",
                translation=f"Como você usaria '{lower}' em uma frase simples?",
            ),
            ExamplePair(
                target=f"Elle a noté « {lower} » dans son carnet pour le réviser demain.",
                translation=f"Ela anotou '{lower}' no caderno para revisar amanhã.",
            ),
            ExamplePair(
                target=f"Avec un peu de pratique, « {lower} » devient très naturel.",
                translation=f"Com um pouco de prática, '{lower}' fica bem natural.",
            ),
            ExamplePair(
                target=f"Cette phrase emploie « {lower} » dans un contexte courant.",
                translation=f"Essa frase usa '{lower}' em um contexto comum.",
            ),
        ]
    elif lang == "ja":
        generated = [
            ExamplePair(
                target=f"今日の会話で「{base}」という言葉を聞きました。",
                translation=f"Ouvi a palavra '{base}' na conversa de hoje.",
            ),
            ExamplePair(
                target=f"「{base}」を使って短い文を作ってみましょう。",
                translation=f"Vamos tentar criar uma frase curta usando '{base}'.",
            ),
            ExamplePair(
                target=f"忘れないように「{base}」をノートに書きました。",
                translation=f"Anotei '{base}' no caderno para não esquecer.",
            ),
            ExamplePair(
                target=f"毎日少しずつ練習すると「{base}」が自然に使えるようになります。",
                translation=f"Praticando um pouco todo dia, '{base}' sai naturalmente.",
            ),
            ExamplePair(
                target=f"この場面では「{base}」を使うのが自然です。",
                translation=f"Nesta situação, é natural usar '{base}'.",
            ),
        ]
    else:
        generated = [
            ExamplePair(
                target=f"I heard someone use '{lower}' in a conversation today.",
                translation=f"Ouvi alguém usar '{lower}' em uma conversa hoje.",
            ),
            ExamplePair(
                target=f"Could you give me another example with '{lower}'?",
                translation=f"Você poderia me dar outro exemplo com '{lower}'?",
            ),
            ExamplePair(
                target=f"She wrote '{lower}' down so she wouldn't forget it.",
                translation=f"Ela anotou '{lower}' para não esquecer.",
            ),
            ExamplePair(
                target=f"Once you recognize '{lower}', you start noticing it everywhere.",
                translation=f"Quando você reconhece '{lower}', começa a notar em todo lugar.",
            ),
            ExamplePair(
                target=f"That sentence uses '{lower}' in a very natural way.",
                translation=f"Essa frase usa '{lower}' de um jeito bem natural.",
            ),
        ]

    if user_example:
        sentence = user_example.strip()
        if sentence and sentence[-1] not in ".!?。":
            sentence = f"{sentence}."
        first_translation = (
            f"Exemplo original do usuário usando '{lower}'."
            if lang == "en"
            else f"Exemplo original do usuário com '{lower}'."
        )
        generated[0] = ExamplePair(target=sentence, translation=first_translation)

    return generated[:5]


def _apply_style_to_card(
    card: Flashcard,
    *,
    lang: str,
    source_language: str,
    card_style: CardStyle,
) -> Flashcard:
    is_monolingual = card_style == "monolingual" or (lang == source_language)
    base_word = re.split(r"[/,]", card.word[0])[0].strip()

    if card_style == "cloze":
        first_sentence = card.examples[0].target
        pattern = re.compile(re.escape(base_word), re.IGNORECASE)
        if pattern.search(first_sentence):
            cloze_front = pattern.sub(lambda m: f"[{m.group(0)}]", first_sentence, count=1)
        else:
            cloze_front = f"{first_sentence} [{base_word}]"
        extra_lines = list(card.word)
        if card.front not in extra_lines:
            extra_lines.insert(1, card.front)
        return card.model_copy(update={"front": cloze_front, "word": extra_lines})

    if is_monolingual:
        mono_front = f"Expression meaning: {card.word[0].lower()} (in context)"
        return card.model_copy(update={"front": mono_front})

    return card


def _build_card_for_item(
    headword: str,
    lang: str,
    front_hint: str | None = None,
    user_example: str | None = None,
    question: str | None = None,
    source_language: str = "pt",
    card_style: CardStyle = "standard",
) -> Flashcard:
    key = _normalize_lookup_key(headword)
    curated = _CURATED_CARDS.get(key)
    if curated is not None:
        examples_raw: list[tuple[str, str]] = curated["examples"]  # type: ignore[assignment]
        examples = [ExamplePair(target=t, translation=tr) for t, tr in examples_raw]
        if user_example:
            sent = user_example.strip()
            if sent and sent[-1] not in ".!?。":
                sent = f"{sent}."
            if sent.lower() != examples[0].target.lower():
                examples[0] = ExamplePair(target=sent, translation=examples[0].translation)

        word_lines = list(curated["word"])  # type: ignore[arg-type]
        if "/" in headword and "/" not in word_lines[0]:
            word_lines[0] = " / ".join(
                p.strip().capitalize() for p in headword.split("/") if p.strip()
            )

        front = str(curated["front"])
        note = curated["note"]
        base_card = Flashcard(
            front=front,
            word=word_lines,
            examples=examples,
            adjustment_note=str(note) if note else None,
        )
        return _apply_style_to_card(
            base_card,
            lang=lang,
            source_language=source_language,
            card_style=card_style,
        )

    display_word = (
        headword.strip()
        if lang in ("ja", "ko", "zh", "ar")
        else " / ".join(p.strip().capitalize() for p in headword.split("/") if p.strip())
    )
    front = (
        front_hint.strip().capitalize()
        if front_hint and front_hint.strip()
        else f"Tradução contextual de {display_word}"
    )
    word_lines = [display_word]
    if question:
        word_lines.append("Nota: verifique a nuance explicada acima")

    examples = _build_generic_examples(display_word, lang=lang, user_example=user_example)
    base_card = Flashcard(
        front=front,
        word=word_lines,
        examples=examples,
        adjustment_note="Gerado em modo local demo (configure GEMINI_API_KEY para IA Gemini)."
        if not front_hint
        else None,
    )
    return _apply_style_to_card(
        base_card,
        lang=lang,
        source_language=source_language,
        card_style=card_style,
    )


class LocalDemoCardGenerator(CardGenerator):
    """Smart deterministic dev fallback when GEMINI_API_KEY is not configured."""

    @property
    def mode_name(self) -> str:
        return "local_demo"

    async def generate(
        self,
        text: str = "",
        image_bytes: bytes | None = None,
        image_mime_type: str | None = None,
        forced_language: str | None = None,
        source_language: str = "pt",
        card_style: CardStyle = "standard",
    ) -> GenerationResult:
        cleaned_text = text.strip()
        norm_source = normalize_lang_code(source_language) or "pt"
        lang = _detect_language(cleaned_text, forced_language)

        if not cleaned_text and image_bytes:
            demo_word = "Vacantes" if lang == "es" else "Stubble"
            card = _build_card_for_item(
                demo_word,
                lang=lang,
                source_language=norm_source,
                card_style=card_style,
            )
            return GenerationResult(
                language=lang,
                cards=[card],
                user_questions_answers=[],
            )

        raw_lines = [
            _strip_whatsapp_prefix(line)
            for line in cleaned_text.splitlines()
            if _strip_whatsapp_prefix(line)
        ]

        cards: list[Flashcard] = []
        qa_answers: list[str] = []

        idx = 0
        while idx < len(raw_lines):
            line = raw_lines[idx]

            # CSV format: front,target or front;target
            if ("," in line or ";" in line or "\t" in line) and not _INLINE_QUESTION_RE.search(
                line
            ):
                sep = "\t" if "\t" in line else (";" if ";" in line else ",")
                parts = [p.strip() for p in line.split(sep)]
                if len(parts) >= 2 and parts[1]:
                    front_hint = parts[0] or None
                    target_word = parts[1]
                    cards.append(
                        _build_card_for_item(
                            target_word,
                            lang=lang,
                            front_hint=front_hint,
                            source_language=norm_source,
                            card_style=card_style,
                        )
                    )
                    idx += 1
                    continue

            # Extract optional inline question e.g. stubble (Barba não era beard?)
            q_match = _INLINE_QUESTION_RE.search(line)
            question: str | None = None
            if q_match:
                question = q_match.group(1).strip()
                line = _INLINE_QUESTION_RE.sub("", line).strip()

            if not line:
                idx += 1
                continue

            # Look ahead: if next line looks like a full sentence, attach as user's example
            user_example: str | None = None
            if idx + 1 < len(raw_lines):
                nxt = raw_lines[idx + 1]
                if (
                    _is_sentence(nxt)
                    and not _INLINE_QUESTION_RE.search(nxt)
                    and "," not in nxt
                    and ";" not in nxt
                ):
                    user_example = nxt
                    idx += 1

            if question:
                qa_answers.append(_answer_inline_question(line, question))

            cards.append(
                _build_card_for_item(
                    headword=line,
                    lang=lang,
                    user_example=user_example,
                    question=question,
                    source_language=norm_source,
                    card_style=card_style,
                )
            )
            idx += 1

        return GenerationResult(
            language=lang,
            cards=cards,
            user_questions_answers=qa_answers,
        )

    async def edit(
        self,
        current_cards: list[Flashcard],
        language: str,
        instruction: str,
        source_language: str = "pt",
        card_style: CardStyle = "standard",
    ) -> GenerationResult:
        updated = [card.model_copy(deep=True) for card in current_cards]
        inst_low = instruction.lower()

        # Remove card N
        remove_match = re.search(
            r"(?:remover|remove|apaga|apagar|exclui|excluir)\s+(?:o\s+)?(?:card|cart[aã]o)\s*(\d+)",
            inst_low,
        )
        if remove_match and len(updated) > 1:
            target_idx = int(remove_match.group(1)) - 1
            if 0 <= target_idx < len(updated):
                updated.pop(target_idx)
                return GenerationResult(language=language, cards=updated, user_questions_answers=[])

        # Swap example N (optionally of card M)
        ex_match = re.search(
            r"(?:troca|trocar|muda|mudar|substitu[ia])\s+(?:o\s+)?exemplo\s*(\d+)", inst_low
        )
        if ex_match:
            ex_idx = int(ex_match.group(1)) - 1
            card_match = re.search(r"(?:card|cart[aã]o)\s*(\d+)", inst_low)
            card_idx = (int(card_match.group(1)) - 1) if card_match else 0
            if 0 <= card_idx < len(updated) and 0 <= ex_idx < 5:
                card = updated[card_idx]
                base_word = re.split(r"[/,]", card.word[0])[0].strip().lower()
                if language == "es":
                    new_ex = ExamplePair(
                        target=(
                            f"En la reunión de hoy volvimos a usar «{base_word}» "
                            "con mucha claridad."
                        ),
                        translation=(
                            f"Na reunião de hoje voltamos a usar '{base_word}' "
                            "com muita clareza."
                        ),
                    )
                else:
                    new_ex = ExamplePair(
                        target=(
                            f"During today's chat, '{base_word}' came up "
                            "in a much clearer context."
                        ),
                        translation=(
                            f"Durante a conversa de hoje, '{base_word}' surgiu "
                            "em um contexto bem mais claro."
                        ),
                    )
                card.examples[ex_idx] = new_ex
                card.adjustment_note = f"Exemplo {ex_idx + 1} substituído conforme solicitado."
                return GenerationResult(language=language, cards=updated, user_questions_answers=[])

        # Informal register adjustment
        if "informal" in inst_low:
            for card in updated:
                if not any("informal" in line.lower() for line in card.word):
                    card.word.append("(informal)")
                card.adjustment_note = "Registro ajustado para tom mais informal."
            return GenerationResult(language=language, cards=updated, user_questions_answers=[])

        # Generic note adjustment
        for card in updated:
            card.adjustment_note = f"Ajuste aplicado: {instruction.strip()}"

        return GenerationResult(language=language, cards=updated, user_questions_answers=[])
