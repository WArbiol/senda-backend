import base64
import io
import json
import mimetypes
import re
import urllib.parse
import zipfile

MAX_IMAGE_DATA_CHARS = 700_000
MAX_RAW_MEDIA_BYTES = 500_000

_ALLOWED_RASTER_PREFIX_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$",
    re.IGNORECASE,
)
_SVG_DATA_UTF8_RE = re.compile(r"^data:image/svg\+xml(?:;charset=utf-8)?;utf8,", re.IGNORECASE)
_SVG_DATA_BASE64_RE = re.compile(r"^data:image/svg\+xml;base64,", re.IGNORECASE)
_IMG_SRC_RE = re.compile(r"""<img[^>]+src\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", re.IGNORECASE)

_DANGEROUS_SVG_TAGS_RE = re.compile(
    r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*>.*?<\s*/\s*\1\s*>|"
    r"<\s*(script|foreignObject|iframe|object|embed)\b[^>]*/?\s*>",
    re.IGNORECASE | re.DOTALL,
)
_EVENT_HANDLER_ATTR_RE = re.compile(
    r"""\s+on[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)""",
    re.IGNORECASE,
)
_JS_URI_RE = re.compile(r"javascript\s*:", re.IGNORECASE)


def sanitize_svg_markup(svg: str) -> str | None:
    cleaned = svg.strip()
    if not cleaned.lower().startswith("<svg") or "</svg>" not in cleaned.lower():
        return None
    cleaned = _DANGEROUS_SVG_TAGS_RE.sub("", cleaned)
    cleaned = _EVENT_HANDLER_ATTR_RE.sub("", cleaned)
    cleaned = _JS_URI_RE.sub("", cleaned)
    if len(cleaned) > MAX_IMAGE_DATA_CHARS:
        return None
    return cleaned


def _encode_svg_data_uri(safe_svg: str) -> str:
    quoted = urllib.parse.quote(safe_svg, safe=":/=?#[]@!$&()*+,;-._~")
    return f"data:image/svg+xml;utf8,{quoted}"


def sanitize_card_image_data(raw: str | None) -> str | None:
    """Validate and normalize inline card image data (SVG or raster data URI)."""
    if raw is None or not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    if not trimmed or len(trimmed) > MAX_IMAGE_DATA_CHARS:
        return None

    # Raw inline SVG markup -> normalize to UTF-8 data URI
    if trimmed.lower().startswith("<svg"):
        safe_svg = sanitize_svg_markup(trimmed)
        return _encode_svg_data_uri(safe_svg) if safe_svg is not None else None

    # UTF-8 SVG data URI
    m_utf8 = _SVG_DATA_UTF8_RE.match(trimmed)
    if m_utf8:
        body = trimmed[m_utf8.end() :]
        decoded = urllib.parse.unquote(body)
        safe_svg = sanitize_svg_markup(decoded)
        return _encode_svg_data_uri(safe_svg) if safe_svg is not None else None

    # Base64 SVG data URI
    m_b64 = _SVG_DATA_BASE64_RE.match(trimmed)
    if m_b64:
        try:
            decoded_svg = base64.b64decode(trimmed[m_b64.end() :], validate=True).decode("utf-8")
        except Exception:
            return None
        safe_svg = sanitize_svg_markup(decoded_svg)
        return _encode_svg_data_uri(safe_svg) if safe_svg is not None else None

    # Raster data URI (PNG / JPEG / WebP / GIF)
    if _ALLOWED_RASTER_PREFIX_RE.match(trimmed):
        compact = re.sub(r"\s+", "", trimmed)
        return compact if len(compact) <= MAX_IMAGE_DATA_CHARS else None

    return None


def extract_apkg_media_map(apkg_bytes: bytes) -> dict[str, bytes]:
    """Read embedded media files from an Anki .apkg ZIP archive when available."""
    media_files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(io.BytesIO(apkg_bytes), "r") as zf:
            names = set(zf.namelist())
            if "media" not in names:
                return media_files
            raw_manifest = zf.read("media")
            try:
                manifest = json.loads(raw_manifest.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return media_files
            if not isinstance(manifest, dict):
                return media_files
            for zip_key, filename in manifest.items():
                if not isinstance(filename, str) or zip_key not in names:
                    continue
                info = zf.getinfo(zip_key)
                if info.file_size > MAX_RAW_MEDIA_BYTES:
                    continue
                media_files[filename] = zf.read(zip_key)
    except zipfile.BadZipFile:
        return {}
    return media_files


def extract_first_image_from_html(
    raw_html: str,
    media_map: dict[str, bytes] | None = None,
) -> str | None:
    """Extract and sanitize the first usable <img> source from Anki HTML."""
    if not raw_html:
        return None
    for match in _IMG_SRC_RE.finditer(raw_html):
        src = (match.group(1) or match.group(2) or match.group(3) or "").strip()
        if not src:
            continue
        if src.lower().startswith("data:image/"):
            sanitized = sanitize_card_image_data(src)
            if sanitized is not None:
                return sanitized
            continue
        if media_map and src in media_map:
            raw_bytes = media_map[src]
            if len(raw_bytes) > MAX_RAW_MEDIA_BYTES:
                continue
            ext = src.rsplit(".", 1)[-1].lower() if "." in src else ""
            if ext == "svg":
                try:
                    return sanitize_card_image_data(raw_bytes.decode("utf-8"))
                except UnicodeDecodeError:
                    continue
            mime, _ = mimetypes.guess_type(src)
            if mime not in {"image/png", "image/jpeg", "image/webp", "image/gif"}:
                continue
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            sanitized = sanitize_card_image_data(f"data:{mime};base64,{b64}")
            if sanitized is not None:
                return sanitized
    return None
