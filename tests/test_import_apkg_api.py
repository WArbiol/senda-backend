import io
import json
import sqlite3
import tempfile
import zipfile
from pathlib import Path

import pytest
import zstandard
from httpx import AsyncClient


def _build_fake_apkg_zstd() -> bytes:
    tmp = Path(tempfile.mkstemp(suffix=".sqlite")[1])
    try:
        conn = sqlite3.connect(tmp)
        conn.executescript(
            """
            CREATE TABLE col (id integer primary key, crt integer, decks text);
            CREATE TABLE decks (id integer primary key, name text);
            CREATE TABLE notes (id integer primary key, guid text, tags text, flds text);
            CREATE TABLE cards (
                id integer primary key, nid integer, ord integer, type integer,
                queue integer, due integer, ivl integer, reps integer, lapses integer, data text
            );
            CREATE TABLE revlog (
                id integer primary key, cid integer, ease integer,
                ivl integer, lastIvl integer, time integer, type integer
            );
            """
        )
        conn.execute("INSERT INTO col VALUES (1, 1794812400, '{}')")
        conn.execute("INSERT INTO decks VALUES (1, 'Default'), (999, 'Espanhol · Teste')")
        flds = (
            "Orçamento\x1f"
            "Presupuesto<div><br></div>"
            "<div>Conviene pedir un presupuesto antes.</div><div><br></div>"
            "<div>(Convém pedir um orçamento antes.)</div>"
        )
        conn.execute("INSERT INTO notes VALUES (10, 'guid-10', 'es', ?)", (flds,))
        fsrs_json = json.dumps({"s": 33.5, "d": 6.2, "lrt": 1798000000})
        conn.execute(
            "INSERT INTO cards VALUES (100, 10, 0, 2, 2, 45, 30, 5, 0, ?)",
            (fsrs_json,),
        )
        conn.execute("INSERT INTO revlog VALUES (1798000000000, 100, 3, 30, 10, 2500, 2)")
        conn.commit()
        conn.close()

        raw_sqlite = tmp.read_bytes()
        compressed = zstandard.ZstdCompressor().compress(raw_sqlite)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("collection.anki21b", compressed)
        return buf.getvalue()
    finally:
        tmp.unlink(missing_ok=True)


@pytest.mark.asyncio
async def test_import_apkg_zstd_preserves_fsrs_and_syncs(client: AsyncClient) -> None:
    apkg_bytes = _build_fake_apkg_zstd()
    resp = await client.post(
        "/api/v1/import/apkg",
        files={"file": ("Espanhol_Teste.apkg", apkg_bytes, "application/octet-stream")},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["deck_name"] == "Espanhol · Teste"
    assert body["target_lang"] == "es"
    assert body["notes_count"] == 1
    assert body["cards_count"] == 1
    assert body["examples_count"] == 1
    assert body["revlogs_count"] == 1
    assert body["imported_to_cloud"] is True

    # Pull sync deltas and verify FSRS stability/difficulty + review_log landed!
    pull = await client.get(
        "/api/v1/sync/pull",
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert pull.status_code == 200
    records = pull.json()["records"]
    card_rec = next(r for r in records if r["entity_type"] == "card")
    assert card_rec["payload"]["stability"] == pytest.approx(33.5)
    assert card_rec["payload"]["difficulty"] == pytest.approx(6.2)
    assert card_rec["payload"]["reps"] == 5
    rev_rec = next(r for r in records if r["entity_type"] == "review_log")
    assert rev_rec["payload"]["rating"] == 3
