FROM python:3.12-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-editable

COPY app/ app/

# Bake Kokoro-82M int8 ONNX + pruned active voices (<5 MB) into the image layer
# to eliminate runtime downloads on Cloud Run cold starts.
RUN /app/.venv/bin/python -m app.infrastructure.tts.fetch_kokoro_models /app/models

FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends espeak-ng ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /app /app

ENV PATH="/app/.venv/bin:$PATH"
ENV PYTHONUNBUFFERED=1
ENV APP_ENV=production
ENV TTS_PROVIDER=kokoro
ENV KOKORO_MODEL_PATH=/app/models/kokoro-v1.0.int8.onnx
ENV KOKORO_VOICES_PATH=/app/models/voices-v1.0-pruned.bin
ENV OMP_NUM_THREADS=2
ENV ORT_INTRA_OP_NUM_THREADS=2
ENV ORT_INTER_OP_NUM_THREADS=1

EXPOSE 8080
# ADR-3: Always run uvicorn on native asyncio (never uvloop) to prevent google-genai gRPC deadlocks on Linux
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080} --loop asyncio"]
