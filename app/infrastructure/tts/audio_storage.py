import json
import logging
from pathlib import Path

import httpx

from app.application.gateways import AudioStorage

logger = logging.getLogger(__name__)


def _ext_for_mime(mime_type: str) -> str:
    if "mpeg" in mime_type or "mp3" in mime_type:
        return ".mp3"
    if "ogg" in mime_type:
        return ".ogg"
    return ".wav"


class LocalDiskAudioStorage(AudioStorage):
    """File-system backed global hash cache (data/audio_cache/)."""

    def __init__(self, cache_dir: Path) -> None:
        self._cache_dir = cache_dir
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _meta_path(self, audio_hash: str) -> Path:
        return self._cache_dir / f"{audio_hash}.meta.json"

    async def get(self, audio_hash: str) -> tuple[bytes, str] | None:
        meta_path = self._meta_path(audio_hash)
        if not meta_path.exists():
            return None
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            audio_path = self._cache_dir / meta["filename"]
            if not audio_path.exists():
                return None
            return audio_path.read_bytes(), str(meta["mime_type"])
        except Exception as exc:
            logger.warning("Corrupt audio cache entry for %s: %s", audio_hash, exc)
            return None

    async def save(
        self,
        audio_hash: str,
        audio_bytes: bytes,
        mime_type: str,
        *,
        text: str,
        language_code: str,
        voice_name: str,
        provider: str,
    ) -> None:
        self._cache_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{audio_hash}{_ext_for_mime(mime_type)}"
        audio_path = self._cache_dir / filename
        audio_path.write_bytes(audio_bytes)
        meta = {
            "hash": audio_hash,
            "filename": filename,
            "mime_type": mime_type,
            "text": text,
            "language_code": language_code,
            "voice_name": voice_name,
            "provider": provider,
            "size_bytes": len(audio_bytes),
        }
        self._meta_path(audio_hash).write_text(
            json.dumps(meta, ensure_ascii=False), encoding="utf-8"
        )


class SupabaseAudioStorage(AudioStorage):
    """Wraps LocalDiskAudioStorage and mirrors/retrieves audio via Supabase Storage."""

    def __init__(
        self,
        local_cache: LocalDiskAudioStorage,
        *,
        supabase_url: str,
        service_role_key: str,
        bucket: str = "audio-cache",
    ) -> None:
        self._local = local_cache
        self._base_url = supabase_url.rstrip("/")
        self._service_role_key = service_role_key
        self._bucket = bucket
        self._client = httpx.AsyncClient(
            timeout=15.0,
            limits=httpx.Limits(max_keepalive_connections=10, max_connections=20),
        )

    def _headers(self, content_type: str | None = None) -> dict[str, str]:
        headers = {
            "apikey": self._service_role_key,
        }
        # Modern Supabase Secret keys (sb_secret_...) are opaque (not JWTs) and must
        # only be sent in `apikey`; legacy service_role JWTs also need Authorization Bearer.
        if not self._service_role_key.startswith("sb_"):
            headers["Authorization"] = f"Bearer {self._service_role_key}"
        if content_type:
            headers["Content-Type"] = content_type
        return headers

    async def get(self, audio_hash: str) -> tuple[bytes, str] | None:
        cached = await self._local.get(audio_hash)
        if cached is not None:
            return cached

        # Check Supabase metadata + storage object via pooled keep-alive client
        try:
            meta_resp = await self._client.get(
                f"{self._base_url}/rest/v1/audio_assets",
                params={"hash": f"eq.{audio_hash}", "select": "storage_path,mime_type"},
                headers=self._headers(),
                timeout=10.0,
            )
            if meta_resp.status_code != 200 or not meta_resp.json():
                return None
            row = meta_resp.json()[0]
            storage_path = row["storage_path"]
            mime_type = row.get("mime_type", "audio/mpeg")

            obj_resp = await self._client.get(
                f"{self._base_url}/storage/v1/object/{self._bucket}/{storage_path}",
                headers=self._headers(),
                timeout=10.0,
            )
            if obj_resp.status_code != 200:
                return None
            audio_bytes = obj_resp.content
            await self._local.save(
                audio_hash,
                audio_bytes,
                mime_type,
                text="",
                language_code="",
                voice_name="",
                provider="supabase",
            )
            return audio_bytes, mime_type
        except Exception as exc:
            logger.warning("Supabase audio cache lookup failed (falling back): %s", exc)
            return None

    async def save(
        self,
        audio_hash: str,
        audio_bytes: bytes,
        mime_type: str,
        *,
        text: str,
        language_code: str,
        voice_name: str,
        provider: str,
    ) -> None:
        await self._local.save(
            audio_hash,
            audio_bytes,
            mime_type,
            text=text,
            language_code=language_code,
            voice_name=voice_name,
            provider=provider,
        )
        storage_path = f"{audio_hash[:2]}/{audio_hash}{_ext_for_mime(mime_type)}"
        try:
            upload_headers = self._headers(content_type=mime_type)
            upload_headers["x-upsert"] = "true"
            upload_resp = await self._client.post(
                f"{self._base_url}/storage/v1/object/{self._bucket}/{storage_path}",
                content=audio_bytes,
                headers=upload_headers,
            )
            if upload_resp.status_code >= 400:
                logger.warning(
                    "Supabase audio upload failed (HTTP %s) for %s: %s",
                    upload_resp.status_code,
                    audio_hash,
                    upload_resp.text[:200],
                )
                return

            meta_headers = self._headers(content_type="application/json")
            meta_headers["Prefer"] = "resolution=merge-duplicates"
            meta_resp = await self._client.post(
                f"{self._base_url}/rest/v1/audio_assets",
                json={
                    "hash": audio_hash,
                    "text": text,
                    "language_code": language_code,
                    "voice_name": voice_name,
                    "provider": provider,
                    "mime_type": mime_type,
                    "storage_path": storage_path,
                    "size_bytes": len(audio_bytes),
                },
                headers=meta_headers,
            )
            if meta_resp.status_code >= 400:
                logger.warning(
                    "Supabase audio_assets metadata upsert failed (HTTP %s) for %s: %s",
                    meta_resp.status_code,
                    audio_hash,
                    meta_resp.text[:200],
                )
        except Exception as exc:
            logger.warning("Supabase audio cache mirror failed (local copy kept): %s", exc)
