# Senda Backend

> Offline-first vocabulary & language flashcards API — structured Gemini card generation, Kokoro-82M neural TTS with global SHA-256 cache, FSRS-6 weight calibration, hardened `.apkg` import, and multi-device Delta Sync.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Clean%20Architecture-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Tests](https://img.shields.io/badge/pytest-64%20passing-059669)](#testing--quality)
[![Frontend](https://img.shields.io/badge/Frontend-WArbiol%2Fsenda--front-111111)](https://github.com/WArbiol/senda-front)

Companion backend for **[Senda](https://senda-app.gnosis-chat-front.workers.dev)** ([`WArbiol/senda-front`](https://github.com/WArbiol/senda-front)), deployed on **Google Cloud Run** (`southamerica-east1`) backed by **Supabase Postgres (RLS)** and **Supabase Storage**.

---

## Architecture

```mermaid
flowchart LR
  Client["Senda Client<br/>(Flutter Web / PWA / Mobile)"]
  API["FastAPI API<br/>(Cloud Run · asyncio)"]
  Auth["Supabase Auth<br/>(JWKS ES256 / Fail-Closed)"]
  PG["Supabase Postgres<br/>(RLS + server_updated_at)"]
  Storage["Audio Cache<br/>(SHA-256 · Disk / Supabase Storage)"]
  Kokoro["Kokoro-82M ONNX<br/>(EN · ES · PT · FR · IT)"]
  Gemini["Google Gemini<br/>(Structured JSON + Vision)"]

  Client -- "Bearer JWT" --> API
  API --> Auth
  API -- "Batch LWW Push / Cursor Pull" --> PG
  API -- "Synthesize & Cache MP3" --> Kokoro --> Storage
  API -- "Generate / Edit Cards" --> Gemini
```

### Core Capabilities

- **Multi-Device Delta Sync (`/api/v1/sync/*`)** — Batched PostgREST upserts (`<= 100` rows / `<= 1.5 MB` per request), `server_updated_at` monotonic pull cursor immune to client clock skew, per-item 4xx quarantine without deadlocking valid mutations, soft-delete propagation for `note_examples` and `review_logs` (`undoReview`), plus an embedded SQLite sync store for zero-dependency local dev.
- **Hybrid Neural TTS (`/api/v1/audio/*`)** — On-server **Kokoro-82M ONNX (int8)** synthesis for English, Spanish, Portuguese, French, and Italian (female default + male option), single-round-trip raw audio delivery (`/synthesize-raw`), immutable global SHA-256 deduplication (`audio_assets` + Storage/LRU disk cache), and optional Google Cloud Chirp 3: HD fallback.
- **AI Card Generation & Conversational Editing (`/api/v1/cards/*`)** — Gemini structured output (`google-genai` async `client.aio`) supporting freeform notes, word lists, and images (`JPEG`/`PNG`/`WEBP`), with multi-model fallback, fenced-JSON recovery, and deterministic `LocalDemoCardGenerator` when `GEMINI_API_KEY` is omitted in dev.
- **FSRS-6 Weight Optimizer (`/api/v1/fsrs/optimize`)** — Offloaded to a worker thread (`asyncio.to_thread`), calibrates the 21 FSRS-6 parameters strictly within `fsrs` scheduler bounds using recall/forget stability transitions.
- **Hardened `.apkg` Importer (`/api/v1/import/apkg`)** — Imports decks with full FSRS/SM-2 history and media while enforcing streaming upload caps (`50 MB`), deflate/Zstd decompression ceilings (zip-bomb defense), and XML DOM allowlist SVG sanitization (XSS defense).
- **Security & Auth (`app/api/auth.py`)** — Fail-closed production defaults (`APP_ENV=production`), fast-fail JWT validation via cached JWKS (`ES256`), per-user sliding-window rate limits on AI/TTS/FSRS/Import endpoints, and Postgres RLS with FK ownership checks and privileged-column protection (`migrations/000`–`011`).

---

## Quick Start

Requires **Python 3.12+** and **[uv](https://docs.astral.sh/uv/)**.

```bash
# 1. Install dependencies (including dev/test tools)
uv sync --dev

# 2. Copy environment template (works out of the box in dev without paid keys)
cp .env.example .env

# 3. Start the API locally (uses asyncio loop — no uvloop per ADR-3)
PUBLIC_BASE_URL=http://127.0.0.1:8010 \
  uv run uvicorn app.main:app --host 127.0.0.1 --port 8010 --loop asyncio
```

Open interactive OpenAPI docs at `http://127.0.0.1:8010/docs` or check health:

```bash
curl http://127.0.0.1:8010/health
```

---

## API Endpoints

| Method | Path | Auth | Description |
| --- | --- | --- | --- |
| `GET` | `/health` | Public | Runtime health, active LLM/TTS providers, and sync backend |
| `POST` | `/api/v1/cards/generate` | JWT | Generate structured flashcards from text or image (rate-limited) |
| `POST` | `/api/v1/cards/edit` | JWT | Conversationally refine existing draft cards (rate-limited) |
| `POST` | `/api/v1/audio/synthesize` | JWT | Synthesize audio and return metadata + cached URL |
| `POST` | `/api/v1/audio/synthesize-raw` | JWT | Single-round-trip synthesis returning raw MP3 bytes + hash headers |
| `POST` | `/api/v1/audio/synthesize-batch` | JWT | Batch audio synthesis with SHA-256 deduplication |
| `GET` | `/api/v1/audio/{audio_hash}` | Public | Fetch immutable cached audio asset (`Cache-Control: immutable`) |
| `POST` | `/api/v1/fsrs/optimize` | JWT | Calibrate 21 FSRS-6 parameters from up to 25,000 review logs |
| `POST` | `/api/v1/sync/push` | JWT | Batch LWW push with per-item result isolation (`applied`/`skipped`/`rejected`) |
| `GET` | `/api/v1/sync/pull` | JWT | Incremental delta pull using `server_updated_at` cursor |
| `POST` | `/api/v1/import/apkg` | JWT | Hardened `.apkg` (SQLite + Zstd/ZIP + media) import into Supabase |

---

## Configuration

See [`.env.example`](./.env.example) for the complete template. Never commit real secrets.

| Variable | Description | Default |
| --- | --- | --- |
| `APP_ENV` | `development` \| `staging` \| `production` (fail-closed in prod) | `production` |
| `CORS_ORIGINS` | Comma-separated allowed origins (`[]` fallback in prod) | `*` (dev) |
| `GEMINI_API_KEY` | Google Gemini API key (empty → deterministic local dev generator) | *(empty)* |
| `GEMINI_MODEL` | Primary Gemini model ID | `gemini-3.5-flash-lite` |
| `TTS_PROVIDER` | `auto` \| `kokoro` \| `chirp3` \| `local_wav` | `auto` |
| `AUDIO_RATE_LIMIT_PER_MINUTE` | Per-user TTS requests/minute | `60` |
| `SUPABASE_URL` | Supabase project URL (empty → local SQLite sync store in dev) | *(empty)* |
| `SUPABASE_ANON_KEY` | Supabase publishable/anon key | *(empty)* |
| `SUPABASE_SERVICE_ROLE_KEY` | Server-only service role key for audio storage & admin ops | *(empty)* |

### Database Migrations (`supabase/migrations/`)

Apply migrations `000` through `011` in chronological order on your Supabase Postgres database:

- `000`–`003`: Core schema (`users`, `deck_options`, `decks`, `notes`, `note_examples`, `cards`, `review_logs`).
- `004`–`007`: RLS policies, `audio_assets`, FSRS/Anki options, FK indexes, and inline note images (`image_data`).
- `008`–`011`: Study modes backfill, 12+ language constraints, `users.plan` column & trigger protection, FK ownership `WITH CHECK` RLS, `server_updated_at` delta cursor, and `review_logs` soft-delete for post-sync undo.

---

## Testing & Quality

```bash
# Lint (Ruff)
uv run ruff check .

# Full test suite (64 tests: sync, FSRS optimizer, auth, cards AI, audio, .apkg security)
uv run pytest -v
```

---

## Project Structure

```text
senda-backend/
├── app/
│   ├── api/            # FastAPI routers, auth (JWKS), DI container, rate limiters
│   ├── application/    # Use cases (sync, FSRS optimize, cards AI, audio, .apkg import)
│   ├── core/           # Fail-closed settings & configuration
│   ├── domain/         # Pydantic models, SVG/media sanitizer, domain exceptions
│   └── infrastructure/ # Gemini client, Kokoro/Chirp3 TTS, Supabase & SQLite stores
├── supabase/migrations/# Idempotent Postgres + RLS migrations (000–011)
├── tests/              # Pytest unit & API integration suite
└── Dockerfile          # Cloud Run container (Python 3.12 + Kokoro ONNX + ffmpeg)
```

---

## Related Repository

- **Frontend (Flutter Web / PWA / Mobile / Desktop):** [`WArbiol/senda-front`](https://github.com/WArbiol/senda-front)
- **Live Web App:** https://senda-app.gnosis-chat-front.workers.dev

## License

MIT
