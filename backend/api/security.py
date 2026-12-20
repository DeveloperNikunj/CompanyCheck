"""Input validation and outbound-URL allow-listing.

The external clients are powerful (they accept URLs and paths), so every value
that reaches them is validated here first.  User input is *never* used directly
as a URL: only a tightly validated falconebiz path or a CIN/DIN is passed on.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

# Query strings: printable, business-name characters only.
_QUERY_ALLOWED = re.compile(r"^[A-Za-z0-9 .,&'()\-/]+$")
_DIN_RE = re.compile(r"^\d{8}$")
_CERT_RE = re.compile(r"^DIPP\d{1,10}(?:/IMB)?$", re.IGNORECASE)
# e.g. company/INFOSYS-BPM-LIMITED-U72200KA2002PLC030310
_FALCONE_PATH_RE = re.compile(
    r"^(?:company|LLP)/[A-Za-z0-9\-]{1,160}-[A-Z0-9\-]{5,24}/?$"
)
# e.g. 07516278/ANANTHARAMAN-RADHAKRISHNAN
_DIRECTOR_PATH_RE = re.compile(r"^\d{8}/[A-Za-z0-9\-]{1,120}/?$")
_COMPANY_ID_RE = re.compile(
    r"^(?:[A-Z]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}|[A-Z]{3}-\d{3,6})$"
)
_SAFE_EXTERNAL_URL_RE = re.compile(r"^https://(?:www\.)?falconebiz\.com/\S*$", re.I)

ALLOWED_CERT_TYPES = {"recognition", "eighty-iac"}


def clean_text(value: object, *, min_len: int = 1, max_len: int = 100) -> str:
    """Return a stripped, length-checked, character-checked string or ValueError."""
    if not isinstance(value, str):
        raise ValueError("Expected a text value.")
    text = " ".join(value.split())          # also removes control characters
    if len(text) < min_len or len(text) > max_len:
        raise ValueError(f"Value must be between {min_len} and {max_len} characters.")
    if not _QUERY_ALLOWED.fullmatch(text):
        raise ValueError("Value contains unsupported characters.")
    return text


def clean_din(value: object) -> str:
    din = str(value or "").strip()
    if not _DIN_RE.fullmatch(din):
        raise ValueError("Director Identification Number must be 8 digits.")
    return din


def clean_certificate_number(value: object) -> str:
    number = " ".join(str(value or "").split()).upper()
    if number and not _CERT_RE.fullmatch(number):
        raise ValueError("Certificate numbers look like DIPP260 or DIPP260/IMB.")
    return number


def clean_cert_type(value: object) -> str:
    key = str(value or "").strip().lower().replace("_", "-").replace(" ", "-")
    if key not in ALLOWED_CERT_TYPES:
        raise ValueError("Unsupported certificate type.")
    return key


def parse_bool(value: object, default: bool = True) -> bool:
    if value is None or value == "":
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def safe_falconebiz_path(path: object) -> str | None:
    """Validate a path returned by falconebiz before feeding it back to the client."""
    if not isinstance(path, str):
        return None
    cleaned = path.strip().lstrip("/")
    if ".." in cleaned or "\\" in cleaned or "://" in cleaned or "@" in cleaned:
        return None
    return cleaned if _FALCONE_PATH_RE.fullmatch(cleaned) else None


def safe_director_path(path: object) -> str | None:
    if not isinstance(path, str):
        return None
    cleaned = path.strip().lstrip("/")
    if ".." in cleaned or "\\" in cleaned or "://" in cleaned or "@" in cleaned:
        return None
    return cleaned if _DIRECTOR_PATH_RE.fullmatch(cleaned) else None


def is_company_identifier(value: object) -> bool:
    return isinstance(value, str) and bool(_COMPANY_ID_RE.fullmatch(value.strip()))


def safe_external_url(url: object) -> str | None:
    """Keep only allow-listed falconebiz links (drop unknown external targets)."""
    if not isinstance(url, str):
        return None
    return url.strip() if _SAFE_EXTERNAL_URL_RE.match(url.strip()) else None


def safe_certificate_url(url: object) -> str | None:
    """Only expose certificate PDF links on the official Startup India host."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if url.lower().startswith("https://recognition-be.startupindia.gov.in/") and ".." not in url:
        return url
    return None


def safe_web_url(url: object) -> str | None:
    """Allow only plain https web links (used for web-search citations)."""
    if not isinstance(url, str):
        return None
    url = url.strip()
    if not url or len(url) > 2000 or any(ch.isspace() for ch in url):
        return None
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    if parts.scheme.lower() != "https" or not parts.netloc:
        return None
    if parts.username or parts.password or "@" in parts.netloc:
        return None
    if ".." in parts.path:
        return None
    return url
