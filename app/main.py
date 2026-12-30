from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.dependencies import build_container
from app.api.routes import anki_import, audio, cards, fsrs, health, sync
from app.core.config import Settings, get_settings
from app.domain.exceptions import (
    AudioNotFoundError,
    AuthenticationError,
    CardGenerationError,
    QuotaExceededError,
    RateLimitExceededError,
    SyncError,
    TTSProviderError,
    UnsupportedTTSLanguageError,
)


def create_app(settings_override: Settings | None = None) -> FastAPI:
    settings = settings_override if settings_override is not None else get_settings()
    container = build_container(settings)

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        yield
        storage = app_instance.state.container.audio_storage
        close_fn = getattr(storage, "aclose", None)
        if callable(close_fn):
            await close_fn()

    app = FastAPI(
        title="Senda Backend API",
        version="0.1.0",
        description=(
            "Offline-first vocabulary flashcards API: Gemini structured card generation, "
            "Kokoro-82M neural TTS with global SHA-256 hash cache, FSRS weight "
            "optimization, and LWW / append-only Delta Sync."
        ),
        lifespan=lifespan,
    )
    app.state.container = container

    allow_origins = settings.cors_origins_list
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allow_origins,
        allow_credentials=allow_origins != ["*"],
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[
            "X-Audio-Hash",
            "X-Audio-Cached",
            "X-Audio-Voice",
            "X-Audio-Provider",
        ],
        max_age=86400,
    )

    @app.exception_handler(AuthenticationError)
    async def handle_auth_error(_request: Request, exc: AuthenticationError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_401_UNAUTHORIZED, content={"detail": str(exc)})

    @app.exception_handler(AudioNotFoundError)
    async def handle_audio_not_found(_request: Request, exc: AudioNotFoundError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_404_NOT_FOUND, content={"detail": str(exc)})

    @app.exception_handler(QuotaExceededError)
    async def handle_quota_error(_request: Request, exc: QuotaExceededError) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS, content={"detail": str(exc)}
        )

    @app.exception_handler(RateLimitExceededError)
    async def handle_rate_limit_error(
        _request: Request, exc: RateLimitExceededError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": str(exc)},
            headers={"Retry-After": str(exc.retry_after_seconds)},
        )

    @app.exception_handler(CardGenerationError)
    async def handle_card_error(_request: Request, exc: CardGenerationError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    @app.exception_handler(UnsupportedTTSLanguageError)
    async def handle_unsupported_tts_language(
        _request: Request, exc: UnsupportedTTSLanguageError
    ) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_400_BAD_REQUEST, content={"detail": str(exc)})

    @app.exception_handler(TTSProviderError)
    async def handle_tts_error(_request: Request, exc: TTSProviderError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_502_BAD_GATEWAY, content={"detail": str(exc)})

    @app.exception_handler(SyncError)
    async def handle_sync_error(_request: Request, exc: SyncError) -> JSONResponse:
        return JSONResponse(status_code=status.HTTP_502_BAD_GATEWAY, content={"detail": str(exc)})

    app.include_router(health.router)
    app.include_router(cards.router)
    app.include_router(audio.router)
    app.include_router(fsrs.router)
    app.include_router(sync.router)
    app.include_router(anki_import.router)

    return app


app = create_app()
