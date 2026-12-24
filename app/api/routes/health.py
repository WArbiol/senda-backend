from fastapi import APIRouter, Depends

from app.api.dependencies import AppContainer, get_container

router = APIRouter(tags=["health"])


@router.get("/health")
async def health(container: AppContainer = Depends(get_container)) -> dict[str, str]:
    settings = container.settings
    return {
        "status": "ok",
        "env": settings.app_env,
        "tts_provider": container.tts_provider.provider_name,
        "llm_mode": container.card_generator.mode_name,
        "sync_store": container.sync_store.store_name,
    }
