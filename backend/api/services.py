"""Service layer.

Combines the two supplied utility modules with the bundled offline dataset,
an in-memory cache and (optionally) OpenRouter web-search verification. The
utility modules themselves are used unchanged.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from collections import OrderedDict, defaultdict
from pathlib import Path

from bs4 import BeautifulSoup

from . import openrouter
from .cache import TTLCache
from .security import (
    is_company_identifier,
    safe_certificate_url,
    safe_director_path,
    safe_external_url,
    safe_falconebiz_path,
)

logger = logging.getLogger(__name__)

WORKSPACE_ROOT = Path(__file__).resolve().parents[2]
if str(WORKSPACE_ROOT) not in sys.path:
    sys.path.insert(0, str(WORKSPACE_ROOT))

import falconebiz_client as fc          # noqa: E402  (path set above)
import startup_recognition_validator as sv  # noqa: E402

DATA_FILE = WORKSPACE_ROOT / "companies.json"
FALCONE_BASE = "https://www.falconebiz.com"
_CIN_RE = re.compile(r"[A-Z]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}")
_LLPIN_RE = re.compile(r"[A-Z]{3}-\d{3,6}")
_SLUG_IDENTIFIER_RE = re.compile(
    rf"(?:^|-)({_CIN_RE.pattern}|{_LLPIN_RE.pattern})$"
)

PROFILE_CACHE = TTLCache(maxsize=150, ttl_seconds=900)
VERIFY_CACHE = TTLCache(maxsize=150, ttl_seconds=1800)
_STARTUP_CACHE = TTLCache(maxsize=100, ttl_seconds=1800)
_INDEX_LOCK = threading.Lock()


# ---------------------------------------------------------------------------
# Local dataset + indexes
# ---------------------------------------------------------------------------
def _load_local() -> list[dict]:
    try:
        with DATA_FILE.open(encoding="utf-8") as handle:
            data = json.load(handle)
        return [item for item in data if isinstance(item, dict)] if isinstance(data, list) else []
    except (OSError, ValueError):
        logger.warning("Could not read %s", DATA_FILE)
        return []


LOCAL_COMPANIES = _load_local()
LOCAL_BY_NAME: dict[str, list[dict]] = defaultdict(list)
LOCAL_BY_CIN: dict[str, dict] = {}
DIRECTOR_BY_NAME: dict[str, list[tuple[dict, dict]]] = defaultdict(list)
DIRECTOR_BY_DIN: dict[str, list[tuple[dict, dict]]] = defaultdict(list)


def norm(value: object) -> str:
    return " ".join(str(value or "").upper().split())


def slug(value: object) -> str:
    return re.sub(r"[^A-Z0-9]+", "-", str(value or "").upper()).strip("-")[:120]


for _company in LOCAL_COMPANIES:
    _name = norm(_company.get("company_name"))
    _cin = str(_company.get("cin") or "").strip().upper()
    _llpin = str(_company.get("llpin") or "").strip().upper()
    if _name:
        LOCAL_BY_NAME[_name].append(_company)
    if _cin:
        LOCAL_BY_CIN[_cin] = _company
    if _llpin:
        LOCAL_BY_CIN[_llpin] = _company
    for _director in _company.get("directors") or []:
        if not isinstance(_director, dict):
            continue
        _pair = (_company, _director)
        if _director.get("name"):
            DIRECTOR_BY_NAME[norm(_director["name"])].append(_pair)
        if _director.get("din"):
            DIRECTOR_BY_DIN[str(_director["din"]).strip()].append(_pair)


def _local_path(company: dict) -> str:
    identifier = str(company.get("cin") or company.get("llpin") or "").strip().upper()
    segment = "LLP" if _LLPIN_RE.fullmatch(identifier) else "company"
    return f"{segment}/{slug(company.get('company_name'))}-{identifier}"


def _safe_website(url: object) -> str | None:
    if not isinstance(url, str) or not url.strip():
        return None
    value = url.strip()
    if value.lower().startswith(("http://", "https://")) and not any(
        ch.isspace() for ch in value
    ):
        return value[:500]
    return None


def _local_profile(company: dict) -> dict:
    data = dict(company)
    data["source"] = "local"
    data["identifier"] = data.get("cin") or data.get("llpin")
    data["profile_url"] = safe_external_url(f"{FALCONE_BASE}/{_local_path(company)}")
    directors = []
    for person in data.get("directors") or []:
        if isinstance(person, dict):
            item = dict(person)
            item["profile_url"] = safe_external_url(item.get("profile_url"))
            directors.append(item)
    data["directors"] = directors
    data["website"] = _safe_website(data.get("website"))
    return data


def _error_label(exc: Exception) -> str:
    """Short, non-sensitive error label; includes HTTP status when available."""
    status = getattr(exc, "status", None)
    return f"{type(exc).__name__}:{status}" if status else type(exc).__name__


def _live_profile(profile: dict) -> dict:
    """Normalise the 26-field profile returned by falconebiz_client."""
    data = {key: profile.get(key) for key in fc.PROFILE_FIELDS}
    if profile.get("llpin"):
        data["llpin"] = profile.get("llpin")
    identifier = str(profile.get("cin") or profile.get("llpin") or "").strip()
    data["identifier"] = identifier or None
    data["source"] = "live"
    name = data.get("company_name") or identifier
    segment = "LLP" if profile.get("llpin") else "company"
    data["profile_url"] = safe_external_url(
        f"{FALCONE_BASE}/{segment}/{slug(name)}-{identifier}" if identifier else ""
    )
    directors = []
    for person in data.get("directors") or []:
        if isinstance(person, dict):
            item = dict(person)
            item["profile_url"] = safe_external_url(item.get("profile_url"))
            directors.append(item)
    data["directors"] = directors
    gst = []
    for record in data.get("gst_details") or []:
        if isinstance(record, dict):
            gst.append({key: record.get(key) for key in (
                "gst_number", "pan", "state", "nature", "registration_date"
            )})
    data["gst_details"] = gst
    data["website"] = _safe_website(data.get("website"))
    return data


def _company_card(company: dict, director: dict | None = None, source: str = "local") -> dict:
    activity = str(company.get("business_activity") or "")
    return {
        "company_name": company.get("company_name"),
        "identifier": company.get("cin") or company.get("llpin"),
        "cin": company.get("cin"),
        "llpin": company.get("llpin"),
        "company_status": company.get("company_status"),
        "company_age": company.get("company_age"),
        "incorporation_date": company.get("incorporation_date"),
        "roc": company.get("roc"),
        "registered_office_address": company.get("registered_office_address"),
        "director_count": company.get("director_count"),
        "business_activity": activity[:280],
        "designation": (director or {}).get("designation"),
        "appointment_date": (director or {}).get("appointment_date"),
        "profile_url": safe_external_url(f"{FALCONE_BASE}/{_local_path(company)}"),
        "source": source,
    }


# ---------------------------------------------------------------------------
# Health / lists
# ---------------------------------------------------------------------------
def health_info() -> dict:
    return {
        "status": "ok",
        "local_companies": len(LOCAL_COMPANIES),
        "falconebiz_client": bool(fc),
        "startup_validator": bool(sv),
        "openrouter_configured": openrouter.is_configured(),
        "database": False,
        "cache_entries": len(PROFILE_CACHE) + len(VERIFY_CACHE) + len(_STARTUP_CACHE),
    }


def list_companies() -> dict:
    return {
        "count": len(LOCAL_COMPANIES),
        "companies": [
            {
                "company_name": item.get("company_name"),
                "cin": item.get("cin"),
                "company_status": item.get("company_status"),
                "director_count": item.get("director_count"),
                "company_age": item.get("company_age"),
            }
            for item in LOCAL_COMPANIES
        ],
    }


# ---------------------------------------------------------------------------
# Company search / profile
# ---------------------------------------------------------------------------
def suggest_companies(query: str, live: bool = True) -> dict:
    needle = norm(query)
    merged: OrderedDict[str, dict] = OrderedDict()

    for company in LOCAL_COMPANIES:
        name = norm(company.get("company_name"))
        identifier = str(company.get("cin") or company.get("llpin") or "").strip()
        if needle in name or needle in identifier.upper():
            item = {
                "value": identifier,
                "label": company.get("company_name"),
                "path": _local_path(company),
                "source": "local",
            }
            merged[identifier.upper() or name] = item

    live_error = None
    if live and len(query) >= 4:
        try:
            payload = fc.fetch_company_suggestions(fc.build_session(), query, timeout=6)
            for entry in fc.parse_suggestions(payload):
                label = " ".join(str(entry.get("label") or "").split())
                path = safe_falconebiz_path(entry.get("path"))
                if not path or not label or label.lower() == "no result found":
                    continue
                key = str(entry.get("value") or "").upper() or norm(label)
                merged[key] = {
                    "value": str(entry.get("value") or ""),
                    "label": label[:150],
                    "path": path,
                    "source": "live",
                }
        except Exception as exc:  # network / WAF / parse - fall back silently
            live_error = _error_label(exc)
            logger.info("Live company suggestions failed: %s", live_error)

    items = list(merged.values())[:10]
    return {
        "query": query,
        "items": items,
        "source": "live+local" if any(i["source"] == "live" for i in items) else "local",
        "live_error": live_error,
    }


def get_company(query: str, live: bool = True) -> dict:
    key = f"profile:{norm(query)}:{int(bool(live))}"
    cached = PROFILE_CACHE.get(key)
    if cached is not None:
        return cached

    local = LOCAL_BY_CIN.get(query.strip().upper())
    if local is None:
        local = (LOCAL_BY_NAME.get(norm(query)) or [None])[0]

    result = None
    live_error = None
    if live:
        try:
            reference = local.get("cin") if local else query
            session = fc.build_session()
            profile = fc.fetch_company_profile(
                session, reference, timeout=8, include_gst_list=True
            )
            if isinstance(profile, dict):
                result = _live_profile(profile)
        except Exception as exc:
            live_error = _error_label(exc)
            logger.info("Live company profile failed: %s", live_error)

    if result is None and local is not None:
        result = _local_profile(local)

    if result is None:
        error = "No company matched that name or CIN. Try a different search term."
        if live_error:
            error = (
                f"No local record matched, and the live lookup failed "
                f"({live_error}). Try again shortly."
            )
        return {
            "found": False,
            "error": error,
            "query": query,
            "source": "none",
            "live_error": live_error,
        }

    result["found"] = True
    result["query"] = query
    result["live_error"] = live_error
    if not live_error:
        PROFILE_CACHE.set(key, result)
    return result


# ---------------------------------------------------------------------------
# Director / owner search
# ---------------------------------------------------------------------------
def suggest_directors(query: str, live: bool = True) -> dict:
    needle = norm(query)
    merged: OrderedDict[str, dict] = OrderedDict()

    for name, pairs in list(DIRECTOR_BY_NAME.items()):
        if needle in name:
            for company, director in pairs:
                din = str(director.get("din") or "")
                path = f"{din}/{slug(director.get('name'))}"
                merged[din or name] = {
                    "din": din,
                    "name": director.get("name"),
                    "path": path,
                    "designation": director.get("designation"),
                    "company_name": company.get("company_name"),
                    "source": "local",
                }

    live_error = None
    if live and len(query) >= 4:
        try:
            payload = fc.fetch_director_suggestions(fc.build_session(), query, timeout=6)
            for entry in fc.parse_suggestions(payload):
                label = " ".join(str(entry.get("label") or "").split())
                path = safe_director_path(entry.get("path"))
                din = str(entry.get("value") or "")
                if not path or not label or not re.fullmatch(r"\d{8}", din):
                    continue
                merged[din] = {
                    "din": din,
                    "name": label[:120],
                    "path": path,
                    "designation": None,
                    "company_name": None,
                    "source": "live",
                }
        except Exception as exc:
            live_error = _error_label(exc)
            logger.info("Live director suggestions failed: %s", live_error)

    items = list(merged.values())[:10]
    return {
        "query": query,
        "items": items,
        "source": "live+local" if any(i["source"] == "live" for i in items) else "local",
        "live_error": live_error,
    }


def _live_director_companies(path: str) -> list[dict]:
    """Parse the CIN/LLPIN company links from a falconebiz director profile."""
    url = f"{FALCONE_BASE}/director/{path}"
    html = fc._request(
        fc.build_session(), "GET", url,
        headers=fc.HTML_HEADERS, timeout=8, expect="text",
    )
    soup = BeautifulSoup(html, "html.parser")
    cards: OrderedDict[str, dict] = OrderedDict()
    for anchor in soup.find_all("a", href=True):
        href = safe_external_url(anchor.get("href"))
        if not href:
            continue
        match = re.search(r"/(?:company|LLP)/([^/?#]+)/?$", href, re.IGNORECASE)
        if not match:
            continue
        identifier_match = _SLUG_IDENTIFIER_RE.search(match.group(1).upper())
        if not identifier_match:
            continue
        identifier = identifier_match.group(1)
        if not is_company_identifier(identifier):
            continue
        label = " ".join(anchor.get_text(" ", strip=True).split())
        if not label or len(label) > 200 or label.upper() == identifier:
            continue
        card = {
            "company_name": label,
            "identifier": identifier,
            "cin": identifier if _CIN_RE.fullmatch(identifier) else None,
            "llpin": identifier if _LLPIN_RE.fullmatch(identifier) else None,
            "company_status": None,
            "company_age": None,
            "incorporation_date": None,
            "roc": None,
            "registered_office_address": None,
            "director_count": None,
            "business_activity": None,
            "designation": None,
            "appointment_date": None,
            "profile_url": href,
            "source": "live",
        }
        local = LOCAL_BY_CIN.get(identifier)
        if local is not None:
            card.update(_company_card(local))
            card["source"] = "live+local"
        cards.setdefault(identifier, card)
    return list(cards.values())


def get_director_companies(
    name: str | None = None, din: str | None = None, live: bool = True
) -> dict:
    key = f"director:{norm(din or '')}:{norm(name or '')}:{int(bool(live))}"
    cached = VERIFY_CACHE.get(key)
    if cached is not None:
        return cached

    cards: OrderedDict[str, dict] = OrderedDict()
    person_name = None
    person_din = din

    pairs: list[tuple[dict, dict]] = []
    if din:
        pairs = list(DIRECTOR_BY_DIN.get(din, []))
    elif name:
        pairs = list(DIRECTOR_BY_NAME.get(norm(name), []))
    for company, director in pairs:
        identifier = str(company.get("cin") or company.get("llpin") or company.get("company_name"))
        cards[identifier] = _company_card(company, director, "local")
        if not person_name:
            person_name = director.get("name")

    live_error = None
    live_path = None
    if din and (name or person_name):
        live_path = f"{din}/{slug(name or person_name)}"
    if live and not live_path:
        try:
            suggestion = suggest_directors(din or name or "", live=True)
            for item in suggestion["items"]:
                if (din and item["din"] == din) or (not din and not item.get("company_name")):
                    live_path = item["path"]
                    person_din = item["din"]
                    person_name = person_name or item["name"]
                    break
        except Exception as exc:
            live_error = _error_label(exc)

    if live and live_path and safe_director_path(live_path):
        try:
            for card in _live_director_companies(live_path):
                identifier = card["identifier"]
                if identifier in cards:
                    existing = cards[identifier]
                    existing.update({k: v for k, v in card.items() if v and k != "source"})
                    existing["source"] = "live+local"
                else:
                    cards[identifier] = card
        except Exception as exc:
            live_error = _error_label(exc)
            logger.info("Live director companies failed: %s", live_error)

    result = {
        "found": bool(cards),
        "name": person_name or name,
        "din": person_din,
        "count": len(cards),
        "companies": list(cards.values()),
        "source": "live+local" if any(c["source"] == "live+local" for c in cards.values())
                  else ("live" if any(c["source"] == "live" for c in cards.values()) else "local"),
        "live_error": live_error,
    }
    if not live_error:
        VERIFY_CACHE.set(key, result)
    return result


# ---------------------------------------------------------------------------
# Startup India / DPIIT validation
# ---------------------------------------------------------------------------
def validate_startup(
    entity_name: str = "", certificate_number: str = "", cert_type: str = "recognition"
) -> dict:
    key = f"startup:{cert_type}:{norm(certificate_number)}:{norm(entity_name)}"
    cached = _STARTUP_CACHE.get(key)
    if cached is not None:
        return cached

    query = {
        "entity_name": entity_name,
        "certificate_number": certificate_number,
        "certificate_type": cert_type,
    }
    try:
        session = sv.create_session()
        payload = sv.build_payload(cert_type, certificate_number or None, entity_name or None)
        response = sv.post_validation_request(session, payload, timeout=12)
        parsed = sv.parse_validation_response(response, payload, cert_type)
        result = {
            "ok": True,
            "found": bool(parsed.get("found")),
            "message": str(parsed.get("message") or "")[:300],
            "certificate_available": bool(parsed.get("certificate_available")),
            "certificate_url": safe_certificate_url(parsed.get("certificate_url")),
            "certificate_type_label": parsed.get("certificate_type_label"),
            "query": query,
            "source": "startupindia.gov.in",
        }
    except Exception as exc:
        logger.info("Startup validation failed: %s", type(exc).__name__)
        result = {
            "ok": False,
            "found": False,
            "message": "The Startup India validation service could not be reached. Please retry.",
            "certificate_available": False,
            "certificate_url": None,
            "certificate_type_label": sv.CERTIFICATE_TYPES.get(cert_type, {}).get("page_label"),
            "query": query,
            "source": "startupindia.gov.in",
        }
    if result.get("ok"):
        _STARTUP_CACHE.set(key, result)
    return result


def check_company_certificates(company_name: str) -> dict:
    """Check both Startup India certificate types for a company name."""
    with ThreadPoolExecutor(max_workers=2) as executor:
        recognition = executor.submit(
            validate_startup, company_name, "", "recognition"
        )
        eighty_iac = executor.submit(
            validate_startup, company_name, "", "eighty-iac"
        )
        return {
            "company_name": company_name,
            "certificates": {
                "recognition": recognition.result(),
                "eighty_iac": eighty_iac.result(),
            },
        }


# ---------------------------------------------------------------------------
# OpenRouter verification
# ---------------------------------------------------------------------------
def verify_company_openrouter(company_name: str) -> dict:
    key = f"openrouter:{norm(company_name)}"
    cached = VERIFY_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        result = openrouter.verify_company(company_name)
        result["ok"] = True
        result["available"] = True
    except openrouter.OpenRouterUnavailableError as exc:
        result = {
            "ok": False,
            "available": openrouter.is_configured(),
            "error": str(exc),
            "verdict": "unavailable",
            "sources": [],
        }
    else:
        VERIFY_CACHE.set(key, result)
    return result
