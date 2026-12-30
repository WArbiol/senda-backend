import asyncio
import json
import logging
import os
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

import httpx

from app.application.gateways import AudioStorage

logger = logging.getLogger(__name__)

_DEFAULT_MAX_ENTRIES = 500
_DEFAULT_MAX_BYTES = 150 * 1024 * 1024


def _ext_for_mime(mime_type: str) -> str:
    if "mpeg" in mime_type or "mp3" in mime_type:
        return ".mp3"
    if "ogg" in mime_type:
        return ".ogg"
    return ".wav"


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    tmp_path = target.parent / f".{target.name}.{uuid.uuid4().hex}.tmp"
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _atomic_write_text(target: Path, text: str) -> None:
    _atomic_write_bytes(target, text.encode("utf-8"))


class LocalDiskAudioStorage(AudioStorage):
    """File-system backed global hash cache (data/audio_cache/) with LRU eviction."""

    def __init__(
        self,
        cache_dir: Path,
        *,
        max_entries: int = _DEFAULT_MAX_ENTRIES,
        max_bytes: int = _DEFAULT_MAX_BYTES,
    ) -> None:
        self._cache_dir = cache_dir
        self._max_entries = max(1, max_entries)
        self._max_bytes = max(1, max_bytes)
        self._lock = threading.Lock()
        self._lru_sizes: OrderedDict[str, int] | None = None
        self._total_bytes = 0
        self._cache_dir.mkdir(parents=True, exist_ok=True)

    def _meta_path(self, audio_hash: str) -> Path:
        return self._cache_dir / f"{audio_hash}.meta.json"

    def _ensure_index_locked(self) -> OrderedDict[str, int]:
        if self._lru_sizes is not None:
            return self._lru_sizes
        entries: list[tuple[int, str, int]] = []
        total = 0
        for meta_path in self._cache_dir.glob("*.meta.json"):
            try:
                stat = meta_path.stat()
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                audio_hash = str(meta.get("hash") or meta_path.name.removesuffix(".meta.json"))
                audio_path = self._cache_dir / str(meta["filename"])
                if not audio_path.exists():
                    meta_path.unlink(missing_ok=True)
                    continue
                size_bytes = int(meta.get("size_bytes") or audio_path.stat().st_size)
                entries.append((stat.st_mtime_ns, audio_hash, size_bytes))
                total += size_bytes
            except Exception:
                continue
        entries.sort(key=lambda item: item[0])
        ordered: OrderedDict[str, int] = OrderedDict()
        for _mtime, audio_hash, size_bytes in entries:
            ordered[audio_hash] = size_bytes
        self._lru_sizes = ordered
        self._total_bytes = total
        return ordered

    def _evict_entry_locked(self, audio_hash: str, index: OrderedDict[str, int]) -> None:
        size_bytes = index.pop(audio_hash, 0)
        self._total_bytes = max(0, self._total_bytes - size_bytes)
        meta_path = self._meta_path(audio_hash)
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                filename = meta.get("filename")
                if isinstance(filename, str) and filename:
                    (self._cache_dir / filename).unlink(missing_ok=True)
            except Exception:
                pass
            meta_path.unlink(missing_ok=True)

    def _get_sync(self, audio_hash: str) -> tuple[bytes, str] | None:
        with self._lock:
            index = self._ensure_index_locked()
            meta_path = self._meta_path(audio_hash)
            if not meta_path.exists():
                index.pop(audio_hash, None)
                return None
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                audio_path = self._cache_dir / meta["filename"]
                if not audio_path.exists():
                    self._evict_entry_locked(audio_hash, index)
                    return None
                data = audio_path.read_bytes()
                os.utime(meta_path, None)
                if audio_hash in index:
                    index.move_to_end(audio_hash)
                else:
                    index[audio_hash] = len(data)
                    self._total_bytes += len(data)
                return data, str(meta["mime_type"])
            except Exception as exc:
                logger.warning("Corrupt audio cache entry for %s: %s", audio_hash, exc)
                return None

    def _save_sync(
        self,
        audio_hash: str,
        audio_bytes: bytes,
        mime_type: str,
        text: str,
        language_code: str,
        voice_name: str,
        provider: str,
    ) -> None:
        with self._lock:
            self._cache_dir.mkdir(parents=True, exist_ok=True)
            index = self._ensure_index_locked()
            filename = f"{audio_hash}{_ext_for_mime(mime_type)}"
            audio_path = self._cache_dir / filename
            _atomic_write_bytes(audio_path, audio_bytes)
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
            _atomic_write_text(
                self._meta_path(audio_hash),
                json.dumps(meta, ensure_ascii=False),
            )
            old_size = index.pop(audio_hash, 0)
            self._total_bytes = max(0, self._total_bytes - old_size) + len(audio_bytes)
            index[audio_hash] = len(audio_bytes)

            while len(index) > self._max_entries or (
                self._total_bytes > self._max_bytes and len(index) > 1
            ):
                lru_hash, _lru_size = next(iter(index.items()))
                if lru_hash == audio_hash and len(index) == 1:
                    break
                self._evict_entry_locked(lru_hash, index)

    async def get(self, audio_hash: str) -> tuple[bytes, str] | None:
        return await asyncio.to_thread(self._get_sync, audio_hash)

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
        await asyncio.to_thread(
            self._save_sync,
            audio_hash,
            audio_bytes,
            mime_type,
            text,
            language_code,
            voice_name,
            provider,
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

    async def aclose(self) -> None:
        await self._client.aclose()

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
