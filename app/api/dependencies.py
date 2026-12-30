from dataclasses import dataclass

from fastapi import Request

from app.api.rate_limit import SlidingWindowRateLimiter
from app.application.gateways import AudioStorage, CardGenerator, SyncStore, TTSProvider
from app.application.use_cases.generate_cards import EditCardsUseCase, GenerateCardsUseCase
from app.application.use_cases.import_apkg import ImportApkgUseCase
from app.application.use_cases.optimize_fsrs import OptimizeFSRSUseCase
from app.application.use_cases.sync_data import SyncDataUseCase
from app.application.use_cases.synthesize_audio import SynthesizeAudioUseCase
from app.core.config import Settings
from app.infrastructure.llm.gemini_card_generator import GeminiCardGenerator
from app.infrastructure.llm.local_demo_card_generator import LocalDemoCardGenerator
from app.infrastructure.sync.sqlite_sync_store import LocalSqliteSyncStore
from app.infrastructure.sync.supabase_sync_store import SupabaseSyncStore
from app.infrastructure.tts.audio_storage import LocalDiskAudioStorage, SupabaseAudioStorage
from app.infrastructure.tts.google_chirp3_tts import GoogleChirp3TTSProvider
from app.infrastructure.tts.kokoro_tts import KokoroTTSProvider
from app.infrastructure.tts.local_wav_tts import LocalWavTTSProvider


@dataclass
class AppContainer:
    settings: Settings
    card_generator: CardGenerator
    tts_provider: TTSProvider
    audio_storage: AudioStorage
    sync_store: SyncStore
    audio_rate_limiter: SlidingWindowRateLimiter
    cards_rate_limiter: SlidingWindowRateLimiter
    fsrs_rate_limiter: SlidingWindowRateLimiter
    import_rate_limiter: SlidingWindowRateLimiter
    generate_cards_uc: GenerateCardsUseCase
    edit_cards_uc: EditCardsUseCase
    synthesize_audio_uc: SynthesizeAudioUseCase
    optimize_fsrs_uc: OptimizeFSRSUseCase
    sync_data_uc: SyncDataUseCase
    import_apkg_uc: ImportApkgUseCase


def _build_tts_provider(settings: Settings) -> TTSProvider:
    if settings.tts_provider == "local_wav":
        return LocalWavTTSProvider()
    if settings.tts_provider == "chirp3":
        if settings.is_chirp3_configured:
            return GoogleChirp3TTSProvider(
                api_key=settings.google_tts_api_key.get_secret_value(),
                access_token=settings.google_tts_access_token.get_secret_value(),
                endpoint=settings.google_tts_endpoint,
            )
        return LocalWavTTSProvider()
    if settings.is_kokoro_configured:
        return KokoroTTSProvider(
            model_path=settings.resolved_kokoro_model_path,
            voices_path=settings.resolved_kokoro_voices_path,
            mp3_bitrate=settings.kokoro_mp3_bitrate,
        )
    if settings.is_chirp3_configured:
        return GoogleChirp3TTSProvider(
            api_key=settings.google_tts_api_key.get_secret_value(),
            access_token=settings.google_tts_access_token.get_secret_value(),
            endpoint=settings.google_tts_endpoint,
        )
    return LocalWavTTSProvider()


def build_container(settings: Settings) -> AppContainer:
    if settings.is_gemini_configured:
        card_generator: CardGenerator = GeminiCardGenerator(
            api_key=settings.gemini_api_key.get_secret_value(),
            model=settings.gemini_model,
            fallback_models=settings.gemini_fallback_models,
            timeout_seconds=settings.gemini_timeout_seconds,
        )
    else:
        card_generator = LocalDemoCardGenerator()

    tts_provider = _build_tts_provider(settings)
    audio_rate_limiter = SlidingWindowRateLimiter(
        max_units=settings.audio_rate_limit_per_minute,
        window_seconds=60.0,
    )
    cards_rate_limiter = SlidingWindowRateLimiter(
        max_units=settings.cards_rate_limit_per_minute,
        window_seconds=60.0,
    )
    fsrs_rate_limiter = SlidingWindowRateLimiter(
        max_units=settings.fsrs_rate_limit_per_minute,
        window_seconds=60.0,
    )
    import_rate_limiter = SlidingWindowRateLimiter(
        max_units=settings.import_rate_limit_per_minute,
        window_seconds=60.0,
    )

    local_audio = LocalDiskAudioStorage(settings.audio_cache_dir)
    if settings.is_supabase_service_role_configured:
        audio_storage: AudioStorage = SupabaseAudioStorage(
            local_cache=local_audio,
            supabase_url=settings.supabase_url,
            service_role_key=settings.supabase_service_role_key.get_secret_value(),
            bucket=settings.supabase_audio_bucket,
        )
    else:
        audio_storage = local_audio

    if settings.is_supabase_configured:
        sync_store: SyncStore = SupabaseSyncStore(
            supabase_url=settings.supabase_url,
            api_key=settings.supabase_api_key,
            service_role_key=settings.supabase_service_role_key.get_secret_value(),
        )
    else:
        sync_store = LocalSqliteSyncStore(settings.sqlite_sync_path)

    return AppContainer(
        settings=settings,
        card_generator=card_generator,
        tts_provider=tts_provider,
        audio_storage=audio_storage,
        sync_store=sync_store,
        audio_rate_limiter=audio_rate_limiter,
        cards_rate_limiter=cards_rate_limiter,
        fsrs_rate_limiter=fsrs_rate_limiter,
        import_rate_limiter=import_rate_limiter,
        generate_cards_uc=GenerateCardsUseCase(card_generator),
        edit_cards_uc=EditCardsUseCase(card_generator),
        synthesize_audio_uc=SynthesizeAudioUseCase(
            provider=tts_provider,
            storage=audio_storage,
            public_base_url=settings.public_base_url,
            default_voice_es=settings.default_voice_es,
            default_voice_en=settings.default_voice_en,
        ),
        optimize_fsrs_uc=OptimizeFSRSUseCase(),
        sync_data_uc=SyncDataUseCase(sync_store),
        import_apkg_uc=ImportApkgUseCase(sync_store),
    )


def get_container(request: Request) -> AppContainer:
    return request.app.state.container
