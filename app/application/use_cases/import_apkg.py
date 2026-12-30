import html
import io
import json
import re
import sqlite3
import tempfile
import uuid
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import zstandard
from pydantic import BaseModel

from app.application.gateways import SyncStore
from app.domain.exceptions import CardGenerationError
from app.domain.languages import resolve_default_chirp_voice
from app.domain.media import extract_apkg_media_map, extract_first_image_from_html
from app.domain.sync import SyncMutation
from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore

_SOUND_RE = re.compile(r"\[sound:[^\]]+\]")
_DIV_BR_RE = re.compile(r"<div[^>]*>\s*<br\s*/?>\s*</div>", re.IGNORECASE)
_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_BLOCK_END_RE = re.compile(r"</(?:div|p|li)>", re.IGNORECASE)
_BLOCK_START_RE = re.compile(r"<(?:div|p|li)[^>]*>", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]+>")
_DIVIDER_RE = re.compile(r"^[_—–\-=*·\s]+$")
MAX_SQLITE_BYTES = 150 * 1024 * 1024


class ApkgImportSampleCard(BaseModel):
    front: str
    word: str
    notes: list[str]
    examples_count: int


class ApkgImportResponse(BaseModel):
    deck_id: str
    deck_name: str
    target_lang: str
    notes_count: int
    cards_count: int
    examples_count: int
    revlogs_count: int
    imported_to_cloud: bool
    sample_cards: list[ApkgImportSampleCard]


