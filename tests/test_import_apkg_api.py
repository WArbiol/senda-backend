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


@pytest.mark.asyncio
async def test_import_apkg_extracts_embedded_media_image(client: AsyncClient) -> None:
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
            """
        )
        conn.execute("INSERT INTO col VALUES (1, 1794812400, '{}')")
        conn.execute("INSERT INTO decks VALUES (1, 'Default'), (2, 'UI Visual')")
        flds = (
            'Lista expansível <img src="accordion.svg">\x1f'
            "Accordion<div><br></div><div>Put the settings inside an accordion.</div>"
            "<div><br></div><div>(Coloque as configurações em uma sanfona.)</div>"
        )
        conn.execute("INSERT INTO notes VALUES (1, 'guid-img', 'ui', ?)", (flds,))
        conn.execute("INSERT INTO cards VALUES (1, 1, 0, 0, 0, 0, 0, 0, 0, '{}')")
        conn.commit()
        conn.close()

        svg_bytes = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 60">'
            b'<rect x="4" y="4" width="92" height="52" rx="6" fill="none" stroke="#111827"/>'
            b"</svg>"
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("collection.anki21", tmp.read_bytes())
            zf.writestr("media", json.dumps({"0": "accordion.svg"}))
            zf.writestr("0", svg_bytes)
        apkg_bytes = buf.getvalue()
    finally:
        tmp.unlink(missing_ok=True)

    resp = await client.post(
        "/api/v1/import/apkg",
        files={"file": ("UI_Visual.apkg", apkg_bytes, "application/octet-stream")},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert resp.status_code == 200
    pull = await client.get(
        "/api/v1/sync/pull",
        headers={"Authorization": "Bearer dev-local-token"},
    )
    note_rec = next(
        r
        for r in pull.json()["records"]
        if r["entity_type"] == "note" and r["payload"]["word"] == "Accordion"
    )
    assert note_rec["payload"]["front"] == "Lista expansível"
    assert note_rec["payload"]["image_data"].startswith("data:image/svg+xml;utf8,")


@pytest.mark.parametrize(
    "xss_svg",
    [
        "<svg/onload=alert(1)></svg>",
        (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<rect/onclick="alert(1)" width="10" height="10"/></svg>'
        ),
        '<svg xmlns="http://www.w3.org/2000/svg"><scr<script>ipt>alert(1)</script></svg>',
        '<svg xmlns="http://www.w3.org/2000/svg"><animate/onbegin=alert(1)/></svg>',
        (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<a href="&#106;avascript:alert(1)"><rect width="10" height="10"/></a></svg>'
        ),
        (
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<image href="data:text/html,<script>alert(1)</script>"/></svg>'
        ),
        (
            '<!DOCTYPE svg [<!ENTITY xxe "evil">]>'
            '<svg xmlns="http://www.w3.org/2000/svg"><text>&xxe;</text></svg>'
        ),
    ],
)
def test_sanitize_svg_blocks_all_xss_and_dtd_vectors(xss_svg: str) -> None:
    import urllib.parse

    from app.domain.media import sanitize_card_image_data

    sanitized = sanitize_card_image_data(xss_svg)
    if sanitized is None:
        return

    assert sanitized.startswith("data:image/svg+xml;utf8,")
    decoded = urllib.parse.unquote(sanitized.split(",", 1)[1]).lower()
    for forbidden in (
        "onload",
        "onclick",
        "onbegin",
        "<script",
        "javascript:",
        "data:text/html",
        "<!doctype",
        "<!entity",
        "<animate",
    ):
        assert forbidden not in decoded, f"Bypassed sanitizer with {forbidden!r}: {decoded}"


@pytest.mark.asyncio
async def test_import_apkg_rejects_deflate_bomb_zstd_bomb_and_forged_file_size(
    client: AsyncClient,
) -> None:
    import struct

    from app.domain.media import extract_apkg_media_map

    # 1. Deflate zip-bomb (> 150 MB uncompressed SQLite entry) -> 400 or 413 without OOM
    deflate_buf = io.BytesIO()
    with zipfile.ZipFile(deflate_buf, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr("collection.anki21", b"\x00" * (160 * 1024 * 1024))
    r_deflate = await client.post(
        "/api/v1/import/apkg",
        files={"file": ("bomb_deflate.apkg", deflate_buf.getvalue(), "application/octet-stream")},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_deflate.status_code in (400, 413)

    # 2. Zstd-bomb (> 150 MB uncompressed inside collection.anki21b) -> 400 or 413 without OOM
    zstd_compressed = zstandard.ZstdCompressor(level=3).compress(b"\x00" * (160 * 1024 * 1024))
    zstd_buf = io.BytesIO()
    with zipfile.ZipFile(zstd_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("collection.anki21b", zstd_compressed)
    r_zstd = await client.post(
        "/api/v1/import/apkg",
        files={"file": ("bomb_zstd.apkg", zstd_buf.getvalue(), "application/octet-stream")},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_zstd.status_code in (400, 413)

    # 3. Forged file_size in ZIP header (claiming 10 bytes for a 600 KB media entry)
    media_buf = io.BytesIO()
    with zipfile.ZipFile(media_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("media", json.dumps({"0": "bomb.png"}))
        zf.writestr("0", b"A" * 600_000)
    forged_bytes = media_buf.getvalue().replace(
        struct.pack("<I", 600_000), struct.pack("<I", 10)
    )
    assert "bomb.png" not in extract_apkg_media_map(forged_bytes)

    # 4. Total media cap (> 30 MB across many <= 500 KB entries) is enforced
    total_buf = io.BytesIO()
    manifest = {str(i): f"img_{i}.png" for i in range(70)}
    chunk_490k = b"\x89PNG\r\n\x1a\n" + (b"\x00" * 490_000)
    with zipfile.ZipFile(total_buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("media", json.dumps(manifest))
        for i in range(70):
            zf.writestr(str(i), chunk_490k)
    media_map = extract_apkg_media_map(total_buf.getvalue())
    total_bytes = sum(len(v) for v in media_map.values())
    assert total_bytes <= 30 * 1024 * 1024

    # 5. Upload > 50 MB -> HTTP 413 Payload Too Large
    oversized_upload = b"PK\x03\x04" + (b"\x00" * (50 * 1024 * 1024 + 1024))
    r_upload = await client.post(
        "/api/v1/import/apkg",
        files={"file": ("huge.apkg", oversized_upload, "application/octet-stream")},
        headers={"Authorization": "Bearer dev-local-token"},
    )
    assert r_upload.status_code == 413
