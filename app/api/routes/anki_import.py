from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status

from app.api.auth import AuthContext, get_auth_context
from app.api.dependencies import AppContainer, get_container
from app.application.use_cases.import_apkg import ApkgImportResponse

router = APIRouter(prefix="/api/v1/import", tags=["import"])

MAX_APKG_UPLOAD_BYTES = 50 * 1024 * 1024
_READ_CHUNK_BYTES = 1024 * 1024


def _rate_limit_key(user_id: str, request: Request) -> str:
    if user_id:
        return f"user:{user_id}"
    client_host = request.client.host if request.client else "unknown"
    return f"ip:{client_host}"


@router.post("/apkg", response_model=ApkgImportResponse)
async def import_apkg_file(
    request: Request,
    file: UploadFile = File(...),
    deck_name: str | None = Form(default=None),
    auth: AuthContext = Depends(get_auth_context),
    container: AppContainer = Depends(get_container),
) -> ApkgImportResponse:
    container.import_rate_limiter.check(_rate_limit_key(auth.user_id, request), units=1)

    buf = bytearray()
    while True:
        chunk = await file.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        buf.extend(chunk)
        if len(buf) > MAX_APKG_UPLOAD_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="Arquivo .apkg excede o limite máximo de 50 MB.",
            )

    return await container.import_apkg_uc.execute(
        apkg_bytes=bytes(buf),
        filename=file.filename or "deck.apkg",
        user_id=auth.user_id,
        deck_name_override=deck_name,
        access_token=auth.access_token,
    )
