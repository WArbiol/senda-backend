# Senda — Backend (FastAPI + Clean Architecture)

Backend da aplicação **Senda** (Python 3.12 + `uv` + FastAPI, **sem `uvloop`** — ADR-3), responsável por:
- **Geração & Edição Conversacional de Flashcards com IA** (`POST /api/v1/cards/generate`, `POST /api/v1/cards/edit`) — Gemini Structured Output + cascata multi-modelo + fallback determinístico local em dev.
- **Áudio Neural (Google Cloud TTS — Chirp 3: HD)** (`POST /api/v1/audio/synthesize`, `/synthesize-batch`, `GET /api/v1/audio/{hash}`) — interface `TTSProvider` + cache global imutável por SHA-256 (`data/audio_cache/` ou Supabase Storage) + fallback WAV local jogável em dev.
- **Otimizador de Pesos FSRS** (`POST /api/v1/fsrs/optimize`) — calibração dos 21 parâmetros FSRS-6 a partir do histórico de revisões.
- **Delta Sync Multi-Dispositivo** (`POST /api/v1/sync/push`, `GET /api/v1/sync/pull`) — LWW por `updated_at` e `review_logs` append-only sobre Supabase Postgres (RLS) ou SQLite local em dev.

## Como Rodar Localmente

```bash
# 1. Instalar dependências
uv sync --dev

# 2. Rodar testes TDD e lint
uv run pytest -v
uv run ruff check .

# 3. Subir servidor local (porta 8010 para não colidir com outros projetos em 8000)
PUBLIC_BASE_URL=http://127.0.0.1:8010 uv run uvicorn app.main:app --host 127.0.0.1 --port 8010 --loop asyncio
```

## Conectar Supabase (Cloud ou Docker Local)
As migrations completas com RLS e bucket `audio-cache` estão em `supabase/migrations/` (`000_users.sql` a `004_audio_cache_and_rls.sql`) junto ao `supabase/config.toml`.
1. Copie `.env.example` para `.env` (gitignored) e preencha `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `GEMINI_API_KEY` e `GOOGLE_TTS_API_KEY`.
2. Para Supabase local via Docker (quando Docker + Supabase CLI estiverem instalados): `supabase start && supabase db reset`.
3. Para Supabase Cloud: aplique os arquivos de `supabase/migrations/` em ordem no SQL Editor.
