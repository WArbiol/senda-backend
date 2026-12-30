import asyncio
from dataclasses import dataclass
from functools import lru_cache

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jwt import PyJWKClient

from app.core.config import Settings

DEV_LOCAL_USER_ID = "00000000-0000-0000-0000-000000000001"
DEV_LOCAL_TOKEN = "dev-local-token"

_bearer_scheme = HTTPBearer(auto_error=False)


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    access_token: str | None = None


@lru_cache(maxsize=4)
def _get_jwks_client(supabase_url: str) -> PyJWKClient:
    jwks_url = f"{supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
    return PyJWKClient(jwks_url, cache_keys=True, timeout=5)


class _ImmediateRejectJWTError(Exception):
    """Raised when a structured JWT fails cryptographic or claim verification."""


def _decode_supabase_jwt_local(token: str, settings: Settings) -> dict[str, object]:
    header = jwt.get_unverified_header(token)
    alg = header.get("alg")

    if alg == "HS256":
        secret = settings.supabase_jwt_secret.get_secret_value().strip()
        if not secret:
            raise jwt.InvalidTokenError("HS256 JWT secret not configured locally.")
        try:
            return dict(
                jwt.decode(
                    token,
                    secret,
                    algorithms=["HS256"],
                    audience="authenticated",
                    leeway=10,
                )
            )
        except (
            jwt.ExpiredSignatureError,
            jwt.InvalidSignatureError,
            jwt.InvalidAudienceError,
            jwt.InvalidIssuerError,
            jwt.DecodeError,
        ) as exc:
            raise _ImmediateRejectJWTError() from exc

    if alg in ("RS256", "ES256") and settings.supabase_url.strip():
        jwks_client = _get_jwks_client(settings.supabase_url)
        signing_key = jwks_client.get_signing_key_from_jwt(token)
        issuer = f"{settings.supabase_url.rstrip('/')}/auth/v1"
        try:
            return dict(
                jwt.decode(
                    token,
                    signing_key.key,
                    algorithms=["RS256", "ES256"],
                    audience="authenticated",
                    issuer=issuer,
                    leeway=10,
                )
            )
        except (
            jwt.ExpiredSignatureError,
            jwt.InvalidSignatureError,
            jwt.InvalidAudienceError,
            jwt.InvalidIssuerError,
            jwt.DecodeError,
        ) as exc:
            raise _ImmediateRejectJWTError() from exc

    raise jwt.InvalidTokenError(f"Unsupported or unconfigured JWT algorithm: {alg}")


async def _verify_via_supabase_auth_api(token: str, settings: Settings) -> str | None:
    if not settings.is_supabase_configured:
        return None
    url = f"{settings.supabase_url.rstrip('/')}/auth/v1/user"
    headers = {
        "apikey": settings.supabase_api_key,
        "Authorization": f"Bearer {token}",
    }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, headers=headers)
        if resp.status_code != 200:
            return None
        data = resp.json()
        uid = data.get("id")
        return uid.strip() if isinstance(uid, str) and uid.strip() else None
    except httpx.HTTPError:
        return None


async def get_auth_context(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> AuthContext:
    settings: Settings = request.app.state.container.settings
    is_dev = settings.app_env == "development"

    if credentials is None or not credentials.credentials.strip():
        if is_dev:
            return AuthContext(user_id=DEV_LOCAL_USER_ID, access_token=None)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token.",
        )

    token = credentials.credentials.strip()

    if is_dev and token == DEV_LOCAL_TOKEN:
        return AuthContext(user_id=DEV_LOCAL_USER_ID, access_token=None)

    try:
        payload = await asyncio.to_thread(_decode_supabase_jwt_local, token, settings)
        user_id = payload.get("sub")
        if isinstance(user_id, str) and user_id.strip():
            return AuthContext(user_id=user_id.strip(), access_token=token)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing 'sub' claim.",
        )
    except HTTPException:
        raise
    except _ImmediateRejectJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
        ) from exc
    except (jwt.PyJWKError, jwt.PyJWTError, NotImplementedError, OSError) as exc:
        verified_uid = await _verify_via_supabase_auth_api(token, settings)
        if verified_uid:
            return AuthContext(user_id=verified_uid, access_token=token)

        if is_dev:
            try:
                payload = dict(jwt.decode(token, options={"verify_signature": False}))
                uid = payload.get("sub")
                if isinstance(uid, str) and uid.strip():
                    return AuthContext(user_id=uid.strip(), access_token=token)
            except jwt.PyJWTError:
                pass
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc


async def get_current_user_id(
    auth: AuthContext = Depends(get_auth_context),
) -> str:
    return auth.user_id
