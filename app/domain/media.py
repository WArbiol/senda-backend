import base64
import io
import json
import mimetypes
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

MAX_IMAGE_DATA_CHARS = 700_000
MAX_RAW_MEDIA_BYTES = 500_000
MAX_MANIFEST_BYTES = 2 * 1024 * 1024
MAX_TOTAL_MEDIA_BYTES = 30 * 1024 * 1024

_ALLOWED_RASTER_PREFIX_RE = re.compile(
    r"^data:image/(png|jpeg|jpg|webp|gif);base64,[A-Za-z0-9+/=\s]+$",
    re.IGNORECASE,
)
_SVG_DATA_UTF8_RE = re.compile(r"^data:image/svg\+xml(?:;charset=utf-8)?;utf8,", re.IGNORECASE)
_SVG_DATA_BASE64_RE = re.compile(r"^data:image/svg\+xml;base64,", re.IGNORECASE)
_IMG_SRC_RE = re.compile(r"""<img[^>]+src\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))""", re.IGNORECASE)

_FORBIDDEN_SVG_PROLOG_RE = re.compile(
    r"<!\s*(?:doctype|entity)|<\?\s*xml-stylesheet",
    re.IGNORECASE,
)

_ALLOWED_SVG_TAGS = frozenset(
    {
        "svg",
        "g",
        "path",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "text",
        "tspan",
        "defs",
        "lineargradient",
        "radialgradient",
        "stop",
        "marker",
        "clippath",
        "title",
        "desc",
    }
)
_URI_ATTRS = frozenset({"href", "src", "values", "from", "to"})
_DANGEROUS_SCHEME_RE = re.compile(r"(?:javascript|vbscript):|data:text/html", re.IGNORECASE)

ET.register_namespace("", "http://www.w3.org/2000/svg")
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")


def _local_name(tag_or_attr: str) -> str:
    return tag_or_attr.split("}")[-1].lower()


def _is_unsafe_style(style_val: str) -> bool:
    compact = re.sub(r"[\s\x00-\x1f]+", "", style_val).lower()
    unsafe_tokens = ("@import", "expression(", "javascript:", "vbscript:", "data:")
    if any(tok in compact for tok in unsafe_tokens):
        return True
    for match in re.finditer(r"url\(([^)]*)\)", compact):
        inner = match.group(1).strip("\"'")
        if not inner.startswith("#"):
            return True
    return False


def _sanitize_svg_element(elem: ET.Element) -> None:
    for attr_key in list(elem.attrib.keys()):
        local_attr = _local_name(attr_key)
        val = elem.attrib[attr_key]
        compact_val = re.sub(r"[\s\x00-\x1f]+", "", val).lower()
        if local_attr.startswith("on"):
            del elem.attrib[attr_key]
            continue
        if _DANGEROUS_SCHEME_RE.search(compact_val):
            del elem.attrib[attr_key]
            continue
        if local_attr in _URI_ATTRS and not val.strip().startswith("#"):
            del elem.attrib[attr_key]
            continue
        if local_attr == "style" and _is_unsafe_style(val):
            del elem.attrib[attr_key]
            continue

    kept_children: list[ET.Element] = []
    for child in list(elem):
        if _local_name(child.tag) in _ALLOWED_SVG_TAGS:
            _sanitize_svg_element(child)
            kept_children.append(child)
    elem[:] = kept_children


def sanitize_svg_markup(svg: str) -> str | None:
    cleaned = svg.strip()
    if not cleaned or _FORBIDDEN_SVG_PROLOG_RE.search(cleaned):
        return None
    if "<svg" not in cleaned.lower():
        return None
    try:
        root = ET.fromstring(cleaned)
    except ET.ParseError:
        return None
    if _local_name(root.tag) != "svg":
        return None
    _sanitize_svg_element(root)
    serialized = ET.tostring(root, encoding="unicode").strip()
    if not serialized or len(serialized) > MAX_IMAGE_DATA_CHARS:
        return None
    return serialized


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

    # Raw inline SVG markup or XML/DOCTYPE-prefixed SVG -> normalize to UTF-8 data URI
    lowered = trimmed.lower()
    if lowered.startswith("<svg") or lowered.startswith("<!doctype") or lowered.startswith("<?xml"):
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


def _read_zip_entry_limited(zf: zipfile.ZipFile, name: str, max_bytes: int) -> bytes | None:
    buf = bytearray()
    with zf.open(name, "r") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            buf.extend(chunk)
            if len(buf) > max_bytes:
                return None
    return bytes(buf)


def extract_apkg_media_map(apkg_bytes: bytes) -> dict[str, bytes]:
    """Read embedded media files from an Anki .apkg ZIP archive with strict byte caps."""
    media_files: dict[str, bytes] = {}
    total_bytes = 0
    try:
        with zipfile.ZipFile(io.BytesIO(apkg_bytes), "r") as zf:
            names = set(zf.namelist())
            if "media" not in names:
                return media_files
            raw_manifest = _read_zip_entry_limited(zf, "media", MAX_MANIFEST_BYTES)
            if raw_manifest is None:
                return media_files
            try:
                manifest = json.loads(raw_manifest.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return media_files
            if not isinstance(manifest, dict):
                return media_files
            for zip_key, filename in manifest.items():
                if not isinstance(filename, str) or zip_key not in names:
                    continue
                entry_bytes = _read_zip_entry_limited(zf, zip_key, MAX_RAW_MEDIA_BYTES)
                if entry_bytes is None:
                    continue
                if total_bytes + len(entry_bytes) > MAX_TOTAL_MEDIA_BYTES:
                    continue
                media_files[filename] = entry_bytes
                total_bytes += len(entry_bytes)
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
