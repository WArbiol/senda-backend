from functools import lru_cache

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.core.config import Settings

DEV_LOCAL_USER_ID = "00000000-0000-0000-0000-000000000001"
DEV_LOCAL_TOKEN = "dev-local-token"

_bearer_scheme = HTTPBearer(auto_error=False)


@lru_cache(maxsize=4)
def _get_jwks_client(supabase_url: str) -> PyJWKClient:
    jwks_url = f"{supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
    return PyJWKClient(jwks_url, cache_keys=True)


def _decode_supabase_jwt(token: str, settings: Settings) -> dict[str, object]:
    header = jwt.get_unverified_header(token)
    alg = header.get("alg")

    if alg == "HS256":
        secret = settings.supabase_jwt_secret.get_secret_value().strip()
        if not secret:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="JWT secret not configured.",
            )
        return dict(
            jwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                audience="authenticated",
            )
        )

    if alg in ("RS256", "ES256") and settings.supabase_url.strip():
        jwks_client = _get_jwks_client(settings.supabase_url)
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        issuer = f"{settings.supabase_url.rstrip('/')}/auth/v1"
        return dict(
            jwt.decode(
                token,
                signing_key.key,
                algorithms=["RS256", "ES256"],
                audience="authenticated",
                issuer=issuer,
            )
        )

    raise jwt.InvalidTokenError(f"Unsupported or unconfigured JWT algorithm: {alg}")


async def get_current_user_id(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    settings: Settings = request.app.state.container.settings
    is_dev = settings.app_env == "development"

    if credentials is None or not credentials.credentials.strip():
        if is_dev:
            return DEV_LOCAL_USER_ID
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
        )

    token = credentials.credentials.strip()

    if is_dev and token == DEV_LOCAL_TOKEN:
        return DEV_LOCAL_USER_ID

    try:
        payload = _decode_supabase_jwt(token, settings)
    except HTTPException:
        if is_dev:
            try:
                payload = dict(jwt.decode(token, options={"verify_signature": False}))
            except jwt.PyJWTError as exc:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Invalid authentication token: {exc}",
                ) from exc
        else:
            raise
    except jwt.PyJWTError as exc:
        if is_dev:
            try:
                payload = dict(jwt.decode(token, options={"verify_signature": False}))
            except jwt.PyJWTError:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail=f"Invalid authentication token: {exc}",
                ) from exc
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=f"Invalid authentication token: {exc}",
            ) from exc

    user_id = payload.get("sub")
    if not isinstance(user_id, str) or not user_id.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing 'sub' claim.",
        )
    return user_id.strip()
