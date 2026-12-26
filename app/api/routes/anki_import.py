from fastapi import APIRouter, Depends, File, Form, UploadFile

from app.api.auth import AuthContext, get_auth_context
from app.api.dependencies import AppContainer, get_container
from app.application.use_cases.import_apkg import ApkgImportResponse

router = APIRouter(prefix="/api/v1/import", tags=["import"])


@router.post("/apkg", response_model=ApkgImportResponse)
async def import_apkg_file(
    file: UploadFile = File(...),
    deck_name: str | None = Form(default=None),
    auth: AuthContext = Depends(get_auth_context),
    container: AppContainer = Depends(get_container),
) -> ApkgImportResponse:
    apkg_bytes = await file.read()
    return await container.import_apkg_uc.execute(
        apkg_bytes=apkg_bytes,
        filename=file.filename or "deck.apkg",
        user_id=auth.user_id,
        deck_name_override=deck_name,
        access_token=auth.access_token,
    )