def _html_to_blocks(raw: str) -> list[str]:
    text = _SOUND_RE.sub("", raw)
    text = _DIV_BR_RE.sub("\n\n", text)
    text = _BR_RE.sub("\n", text)
    text = _BLOCK_END_RE.sub("\n", text)
    text = _BLOCK_START_RE.sub("\n", text)
    text = _TAG_RE.sub("", text)
    text = html.unescape(text).replace("\xa0", " ").replace("\r\n", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    blocks: list[str] = []
    cur: list[str] = []
    for line in lines:
        if line == "":
            if cur:
                joined = "\n".join(cur)
                if not _DIVIDER_RE.match(joined):
                    blocks.append(joined)
                cur = []
        elif not _DIVIDER_RE.match(line):
            cur.append(line)
    if cur:
        joined = "\n".join(cur)
        if not _DIVIDER_RE.match(joined):
            blocks.append(joined)
    return blocks


def _is_paren_block(block: str) -> bool:
    trimmed = block.strip()
    return trimmed.startswith("(") and len(trimmed) > 4 and (
        trimmed.endswith(")") or len(trimmed) > 20
    )


def _strip_parens(block: str) -> str:
    trimmed = block.strip()
    if trimmed.startswith("("):
        trimmed = trimmed[1:]
    if trimmed.endswith(")"):
        trimmed = trimmed[:-1]
    return trimmed.strip()


def _clean_bullet(text: str) -> str:
    return re.sub(r"^[•\-–]\s*", "", text.strip()).strip()


def parse_anki_note_fields(deck_name: str, raw_front: str, raw_back: str) -> dict[str, Any]:
    f0_blocks = _html_to_blocks(raw_front)
    f1_blocks = _html_to_blocks(raw_back)

    front = " · ".join(b.replace("\n", " ") for b in f0_blocks) if f0_blocks else ""

    # Front has headword + examples, Back has translations (e.g. "To Whimper", "To whine")
    if len(f0_blocks) >= 3 and len(f1_blocks) >= 2:
        word_line = f0_blocks[0].split("\n")[0].strip()
        target_sentences = [_clean_bullet(b.replace("\n", " ")) for b in f0_blocks[1:]]
        if (
            not _is_paren_block(f1_blocks[0])
            and len(f1_blocks[0]) <= 60
            and len(f1_blocks) - 1 == len(target_sentences)
        ):
            front_meaning = f1_blocks[0].replace("\n", " ").strip()
            translations = [_strip_parens(b.replace("\n", " ")) for b in f1_blocks[1:]]
        elif len(f1_blocks) == len(target_sentences):
            front_meaning = _strip_parens(f1_blocks[0].replace("\n", " "))
            translations = [_strip_parens(b.replace("\n", " ")) for b in f1_blocks]
        else:
            front_meaning = _strip_parens(f1_blocks[0].replace("\n", " "))
            translations = [_strip_parens(b.replace("\n", " ")) for b in f1_blocks[1:]]
        examples = [
            (sent, translations[i] if i < len(translations) else "")
            for i, sent in enumerate(target_sentences)
        ]
        return {"front": front_meaning, "word": word_line, "notes": [], "examples": examples}

    if not f1_blocks:
        return {"front": front, "word": "", "notes": [], "examples": []}

    head_lines = [line.strip() for line in f1_blocks[0].split("\n") if line.strip()]
    word = head_lines[0] if head_lines else ""
    notes = head_lines[1:] if len(head_lines) > 1 else []
    rest = f1_blocks[1:]

    if not rest:
        return {"front": front, "word": word, "notes": notes, "examples": []}

    # Short glossary annotations (e.g. Falsos Cognatos "pelirrojo: ruivo") stay as notes
    if "cognato" in deck_name.lower() and all(":" in b and len(b) < 90 for b in rest):
        for b in rest:
            for line in b.split("\n"):
                if line.strip():
                    notes.append(line.strip())
        return {"front": front, "word": word, "notes": notes, "examples": []}

    # Interleaved pattern: Sentence, (Translation), Sentence, (Translation)
    has_interleaved = (
        len(rest) >= 2
        and not _is_paren_block(rest[0])
        and _is_paren_block(rest[1])
        and (len(rest) == 2 or not _is_paren_block(rest[2]))
    )
    if has_interleaved:
        examples: list[tuple[str, str]] = []
        idx = 0
        while idx < len(rest):
            sentence = _clean_bullet(rest[idx].replace("\n", " "))
            translation = ""
            if idx + 1 < len(rest) and _is_paren_block(rest[idx + 1]):
                translation = _strip_parens(rest[idx + 1].replace("\n", " "))
                idx += 2
            else:
                idx += 1
            if sentence:
                examples.append((sentence, translation))
        return {"front": front, "word": word, "notes": notes, "examples": examples}

    # Standard pattern: N sentences followed by N trailing (translations)
    paren_tail_start = len(rest)
    while paren_tail_start > 0 and _is_paren_block(rest[paren_tail_start - 1]):
        paren_tail_start -= 1

    if 0 < paren_tail_start < len(rest):
        sentence_blocks = rest[:paren_tail_start]
        trans_blocks = [_strip_parens(b.replace("\n", " ")) for b in rest[paren_tail_start:]]
    else:
        sentence_blocks = rest
        trans_blocks = []

    examples = [
        (_clean_bullet(b.replace("\n", " ")), trans_blocks[i] if i < len(trans_blocks) else "")
        for i, b in enumerate(sentence_blocks)
    ]
    return {"front": front, "word": word, "notes": notes, "examples": examples}


def _detect_deck_language(deck_name: str, parsed_notes: list[dict[str, Any]]) -> str:
    lower_name = deck_name.lower()
    if any(k in lower_name for k in ("español", "espanhol", "revisión", "spanish")):
        return "es"
    if any(k in lower_name for k in ("français", "francês", "french")):
        return "fr"
    if any(k in lower_name for k in ("deutsch", "alemão", "german")):
        return "de"
    if any(k in lower_name for k in ("italiano", "italian")):
        return "it"
    if any(k in lower_name for k in ("japonês", "japanese", "日本語")):
        return "ja"

    sample = " ".join(
        f"{n['front']} {n['word']} " + " ".join(s for s, _ in n["examples"][:2])
        for n in parsed_notes[:25]
    ).lower()
    es_score = sum(
        1 for tok in ("¿", "¡", "ñ", " el ", " la ", " los ", " las ", " para ", " por ")
        if tok in sample
    )
    en_score = sum(
        1 for tok in (" the ", " and ", " with ", " was ", " his ", " her ", " that ", " to ")
        if tok in sample
    )
    return "es" if es_score > en_score else "en"


def _read_stream_limited(stream: Any, max_bytes: int, error_message: str) -> bytes:
    buf = bytearray()
    while True:
        chunk = stream.read(1024 * 1024)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > max_bytes:
            raise CardGenerationError(error_message)
    return bytes(buf)


def _extract_sqlite_bytes(apkg_bytes: bytes) -> bytes:
    try:
        with zipfile.ZipFile(io.BytesIO(apkg_bytes), "r") as zf:
            names = set(zf.namelist())
            if "collection.anki21b" in names:
                dctx = zstandard.ZstdDecompressor()
                with (
                    zf.open("collection.anki21b", "r") as raw_stream,
                    dctx.stream_reader(raw_stream) as reader,
                ):
                    return _read_stream_limited(
                        reader,
                        MAX_SQLITE_BYTES,
                        "Banco collection.anki21b excede o limite de 150 MB descomprimido.",
                    )
            if "collection.anki21" in names:
                with zf.open("collection.anki21", "r") as stream:
                    return _read_stream_limited(
                        stream,
                        MAX_SQLITE_BYTES,
                        "Banco collection.anki21 excede o limite de 150 MB descomprimido.",
                    )
            if "collection.anki2" in names:
                with zf.open("collection.anki2", "r") as stream:
                    return _read_stream_limited(
                        stream,
                        MAX_SQLITE_BYTES,
                        "Banco collection.anki2 excede o limite de 150 MB descomprimido.",
                    )
    except zipfile.BadZipFile as exc:
        raise CardGenerationError("Arquivo .apkg inválido ou corrompido.") from exc
    except zstandard.ZstdError as exc:
        raise CardGenerationError("Falha ao descomprimir collection.anki21b do .apkg.") from exc
    raise CardGenerationError(
        "Arquivo .apkg inválido: nenhum banco collection.anki2/anki21/anki21b encontrado."
    )


def _extract_deck_name_from_sqlite(cur: sqlite3.Cursor, fallback_name: str) -> str:
    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "decks" in tables:
        for _did, name in cur.execute("SELECT id, name FROM decks"):
            cleaned = str(name or "").strip()
            if cleaned and cleaned.lower() != "default":
                return cleaned
    if "col" in tables:
        row = cur.execute("SELECT decks FROM col LIMIT 1").fetchone()
        if row and row[0]:
            try:
                decks_map = json.loads(row[0])
                for meta in decks_map.values():
                    cleaned = str(meta.get("name") or "").strip()
                    if cleaned and cleaned.lower() != "default":
                        return cleaned
            except (json.JSONDecodeError, AttributeError):
                pass
    return fallback_name.strip() or "Importado do Anki"


def _map_anki_state(card_type: int, queue: int) -> str:
    if card_type == 0 or queue == 0:
        return "new"
    if card_type == 1:
        return "learning"
    if card_type == 3:
        return "relearning"
    return "review"


def _map_revlog_state(rev_type: int) -> str:
    return {0: "new", 1: "learning", 2: "review", 3: "relearning"}.get(rev_type, "review")


class ImportApkgUseCase:
    def __init__(self, sync_store: SyncStore) -> None:
        self._sync_store = sync_store

    async def execute(
        self,
        *,
        apkg_bytes: bytes,
        filename: str,
        user_id: str,
        deck_name_override: str | None = None,
        access_token: str | None = None,
    ) -> ApkgImportResponse:
        if not apkg_bytes:
            raise CardGenerationError("Arquivo .apkg vazio.")

        sqlite_bytes = _extract_sqlite_bytes(apkg_bytes)
        tmp_path = Path(tempfile.mkstemp(suffix=".sqlite")[1])
        try:
            tmp_path.write_bytes(sqlite_bytes)
            conn = sqlite3.connect(tmp_path)
            cur = conn.cursor()

            fallback_name = re.sub(r"\.apkg$", "", filename, flags=re.IGNORECASE).strip()
            detected_name = _extract_deck_name_from_sqlite(cur, fallback_name)
            final_deck_name = (
                deck_name_override.strip()
                if deck_name_override and deck_name_override.strip()
                else detected_name
            )

            crt_row = cur.execute("SELECT crt FROM col LIMIT 1").fetchone()
            crt_ts = (
                int(crt_row[0])
                if crt_row and crt_row[0]
                else int(datetime.now(UTC).timestamp())
            )
            crt_dt = datetime.fromtimestamp(crt_ts, tz=UTC)

            notes_rows = cur.execute(
                "SELECT id, guid, tags, flds FROM notes ORDER BY id"
            ).fetchall()
            cards_rows = cur.execute(
                "SELECT id, nid, ord, type, queue, due, ivl, reps, lapses, data "
                "FROM cards ORDER BY id"
            ).fetchall()
            tables = {
                r[0]
                for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
            }
            revlog_rows = (
                cur.execute(
                    "SELECT id, cid, ease, ivl, lastIvl, time, type FROM revlog ORDER BY id"
                ).fetchall()
                if "revlog" in tables
                else []
            )
            conn.close()
        finally:
            tmp_path.unlink(missing_ok=True)

        if not notes_rows:
            raise CardGenerationError("Nenhum card encontrado dentro deste arquivo .apkg.")

        media_map = extract_apkg_media_map(apkg_bytes)
        parsed_by_nid: dict[int, dict[str, Any]] = {}
        for anki_nid, _guid, _tags, flds in notes_rows:
            parts = str(flds).split("\x1f")
            raw_front = parts[0] if len(parts) > 0 else ""
            raw_back = parts[1] if len(parts) > 1 else ""
            parsed_note = parse_anki_note_fields(final_deck_name, raw_front, raw_back)
            parsed_note["image_data"] = extract_first_image_from_html(
                raw_front, media_map
            ) or extract_first_image_from_html(raw_back, media_map)
            parsed_by_nid[anki_nid] = parsed_note

        target_lang = _detect_deck_language(final_deck_name, list(parsed_by_nid.values()))
        voice_name = resolve_default_chirp_voice(target_lang)

        now = datetime.now(UTC)
        now_iso = now.isoformat()
        options_id = str(uuid.uuid4())
        deck_id = str(uuid.uuid4())

        deck_options_rows = [
            {
                "id": options_id,
                "name": "Anki FSRS (Padrão)",
                "new_cards_per_day": 30,
                "max_reviews_per_day": 999,
                "desired_retention": 0.90,
                "learning_steps_minutes": "10m",
                "relearning_steps_minutes": "10m",
                "max_interval_days": 36500,
                "bury_siblings": True,
                "leech_threshold": 8,
                "leech_action": "tag",
                "review_order": "new_first",
                "new_card_gather_order": "random",
                "review_sort_order": "descending_retrievability",
                "day_rollover_hour": 4,
                "learn_ahead_limit_minutes": 2,
                "autoplay_audio": False,
                "enable_fuzz": True,
                "default_direction": "standard",
                "audio_first": False,
                "type_answer": False,
                "easy_days_json": {
                    "1": 1.0,
                    "2": 1.0,
                    "3": 1.0,
                    "4": 1.0,
                    "5": 1.0,
                    "6": 0.5,
                    "7": 0.0,
                },
                "updated_at": now_iso,
            }
        ]

        decks_rows = [
            {
                "id": deck_id,
                "options_id": options_id,
                "name": final_deck_name,
                "description": "Importado do Anki com histórico FSRS preservado.",
                "source_lang": "pt",
                "target_lang": target_lang,
                "voice_name": voice_name,
                "updated_at": now_iso,
            }
        ]

        note_id_map: dict[int, str] = {}
        notes_payload: list[dict[str, Any]] = []
        examples_payload: list[dict[str, Any]] = []
        sample_cards: list[ApkgImportSampleCard] = []

        for anki_nid, guid, raw_tags, _flds in notes_rows:
            parsed = parsed_by_nid[anki_nid]
            if not parsed["front"] and not parsed["word"]:
                continue
            nid = str(uuid.uuid4())
            note_id_map[anki_nid] = nid
            tags = [t for t in str(raw_tags or "").strip().split() if t]
            if target_lang not in tags:
                tags.append(target_lang)
            front_val = parsed["front"] or parsed["word"]
            word_val = parsed["word"] or parsed["front"]

            notes_payload.append(
                {
                    "id": nid,
                    "deck_id": deck_id,
                    "front": front_val,
                    "word": word_val,
                    "notes_json": parsed["notes"],
                    "tags_json": tags,
                    "image_data": parsed.get("image_data"),
                    "source_type": "anki_import",
                    "anki_guid": str(guid),
                    "updated_at": now_iso,
                }
            )
            for pos, (sent, trans) in enumerate(parsed["examples"]):
                examples_payload.append(
                    {
                        "id": str(uuid.uuid4()),
                        "note_id": nid,
                        "position": pos,
                        "sentence": sent,
                        "translation": trans,
                        "updated_at": now_iso,
                    }
                )
            if len(sample_cards) < 5:
                sample_cards.append(
                    ApkgImportSampleCard(
                        front=front_val,
                        word=word_val,
                        notes=parsed["notes"],
                        examples_count=len(parsed["examples"]),
                    )
                )

        card_id_map: dict[int, str] = {}
        cards_payload: list[dict[str, Any]] = []
        for (
            anki_cid,
            anki_nid,
            ordinal,
            ctype,
            queue,
            due,
            _ivl,
            reps,
            lapses,
            data_str,
        ) in cards_rows:
            if anki_nid not in note_id_map:
                continue
            cid = str(uuid.uuid4())
            card_id_map[anki_cid] = cid
            fsrs_data: dict[str, Any] = {}
            if data_str:
                try:
                    fsrs_data = json.loads(data_str)
                except json.JSONDecodeError:
                    fsrs_data = {}

            stability = fsrs_data.get("s")
            difficulty = fsrs_data.get("d")
            lrt = fsrs_data.get("lrt")
            last_review_iso = datetime.fromtimestamp(lrt, tz=UTC).isoformat() if lrt else None

            state = _map_anki_state(int(ctype), int(queue))
            suspended = int(queue) == -1
            if int(queue) == 2:
                due_dt = crt_dt + timedelta(days=int(due))
            elif int(queue) in (1, 3) and int(due) > 1_000_000_000:
                due_dt = datetime.fromtimestamp(int(due), tz=UTC)
            else:
                due_dt = now

            step = 0 if state in ("new", "learning", "relearning") else None
            cards_payload.append(
                {
                    "id": cid,
                    "note_id": note_id_map[anki_nid],
                    "deck_id": deck_id,
                    "ordinal": int(ordinal),
                    "state": state,
                    "step": step,
                    "stability": float(stability) if stability is not None else None,
                    "difficulty": float(difficulty) if difficulty is not None else None,
                    "due_at": due_dt.isoformat(),
                    "last_review_at": last_review_iso,
                    "reps": int(reps),
                    "lapses": int(lapses),
                    "suspended": suspended,
                    "updated_at": now_iso,
                }
            )

        revlogs_payload: list[dict[str, Any]] = []
        for rev_ms, anki_cid, ease, ivl, last_ivl, time_ms, rev_type in revlog_rows:
            if anki_cid not in card_id_map:
                continue
            rating = max(1, min(4, int(ease)))
            sched_days = float(ivl) if int(ivl) >= 0 else round(abs(int(ivl)) / 86400.0, 4)
            elapsed_days = (
                float(last_ivl) if int(last_ivl) >= 0 else round(abs(int(last_ivl)) / 86400.0, 4)
            )
            reviewed_iso = datetime.fromtimestamp(int(rev_ms) / 1000.0, tz=UTC).isoformat()
            revlogs_payload.append(
                {
                    "id": str(uuid.uuid4()),
                    "card_id": card_id_map[anki_cid],
                    "deck_id": deck_id,
                    "rating": rating,
                    "state_before": _map_revlog_state(int(rev_type)),
                    "stability_before": None,
                    "difficulty_before": None,
                    "scheduled_days": sched_days,
                    "elapsed_days": elapsed_days,
                    "duration_ms": max(0, int(time_ms)),
                    "reviewed_at": reviewed_iso,
                    "updated_at": now_iso,
                }
            )

        if isinstance(self._sync_store, SupabaseSyncStore):
            await self._sync_store.bulk_insert_tables(
                user_id=user_id,
                tables=[
                    ("deck_options", deck_options_rows),
                    ("decks", decks_rows),
                    ("notes", notes_payload),
                    ("note_examples", examples_payload),
                    ("cards", cards_payload),
                    ("review_logs", revlogs_payload),
                ],
                access_token=access_token,
            )
        else:
            mutations: list[SyncMutation] = []
            for entity_type, rows in (
                ("deck_options", deck_options_rows),
                ("deck", decks_rows),
                ("note", notes_payload),
                ("note_example", examples_payload),
                ("card", cards_payload),
                ("review_log", revlogs_payload),
            ):
                for row in rows:
                    mutations.append(
                        SyncMutation(
                            entity_type=entity_type,  # type: ignore[arg-type]
                            entity_id=str(row["id"]),
                            operation="upsert",
                            updated_at=now,
                            payload=row,
                        )
                    )
            await self._sync_store.push(
                user_id=user_id,
                mutations=mutations,
                access_token=access_token,
            )

        return ApkgImportResponse(
            deck_id=deck_id,
            deck_name=final_deck_name,
            target_lang=target_lang,
            notes_count=len(notes_payload),
            cards_count=len(cards_payload),
            examples_count=len(examples_payload),
            revlogs_count=len(revlogs_payload),
            imported_to_cloud=True,
            sample_cards=sample_cards,
        )
