#!/usr/bin/env python3
"""
falconebiz_client.py - direct client for the data endpoints behind
https://www.falconebiz.com/ (Falcon eBiz Pvt Ltd).

===========================================================================
LIBRARIES USED
===========================================================================
  Third-party (install with pip):
    * requests        - HTTP calls to the endpoints
    * beautifulsoup4  - parsing of the HTML (company profile page, GST list
                        page, and the HTML fragments returned by the
                        documents / reviews endpoints)

  Standard library only (no install needed):
    argparse, csv, datetime, json, os, re, sys, time, urllib.parse

  Install command:
    pip install requests beautifulsoup4

===========================================================================
ENDPOINTS REPRODUCED (found in the site's page source / JavaScript)
===========================================================================
  Public front-end endpoints (no API key, form-urlencoded POST):

    1. POST /company/models/search-company.php
         data: search=<term>&ser_len=<len(term)>      (term > 3 chars)
         returns JSON array: [{"value","label","path"}, ...]
         Used by the "COMPANY/LLP" autocomplete on every page.

    2. POST /company/models/search-director.php
         data: search=<term>&ser_len=<len(term)>      (term > 3 chars)
         returns JSON array: [{"value":"DIN","label":"NAME","path":"DIN/NAME"}, ...]

    3. POST /company/models/search-pincode.php
         data: search=<term>&ser_len=<len(term)>
         returns JSON array: [{"value":"560001","label":"560001","path":"560001.html"}, ...]

    4. POST /models/search_company_pincode.php
         data: pincode=<6 digit pincode>
         returns plain text "1" when the pincode has a directory page, else ""

    5. POST /company/models/get_buy_documents.php
         data: com_id=<numeric company id>
         returns an HTML fragment with the document / report packages.
         READ-ONLY: it only renders prices and links, nothing is ordered.

    6. POST /models/get_service_reviews.php
         data: sc_id=<numeric service id>
         returns an HTML fragment with customer reviews.

  Server-rendered company data pages (plain GET, no API key, parsed with
  BeautifulSoup - these hold the full company profile):

    7. GET /company/<COMPANY-SLUG>-<CIN>
         The complete company profile: CIN, status, age, capital, category,
         class, incorporation date, ROC, registration number, activity,
         AGM / balance-sheet dates, active charges, address, masked contact
         details, directors table and GST table. The page also embeds a
         schema.org JSON-LD block (company name, CIN, address, postal code,
         founding / modified dates, financials date).
       LLPs use GET /LLP/<LLP-SLUG>-<LLPIN> instead; those pages have an
       "LLP INFORMATION" table and a "PARTNERS" table, parsed the same way.

    8. GET /gst/GST-NUMBER-OF-<NAME>-<CIN>
         Linked from the profile as "SEE OTHER GST NUMBERS". Lists every GST
         registration of the company (GSTIN/PAN masked by the site).

  Official paid API (https://www.falconebiz.com/api/...), documented on
  /services/api_master/*.html:
    GET /api/company_details   headers: Authorization, Company, Domain
    GET /api/director_details  headers: Authorization, Din, Domain
    GET /api/search_company    headers: Authorization, Company, Domain
    GET /api/order_documents   headers: Authorization, Company, Domain
    GET /api/verify_gst        headers: Authorization, Gstin, Domain
    GET /api/get_gstin         headers: Authorization, Name, Domain
  These need a paid API key (--api-key or FALCONEBIZ_API_KEY env var).

===========================================================================
USAGE
===========================================================================
  Full company profile (the detailed record):
  python falconebiz_client.py profile U85110KA1998PTC023569
  python falconebiz_client.py profile ADF-0439
  python falconebiz_client.py profile "LLP/NIWASCARE-SERVICES-LLP-ADF-0439"
  python falconebiz_client.py company "infosys" --full
  python falconebiz_client.py company "infosys" --full -o companies.json
  python falconebiz_client.py profile "company/MM-JOHNSON-NETWORK-PRIVATE-LIMITED-U85110KA1998PTC023569"
  python falconebiz_client.py profile "https://www.falconebiz.com/company/INFOSYS-LIMITED-L85110KA1981PLC013115"
  python falconebiz_client.py profile U85110KA1998PTC023569 -o profile.json
  python falconebiz_client.py profile U85110KA1998PTC023569 -o profile.csv
  python falconebiz_client.py profile U85110KA1998PTC023569 --no-gst-list

  Other commands:
  python falconebiz_client.py company "infosys"
  python falconebiz_client.py director "rajesh kumar"
  python falconebiz_client.py pincode "5600"
  python falconebiz_client.py check-pincode 560001
  python falconebiz_client.py documents 933501
  python falconebiz_client.py reviews 75
  python falconebiz_client.py company "infosys" -o result.csv

  Official API (needs key):
  python falconebiz_client.py verify-gst 24AAACA9580A1Z1 --api-key YOUR_KEY
  python falconebiz_client.py company-details L85110KA1981PLC013115 --api-key YOUR_KEY
  python falconebiz_client.py director-details 07182956 --api-key YOUR_KEY
  python falconebiz_client.py api-search "infosys" --api-key YOUR_KEY
  python falconebiz_client.py order-documents U93000MH2015PTC267169 --api-key YOUR_KEY
  python falconebiz_client.py pan-to-gst AABCU9603R --api-key YOUR_KEY
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import time
from datetime import datetime
from typing import Any, Iterable
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup


# ===========================================================================
# 1. CONFIGURATION
# ===========================================================================
BASE_URL = "https://www.falconebiz.com"
DEFAULT_TIMEOUT = 20          # seconds per HTTP request
MAX_RETRIES = 3               # attempts for timeouts / transient 5xx / 429
RETRY_BACKOFF_SECONDS = 1.5   # multiplied by the attempt number
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Public front-end endpoints (hit by the site's jQuery/AJAX code itself).
ENDPOINTS = {
    "search_company": "/company/models/search-company.php",
    "search_director": "/company/models/search-director.php",
    "search_pincode": "/company/models/search-pincode.php",
    "check_pincode": "/models/search_company_pincode.php",
    "buy_documents": "/company/models/get_buy_documents.php",
    "service_reviews": "/models/get_service_reviews.php",
}

# Official documented REST API (paid key required, GET + custom headers).
API_ENDPOINTS = {
    "company_details": "/api/company_details",
    "director_details": "/api/director_details",
    "search_company": "/api/search_company",
    "order_documents": "/api/order_documents",
    "verify_gst": "/api/verify_gst",
    "get_gstin": "/api/get_gstin",
}

BROWSER_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "en-US,en;q=0.9",
    "X-Requested-With": "XMLHttpRequest",
    "Referer": BASE_URL + "/",
    "Origin": BASE_URL,
}

HTML_HEADERS = {
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Referer": BASE_URL + "/",
}

MIN_SUGGESTION_LENGTH = 4  # the site's JS only queries when term.length > 3

# Exact field order of a company profile record. LLP records are identical
# except that "llpin" takes the place of "cin" (LLPs have no CIN).
PROFILE_FIELDS = [
    "company_name",
    "cin",
    "last_updated",
    "company_status",
    "company_age",
    "authorized_capital",
    "paid_up_capital",
    "financials_filed_date",
    "active_charges",
    "company_type",
    "company_class",
    "company_category",
    "incorporation_date",
    "roc",
    "registration_number",
    "director_count",
    "directors",
    "business_activity",
    "registered_office_address",
    "postal_code",
    "last_agm_date",
    "last_balance_sheet_date",
    "contact_number",
    "email",
    "website",
    "gst_details",
]

LLP_PROFILE_FIELDS = [
    "llpin" if field == "cin" else field for field in PROFILE_FIELDS
]


# ===========================================================================
# 2. EXCEPTIONS
# ===========================================================================
class FalconEbizError(Exception):
    """Base class for every error raised by this client."""


class HttpError(FalconEbizError):
    """The server answered with an unexpected HTTP status code."""

    def __init__(self, status: int, url: str, body_preview: str = "",
                 location: str = ""):
        self.status = status
        self.url = url
        self.body_preview = body_preview
        self.location = location
        msg = f"HTTP {status} from {url}"
        if location:
            msg += f" (redirects to {location})"
        if body_preview:
            msg += f" | response: {body_preview[:200]!r}"
        super().__init__(msg)


class ApiError(FalconEbizError):
    """The server replied with something that is not the expected payload."""


class InvalidQueryError(FalconEbizError):
    """The server rejected the query (e.g. 'Invalid Request', no such company)."""


class ConfigurationError(FalconEbizError):
    """Missing or invalid client configuration (e.g. API key)."""


# ===========================================================================
# 3. HTTP HELPERS
# ===========================================================================
def build_session() -> requests.Session:
    """Create a session that looks like the browser's AJAX requests.

    Set ``FALCONEBIZ_PROXY_URL`` (http/https) when the host's egress IP is
    blocked by the upstream site's WAF and requests must go through a proxy.
    """
    session = requests.Session()
    session.headers.update(BROWSER_HEADERS)
    proxy = os.environ.get("FALCONEBIZ_PROXY_URL", "").strip()
    if proxy and urlparse(proxy).scheme in ("http", "https"):
        session.proxies.update({"http": proxy, "https": proxy})
    return session


def _preview(response: requests.Response, limit: int = 300) -> str:
    try:
        return " ".join(response.text.split())[:limit]
    except Exception:  # pragma: no cover - defensive
        return ""


def _request(
    session: requests.Session,
    method: str,
    url: str,
    *,
    data: dict | None = None,
    headers: dict | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    expect: str = "json",
    allow_redirects: bool = True,
) -> Any:
    """Send a request with retries and return parsed JSON or text.

    Retries on timeouts, connection errors and transient status codes
    (429/500/502/503/504). Fails fast on other status codes (e.g. 403).
    """
    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = session.request(
                method, url, data=data, headers=headers, timeout=timeout,
                allow_redirects=allow_redirects,
            )
        except requests.Timeout as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS * attempt)
                continue
            raise FalconEbizError(
                f"Request to {url} timed out after {timeout}s "
                f"({MAX_RETRIES} attempts)."
            ) from exc
        except requests.ConnectionError as exc:
            last_error = exc
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS * attempt)
                continue
            raise FalconEbizError(f"Could not connect to {url}: {exc}") from exc

        if response.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
            time.sleep(RETRY_BACKOFF_SECONDS * attempt)
            continue

        if response.status_code != 200:
            hint = ""
            if response.status_code == 403:
                hint = " (the site's WAF blocks non-browser clients or this IP)"
            raise HttpError(
                response.status_code,
                url,
                _preview(response) + hint,
                location=response.headers.get("Location", ""),
            )

        if expect == "text":
            return response.text

        # expect == "json"
        try:
            return response.json()
        except ValueError as exc:
            raise ApiError(
                f"Expected JSON from {url} but could not decode it: "
                f"{_preview(response)}"
            ) from exc

    raise FalconEbizError(f"Request to {url} failed: {last_error}")


def post_form(
    session: requests.Session,
    endpoint_key: str,
    data: dict[str, Any],
    *,
    timeout: float = DEFAULT_TIMEOUT,
    expect: str = "json",
) -> Any:
    """POST an urlencoded form to one of the public front-end endpoints."""
    url = urljoin(BASE_URL + "/", ENDPOINTS[endpoint_key].lstrip("/"))
    return _request(
        session,
        "POST",
        url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        timeout=timeout,
        expect=expect,
    )


def _absolute_url(path_or_url: str) -> str:
    return urljoin(BASE_URL + "/", path_or_url.strip())


# ===========================================================================
# 4. FETCHING FUNCTIONS (one per endpoint)
# ===========================================================================
def _suggestion_query(session: requests.Session, endpoint_key: str, term: str,
                      timeout: float) -> Any:
    term = (term or "").strip()
    if len(term) < MIN_SUGGESTION_LENGTH:
        raise InvalidQueryError(
            f"Search term must be at least {MIN_SUGGESTION_LENGTH} characters "
            f"(the site only queries after 3 characters); got {term!r}."
        )
    # The site's JS sends ser_len = term.length; the server validates it.
    return post_form(
        session,
        endpoint_key,
        {"search": term, "ser_len": len(term)},
        timeout=timeout,
    )


def fetch_company_suggestions(session: requests.Session, term: str,
                              timeout: float = DEFAULT_TIMEOUT) -> Any:
    """POST /company/models/search-company.php"""
    return _suggestion_query(session, "search_company", term, timeout)


def fetch_director_suggestions(session: requests.Session, term: str,
                               timeout: float = DEFAULT_TIMEOUT) -> Any:
    """POST /company/models/search-director.php"""
    return _suggestion_query(session, "search_director", term, timeout)


def fetch_pincode_suggestions(session: requests.Session, term: str,
                              timeout: float = DEFAULT_TIMEOUT) -> Any:
    """POST /company/models/search-pincode.php (no minimum length on the site)."""
    term = (term or "").strip()
    if not term:
        raise InvalidQueryError("Pincode search term must not be empty.")
    return post_form(
        session,
        "search_pincode",
        {"search": term, "ser_len": len(term)},
        timeout=timeout,
    )


def fetch_pincode_check(session: requests.Session, pincode: str,
                        timeout: float = DEFAULT_TIMEOUT) -> bool:
    """POST /models/search_company_pincode.php -> True if data exists."""
    pincode = (pincode or "").strip()
    if len(pincode) != 6 or not pincode.isdigit():
        raise InvalidQueryError(
            f"Pincode must be exactly 6 digits; got {pincode!r}."
        )
    text = post_form(
        session,
        "check_pincode",
        {"pincode": pincode},
        timeout=timeout,
        expect="text",
    )
    return text.strip() == "1"


def fetch_documents_html(session: requests.Session, com_id: int,
                         timeout: float = DEFAULT_TIMEOUT) -> str:
    """POST /company/models/get_buy_documents.php (HTML fragment)."""
    if com_id <= 0:
        raise InvalidQueryError("com_id must be a positive integer.")
    html = post_form(
        session,
        "buy_documents",
        {"com_id": com_id},
        timeout=timeout,
        expect="text",
    )
    if not isinstance(html, str) or "content-box" not in html:
        raise ApiError(
            "Unexpected response from get_buy_documents.php: "
            f"{str(html)[:200]!r}"
        )
    return html


def fetch_reviews_html(session: requests.Session, sc_id: int,
                       timeout: float = DEFAULT_TIMEOUT) -> str:
    """POST /models/get_service_reviews.php (HTML fragment)."""
    if sc_id <= 0:
        raise InvalidQueryError("sc_id must be a positive integer.")
    html = post_form(
        session,
        "service_reviews",
        {"sc_id": sc_id},
        timeout=timeout,
        expect="text",
    )
    if not isinstance(html, str):
        raise ApiError("Unexpected response from get_service_reviews.php.")
    return html


def fetch_company_page(session: requests.Session, url: str,
                       timeout: float = DEFAULT_TIMEOUT) -> str:
    """GET /company/<SLUG>-<CIN> or /LLP/<SLUG>-<LLPIN> - the profile page."""
    try:
        html = _request(
            session,
            "GET",
            url,
            headers=HTML_HEADERS,
            timeout=timeout,
            expect="text",
            allow_redirects=False,
        )
    except HttpError as exc:
        if exc.status in (301, 302, 303, 307, 308):
            raise InvalidQueryError(
                f"No company profile at {url} (the site redirected to "
                f"{exc.location or 'another page'})."
            ) from exc
        raise
    if "COMPANY INFORMATION" not in html and "LLP INFORMATION" not in html:
        raise ApiError(
            f"The page at {url} does not contain a COMPANY / LLP INFORMATION "
            "section; the site layout may have changed."
        )
    return html


def fetch_gst_list_page(session: requests.Session, url: str,
                        timeout: float = DEFAULT_TIMEOUT) -> str | None:
    """GET the 'SEE OTHER GST NUMBERS' page; return None if unavailable."""
    try:
        return _request(
            session,
            "GET",
            url,
            headers=HTML_HEADERS,
            timeout=timeout,
            expect="text",
            allow_redirects=False,
        )
    except FalconEbizError:
        return None


def resolve_company_url(session: requests.Session, reference: str,
                        timeout: float = DEFAULT_TIMEOUT) -> str:
    """Turn a URL, a 'company/...' or 'LLP/...' path, a CIN/LLPIN or a name into a profile URL."""
    reference = (reference or "").strip()
    if not reference:
        raise InvalidQueryError("Company reference must not be empty.")

    if reference.startswith(("http://", "https://")):
        host = urlparse(reference).netloc.lower()
        if host not in ("www.falconebiz.com", "falconebiz.com"):
            raise InvalidQueryError(
                f"Only falconebiz.com company / LLP URLs are supported; got {reference!r}."
            )
        return reference

    cleaned = reference.lstrip("/")
    if cleaned.lower().startswith("company/"):
        return _absolute_url("company/" + cleaned[len("company/"):])
    if cleaned.lower().startswith("llp/"):
        return _absolute_url("LLP/" + cleaned[len("llp/"):])

    # Otherwise use the site's own company search (accepts name or CIN/LLPIN).
    items = parse_suggestions(
        fetch_company_suggestions(session, reference, timeout=timeout)
    )
    # The endpoint answers [{"value":"","label":"No Result Found","path":""}]
    # when nothing matches; drop those placeholder rows.
    usable = [
        item for item in items
        if item["path"].strip() and item["label"].strip().lower() != "no result found"
    ]
    if not usable:
        raise InvalidQueryError(
            f"No company, LLP or CIN matching {reference!r} was found."
        )
    for item in usable:
        if item["value"].lower() == reference.lower():
            return _absolute_url(item["path"])
    return _absolute_url(usable[0]["path"])


def fetch_company_profile(session: requests.Session, reference: str,
                          timeout: float = DEFAULT_TIMEOUT,
                          include_gst_list: bool = True) -> dict[str, Any]:
    """Fetch and parse the full company profile for a URL / path / CIN / name."""
    url = resolve_company_url(session, reference, timeout=timeout)
    html = fetch_company_page(session, url, timeout=timeout)

    gst_list_html = None
    if include_gst_list:
        gst_url = find_gst_list_url(html)
        if gst_url:
            gst_list_html = fetch_gst_list_page(session, gst_url, timeout=timeout)
            if gst_list_html is None:
                print(
                    f"Warning: could not load GST list page {gst_url}; "
                    "using the GST table on the company page.",
                    file=sys.stderr,
                )

    return parse_company_profile(html, gst_list_html=gst_list_html)


def fetch_official_api(session: requests.Session, endpoint_key: str,
                       param_header: tuple[str, str], api_key: str,
                       domain: str, timeout: float = DEFAULT_TIMEOUT) -> Any:
    """GET one of the documented paid endpoints: /api/<name>."""
    if not api_key:
        raise ConfigurationError(
            "This endpoint is part of the paid official API and needs a key. "
            "Pass --api-key YOUR_KEY or set the FALCONEBIZ_API_KEY environment "
            "variable (the site returns error_code 205 without a valid key)."
        )
    if not domain:
        raise ConfigurationError("A domain is required (pass --domain).")

    url = urljoin(BASE_URL + "/", API_ENDPOINTS[endpoint_key].lstrip("/"))
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Authorization": api_key,
        "Domain": domain,
        param_header[0]: param_header[1],
        "User-Agent": USER_AGENT,
    }
    payload = _request(session, "GET", url, headers=headers, timeout=timeout)

    # Error shape: [{"error_code":"205","error_msg":"Access Denied - Invalid API"}]
    _raise_for_api_error(payload)
    return payload


# ===========================================================================
# 5. PARSING
# ===========================================================================
def _raise_for_api_error(payload: Any) -> None:
    """Convert an API error payload into an ApiError; ignore normal data."""
    candidates: Iterable[Any]
    if isinstance(payload, list):
        candidates = payload
    elif isinstance(payload, dict):
        candidates = [payload]
    else:
        return

    for item in candidates:
        if isinstance(item, dict) and "error_code" in item and "error_msg" in item:
            raise ApiError(
                f"API error {item['error_code']}: {item['error_msg']}"
            )


def parse_suggestions(payload: Any) -> list[dict[str, str]]:
    """Validate and normalise a JSON suggestion array."""
    _raise_for_api_error(payload)
    if not isinstance(payload, list):
        raise ApiError(
            "Expected a JSON array of suggestions, got "
            f"{type(payload).__name__}: {str(payload)[:200]!r}"
        )

    items: list[dict[str, str]] = []
    for entry in payload:
        if not isinstance(entry, dict) or "label" not in entry:
            raise ApiError(f"Unexpected suggestion entry: {entry!r}")
        if str(entry.get("label", "")).strip().lower() == "invalid request":
            raise InvalidQueryError(
                "The server rejected the search term as 'Invalid Request' "
                "(check that ser_len matches the term length and the term is valid)."
            )
        items.append(
            {
                "value": str(entry.get("value", "")),
                "label": str(entry.get("label", "")),
                "path": str(entry.get("path", "")).replace("\\/", "/"),
            }
        )
    return items


def parse_documents_html(html: str) -> list[dict[str, Any]]:
    """Extract the document packages from the get_buy_documents.php HTML fragment."""
    soup = BeautifulSoup(html, "html.parser")
    records: list[dict[str, Any]] = []

    for card in soup.select(".card"):
        title_el = card.select_one(".card-body h4") or card.select_one("h4")
        if title_el is None:
            continue
        card_text = card.get_text(" ", strip=True)

        price_el = card.select_one("p strong")
        price = price_el.get_text(strip=True) if price_el else None

        tat_match = re.search(r"TAT\s*-\s*(.+?)\s*\*", card_text)
        tat = tat_match.group(1).strip() if tat_match else None

        review_link = card.select_one("a.modelopen")
        reviews_count = None
        service_id = None
        if review_link is not None:
            service_id = review_link.get("data-id")
            count_match = re.search(r"(\d+)\s+Review", review_link.get_text(" ", strip=True))
            reviews_count = int(count_match.group(1)) if count_match else None

        buy_el = card.select_one("button[onclick]")
        buy_url = None
        if buy_el is not None:
            url_match = re.search(r'href="([^"]+)"', buy_el.get("onclick", ""))
            if url_match:
                buy_url = url_match.group(1)

        records.append(
            {
                "title": title_el.get_text(strip=True),
                "price": price,
                "tat": tat,
                "reviews_count": reviews_count,
                "service_id": service_id,
                "buy_url": buy_url,
            }
        )

    if not records:
        raise ApiError("No document packages found in the returned HTML fragment.")
    return records


def parse_reviews_html(html: str) -> list[dict[str, Any]]:
    """Extract reviews from the get_service_reviews.php HTML fragment."""
    soup = BeautifulSoup(html, "html.parser")
    records: list[dict[str, Any]] = []

    for box in soup.select(".review-box"):
        name_el = box.select_one(".rev-header h4") or box.select_one("h4")
        text_el = box.select_one(".rev-text")
        filled = len(box.select(".rating span.fa-star"))  # not fa-star-o
        total = len(box.select(".rating span"))
        records.append(
            {
                "reviewer": name_el.get_text(strip=True) if name_el else None,
                "rating": filled,
                "max_rating": total or 5,
                "review": " ".join(text_el.get_text(" ", strip=True).split()) if text_el else None,
            }
        )
    return records


# ---------------------------------------------------------------------------
# 5b. COMPANY PROFILE PARSING (server-rendered page + JSON-LD)
# ---------------------------------------------------------------------------
_ORDINAL_SPACE_RE = re.compile(r"(\d)\s+(st|nd|rd|th)\b", re.IGNORECASE)


def _norm(text: Any) -> str:
    """Collapse whitespace / non-breaking spaces into single spaces."""
    return " ".join(str(text or "").replace("\xa0", " ").split())


def _fix_ordinals(text: str) -> str:
    """'1 st April, 1998' (from <sup>) -> '1st April, 1998'."""
    return _ORDINAL_SPACE_RE.sub(r"\1\2", text)


def _parse_page_date(text: Any) -> str | None:
    """Convert site dates ('1st April, 1998', ISO timestamps) to YYYY-MM-DD."""
    value = _fix_ordinals(_norm(text))
    if not value:
        return None
    iso = re.search(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", value)
    if iso:
        return iso.group(0)
    match = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+),?\s+(\d{4})\b", value
    )
    if match:
        day, month, year = match.groups()
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(
                    f"{int(day)} {month.capitalize()} {year}", fmt
                ).strftime("%Y-%m-%d")
            except ValueError:
                continue
    return None


def _parse_rupees(text: Any) -> int | None:
    """'₹2,00,000' -> 200000. Returns None if no digits are present."""
    digits = re.sub(r"[^\d]", "", _norm(text))
    return int(digits) if digits else None


def _clean_cell(td: Any) -> str | None:
    """Text of a table cell with site buttons / login prompts removed."""
    if td is None:
        return None
    text = _fix_ordinals(_norm(td.get_text(" ", strip=True)))
    if not text:
        return None
    if "CLICK HERE TO LOGIN" in text.upper():
        return None
    text = re.sub(
        r"\s*(UNLOCK NOW|UNLOCK WITH GOLD|KNOW MORE)\s*$", "", text, flags=re.IGNORECASE
    ).strip()
    return text or None


def _table_to_rows(table: Any) -> dict[str, Any]:
    """Map lower-cased row label -> value <td> for a two-column info table."""
    rows: dict[str, Any] = {}
    for tr in table.find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if len(cells) < 2:
            continue
        label = _norm(cells[0].get_text(" ", strip=True)).rstrip(":").strip().lower()
        if label and label not in rows:
            rows[label] = cells[1]
    return rows


def _row_text(rows: dict[str, Any], label: str) -> str | None:
    td = rows.get(label.lower())
    return _clean_cell(td) if td is not None else None


def _extract_jsonld(soup: BeautifulSoup) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the Organization and WebPage nodes of the page's JSON-LD block."""
    org: dict[str, Any] = {}
    page: dict[str, Any] = {}
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except (ValueError, TypeError):
            continue
        if isinstance(data, dict):
            nodes = data.get("@graph", [data])
        elif isinstance(data, list):
            nodes = data
        else:
            continue
        for node in nodes:
            if not isinstance(node, dict):
                continue
            raw_type = node.get("@type")
            types = raw_type if isinstance(raw_type, list) else [raw_type]
            if "Organization" in types and not org:
                org = node
            if "WebPage" in types and not page:
                page = node
    return org, page


def _parse_directors(section: Any) -> list[dict[str, Any]]:
    """Parse the DIRECTORS table (cells carry data-label attributes)."""
    directors: list[dict[str, Any]] = []
    if section is None:
        return directors
    table = section.find("table")
    if table is None:
        return directors

    for tr in table.find_all("tr"):
        by_label: dict[str, Any] = {}
        for td in tr.find_all("td"):
            label = td.get("data-label")
            if label:
                by_label[label.lower()] = td
        if not by_label:
            continue

        appointment_raw = _clean_cell(by_label.get("appointment"))
        # The profile link can sit in either the Name or the DIN cell.
        link = None
        for candidate in (by_label.get("name"), by_label.get("din")):
            if candidate is None:
                continue
            link = candidate.find("a", href=True)
            if link is not None:
                break
        if link is None:
            for anchor in tr.find_all("a", href=True):
                if "/director/" in anchor["href"]:
                    link = anchor
                    break
        directors.append(
            {
                "din": _clean_cell(by_label.get("din")),
                "name": _clean_cell(by_label.get("name")),
                "designation": _clean_cell(by_label.get("designation")),
                "appointment_date": _parse_page_date(appointment_raw),
                "profile_url": _absolute_url(link["href"]) if link is not None else None,
            }
        )
    return directors


def _gst_record(rows: dict[str, Any]) -> dict[str, Any]:
    return {
        "gst_number": _row_text(rows, "GST Number"),
        "pan": _row_text(rows, "PAN"),
        "state": _row_text(rows, "State"),
        "nature": _row_text(rows, "Nature"),
        "registration_date": _parse_page_date(_row_text(rows, "Registration Date")),
    }


def parse_gst_list_page(html: str) -> list[dict[str, Any]]:
    """Parse every 'GST Number of <company> in <state>' block of the GST page.

    The GST page nests its blocks inside one another (unclosed wrappers in the
    site's HTML), so each heading is matched with the next table after it
    instead of walking .content-box containers.
    """
    soup = BeautifulSoup(html, "html.parser")
    records: list[dict[str, Any]] = []
    seen_tables: set[int] = set()
    for heading in soup.find_all(["h1", "h2", "h3"]):
        if not _norm(heading.get_text(" ", strip=True)).lower().startswith("gst number of"):
            continue
        table = heading.find_next("table")
        if table is None or id(table) in seen_tables:
            continue
        seen_tables.add(id(table))
        rows = _table_to_rows(table)
        if "gst number" not in rows:
            continue
        record = _gst_record(rows)
        if record not in records:
            records.append(record)
    return records


def find_gst_list_url(html: str) -> str | None:
    """Return the absolute URL behind the 'SEE OTHER GST NUMBERS' link."""
    soup = BeautifulSoup(html, "html.parser")
    for anchor in soup.find_all("a", href=True):
        if "SEE OTHER GST NUMBERS" in _norm(anchor.get_text(" ", strip=True)).upper():
            return _absolute_url(anchor["href"])
    return None


def parse_company_profile(html: str, gst_list_html: str | None = None) -> dict[str, Any]:
    """Build the full 26-field company record from the profile page HTML."""
    soup = BeautifulSoup(html, "html.parser")
    org, page_node = _extract_jsonld(soup)

    tables = [_table_to_rows(t) for t in soup.find_all("table")]
    info = next(
        (r for r in tables if ("cin" in r or "llpin" in r) and "company status" in r),
        None,
    )
    contact = next((r for r in tables if "email" in r and "address" in r), None)
    gst_table = next((r for r in tables if "gst number" in r and "state" in r), None)

    if info is None:
        raise ApiError(
            "Could not find the COMPANY / LLP INFORMATION table on the page; "
            "the site layout may have changed."
        )

    def info_text(label: str) -> str | None:
        return _row_text(info, label)

    def contact_text(label: str) -> str | None:
        return _row_text(contact, label) if contact else None

    description = _norm(org.get("description", "")) if org else ""
    page_text = _norm(soup.get_text(" ", strip=True))

    # --- company name ------------------------------------------------------
    company_name = _norm(org.get("name", "")) or None
    if not company_name:
        h1 = soup.find("h1")
        if h1 is not None:
            raw_h1 = _norm(h1.get_text(" ", strip=True))
            raw_h1 = re.split(r"\s+LAST UPDATED", raw_h1, maxsplit=1, flags=re.I)[0]
            company_name = raw_h1.split("/")[0].strip() or None

    # --- CIN / LLPIN -------------------------------------------------------
    cin = None
    llpin = None
    identifier = org.get("identifier") if org else None
    identifiers = identifier if isinstance(identifier, list) else [identifier]
    for entry in identifiers:
        if not isinstance(entry, dict):
            continue
        property_id = entry.get("propertyID")
        value = _norm(entry.get("value", "")) or None
        if property_id == "CIN" and not cin:
            cin = value
        elif property_id == "LLPIN" and not llpin:
            llpin = value
    cin = cin or info_text("CIN")
    llpin = llpin or info_text("LLPIN")
    is_llp = bool(llpin)

    # --- last updated (dateModified of the page, JSON-LD or header span) ----
    last_updated = None
    if page_node and page_node.get("dateModified"):
        last_updated = _parse_page_date(page_node.get("dateModified"))
    if not last_updated:
        match = re.search(r"LAST UPDATED\s*:\s*(\d{2})-(\d{2})-(\d{4})", html, re.IGNORECASE)
        if match:
            dd, mm, yyyy = match.groups()
            last_updated = f"{yyyy}-{mm}-{dd}"

    # --- financials filed date ---------------------------------------------
    financials_filed_date = None
    match = re.search(r"financials on (\d{4}-\d{2}-\d{2})", description)
    if match:
        financials_filed_date = match.group(1)
    if not financials_filed_date:
        match = re.search(
            r"last updated its financials on\s+"
            r"(\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+,\s*\d{4})",
            page_text,
            re.IGNORECASE,
        )
        if match:
            financials_filed_date = _parse_page_date(match.group(1))
    if not financials_filed_date:
        financials_filed_date = _parse_page_date(info_text("Date of Latest Balance Sheet"))

    # --- active charges (highlight card: label "Charges", value "0 active") -
    active_charges = None
    for card in soup.select(".hl-card"):
        label_el = card.select_one(".hl-label")
        if label_el is None:
            continue
        if _norm(label_el.get_text(" ", strip=True)).lower() == "charges":
            value_el = card.select_one(".hl-value")
            if value_el is not None:
                match = re.search(r"(\d+)", _norm(value_el.get_text(" ", strip=True)))
                if match:
                    active_charges = int(match.group(1))
            break

    # --- directors ---------------------------------------------------------
    directors = _parse_directors(soup.find(id="directors"))
    if directors:
        director_count = len(directors)
    else:
        match = re.search(r"has\s+(\d+)\s+director", description or page_text, re.IGNORECASE)
        director_count = int(match.group(1)) if match else 0

    # --- address / postal code / activity ----------------------------------
    address_obj = org.get("address") if isinstance(org.get("address"), dict) else {}
    registered_address = (
        contact_text("Address")
        or _norm(address_obj.get("streetAddress", ""))
        or None
    )
    if registered_address:
        # LLP pages append "Region : <district>" to the address cell.
        registered_address = re.split(
            r"\s*Region\s*:\s*", registered_address, maxsplit=1, flags=re.IGNORECASE
        )[0]
        registered_address = re.sub(r"\s*\.\s*$", "", registered_address).strip() or None
    postal_code = _norm(address_obj.get("postalCode", "")) or None
    if not postal_code and registered_address:
        match = re.search(r"\b(\d{6})\b", registered_address)
        if match:
            postal_code = match.group(1)

    business_activity = info_text("Activity") or _norm(org.get("naics", "")) or None

    # --- GST details -------------------------------------------------------
    gst_details: list[dict[str, Any]] = []
    if gst_list_html:
        gst_details = parse_gst_list_page(gst_list_html)
    if not gst_details and gst_table is not None:
        gst_details = [_gst_record(gst_table)]

    # --- registration number (LLP pages only state it in the description) --
    registration_number = info_text("Registration Number")
    if not registration_number and description:
        match = re.search(
            r"registration number is\s+([A-Z0-9][A-Z0-9/-]*)",
            description,
            re.IGNORECASE,
        )
        if match:
            registration_number = match.group(1)

    record = {
        "company_name": company_name,
        "cin": cin,
        "llpin": llpin,
        "last_updated": last_updated,
        "company_status": info_text("Company Status"),
        "company_age": info_text("Company Age"),
        "authorized_capital": _parse_rupees(info_text("Authorized Capital")),
        "paid_up_capital": _parse_rupees(info_text("Paid-up capital")),
        "financials_filed_date": financials_filed_date,
        "active_charges": active_charges,
        "company_type": info_text("Company Sub-Category") or ("LLP" if is_llp else None),
        "company_class": info_text("Class of company"),
        "company_category": info_text("Company Category"),
        "incorporation_date": (
            _parse_page_date(info_text("Date of Incorporation"))
            or _parse_page_date(org.get("foundingDate") if org else None)
        ),
        "roc": info_text("RoC"),
        "registration_number": registration_number,
        "director_count": director_count,
        "directors": directors,
        "business_activity": business_activity,
        "registered_office_address": registered_address,
        "postal_code": postal_code,
        "last_agm_date": _parse_page_date(info_text("Date of Last Annual General Meeting")),
        "last_balance_sheet_date": _parse_page_date(info_text("Date of Latest Balance Sheet")),
        "contact_number": contact_text("Contact Number"),
        "email": contact_text("Email"),
        "website": contact_text("Website"),
        "gst_details": gst_details,
    }
    # Keep the exact order requested; LLPs expose LLPIN in place of CIN.
    fields = LLP_PROFILE_FIELDS if is_llp else PROFILE_FIELDS
    return {field: record.get(field) for field in fields}


# ===========================================================================
# 6. OUTPUT (printing and saving)
# ===========================================================================
def _stringify(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


def print_table(records: list[dict[str, Any]], columns: list[str] | None = None,
                max_col_width: int = 70) -> None:
    if not records:
        print("(no records)")
        return
    columns = columns or list(records[0].keys())

    rows = [[_stringify(rec.get(col)) for col in columns] for rec in records]
    widths = []
    for idx, col in enumerate(columns):
        widest = max([len(col)] + [len(row[idx]) for row in rows])
        widths.append(min(widest, max_col_width))

    def cell(text: str, width: int) -> str:
        text = " ".join(text.split())
        if len(text) > width:
            text = text[: max(width - 1, 1)] + "..."
        return text.ljust(width)

    header = " | ".join(cell(col, widths[i]) for i, col in enumerate(columns))
    print(header)
    print("-+-".join("-" * w for w in widths))
    for row in rows:
        print(" | ".join(cell(row[i], widths[i]) for i in range(len(columns))))


def save_records(records: Any, path: str) -> None:
    """Save records to .json or .csv (anything else raises ValueError)."""
    lower = path.lower()
    if lower.endswith(".json"):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(records, fh, ensure_ascii=False, indent=2)
    elif lower.endswith(".csv"):
        if isinstance(records, dict):
            records = [records]
        if not isinstance(records, list) or not records:
            raise ValueError("CSV export needs a non-empty list of records.")
        keys: list[str] = []
        for rec in records:
            if isinstance(rec, dict):
                for key in rec:
                    if key not in keys:
                        keys.append(key)
        with open(path, "w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=keys)
            writer.writeheader()
            for rec in records:
                writer.writerow(
                    {
                        k: (json.dumps(rec.get(k), ensure_ascii=False)
                            if isinstance(rec.get(k), (dict, list)) else rec.get(k))
                        for k in keys
                    }
                )
    else:
        raise ValueError(
            f"Unsupported output extension for {path!r}; use .json or .csv."
        )


def emit(heading: str, records: Any, args: argparse.Namespace,
         columns: list[str] | None = None) -> None:
    """Print a result and optionally save it to the requested file."""
    print(f"\n== {heading} ==\n")
    if isinstance(records, list) and records and isinstance(records[0], dict):
        print_table(records, columns=columns)
        print(f"\n{len(records)} record(s)")
    else:
        print(json.dumps(records, ensure_ascii=False, indent=2))

    if getattr(args, "output", None):
        save_records(records, args.output)
        print(f"Saved to {args.output}")


# ===========================================================================
# 7. CLI COMMAND HANDLERS
# ===========================================================================
def cmd_profile(session: requests.Session, args: argparse.Namespace) -> None:
    profile = fetch_company_profile(
        session,
        args.company,
        timeout=args.timeout,
        include_gst_list=not args.no_gst_list,
    )
    print(f"\n== Company profile: {profile['company_name'] or args.company} ==\n")
    print(json.dumps(profile, ensure_ascii=False, indent=2))
    print(f"\n{len(profile)} fields")
    if args.output:
        save_records(profile, args.output)
        print(f"Saved to {args.output}")


def cmd_company(session: requests.Session, args: argparse.Namespace) -> None:
    payload = fetch_company_suggestions(session, args.term, timeout=args.timeout)
    records = parse_suggestions(payload)
    if not args.full:
        emit(f"Company / LLP suggestions for {args.term!r}", records, args)
        return

    # --full: load the complete 26-field profile for every match.
    profiles: list[dict[str, Any]] = []
    for item in records:
        if not item["path"] or item["label"].strip().lower() == "no result found":
            continue
        try:
            profiles.append(
                fetch_company_profile(
                    session,
                    item["path"],
                    timeout=args.timeout,
                    include_gst_list=not args.no_gst_list,
                )
            )
        except FalconEbizError as exc:
            print(
                f"Warning: could not load profile for {item['value'] or item['label']}: {exc}",
                file=sys.stderr,
            )

    print(f"\n== Company profiles for {args.term!r} ==\n")
    print(json.dumps(profiles, ensure_ascii=False, indent=2))
    print(f"\n{len(profiles)} profile(s)")
    if args.output:
        save_records(profiles, args.output)
        print(f"Saved to {args.output}")


def cmd_director(session: requests.Session, args: argparse.Namespace) -> None:
    payload = fetch_director_suggestions(session, args.term, timeout=args.timeout)
    records = parse_suggestions(payload)
    emit(f"Director suggestions for {args.term!r}", records, args)


def cmd_pincode(session: requests.Session, args: argparse.Namespace) -> None:
    payload = fetch_pincode_suggestions(session, args.term, timeout=args.timeout)
    records = parse_suggestions(payload)
    emit(f"Pincode suggestions for {args.term!r}", records, args)


def cmd_check_pincode(session: requests.Session, args: argparse.Namespace) -> None:
    exists = fetch_pincode_check(session, args.pincode, timeout=args.timeout)
    record = {
        "pincode": args.pincode.strip(),
        "has_directory_page": exists,
        "directory_url": (
            urljoin(BASE_URL + "/", f"company/{args.pincode.strip()}.html")
            if exists else None
        ),
    }
    emit(f"Pincode lookup {args.pincode.strip()!r}", [record], args)


def cmd_documents(session: requests.Session, args: argparse.Namespace) -> None:
    html = fetch_documents_html(session, args.com_id, timeout=args.timeout)
    records = parse_documents_html(html)
    emit(
        f"Document packages for company id {args.com_id}",
        records,
        args,
        columns=["title", "price", "tat", "reviews_count", "service_id"],
    )


def cmd_reviews(session: requests.Session, args: argparse.Namespace) -> None:
    html = fetch_reviews_html(session, args.sc_id, timeout=args.timeout)
    records = parse_reviews_html(html)
    emit(f"Service reviews for service id {args.sc_id}", records, args)


def _api_args(args: argparse.Namespace) -> tuple[str, str]:
    api_key = args.api_key or os.environ.get("FALCONEBIZ_API_KEY", "")
    domain = args.domain or os.environ.get("FALCONEBIZ_DOMAIN", "")
    if not domain and api_key:
        domain = "www.falconebiz.com"
    return api_key.strip(), domain.strip()


def _run_api(session: requests.Session, args: argparse.Namespace,
             endpoint_key: str, param_header: tuple[str, str],
             heading: str) -> None:
    api_key, domain = _api_args(args)
    payload = fetch_official_api(
        session, endpoint_key, param_header, api_key, domain, timeout=args.timeout
    )
    emit(heading, payload, args)


def cmd_company_details(session: requests.Session, args: argparse.Namespace) -> None:
    _run_api(session, args, "company_details", ("Company", args.cin.strip()),
             f"Official API company_details for {args.cin.strip()}")


def cmd_director_details(session: requests.Session, args: argparse.Namespace) -> None:
    _run_api(session, args, "director_details", ("Din", args.din.strip()),
             f"Official API director_details for {args.din.strip()}")


def cmd_api_search(session: requests.Session, args: argparse.Namespace) -> None:
    _run_api(session, args, "search_company", ("Company", args.query.strip()),
             f"Official API search_company for {args.query.strip()}")


def cmd_order_documents(session: requests.Session, args: argparse.Namespace) -> None:
    _run_api(session, args, "order_documents", ("Company", args.cin.strip()),
             f"Official API order_documents for {args.cin.strip()}")


def cmd_verify_gst(session: requests.Session, args: argparse.Namespace) -> None:
    _run_api(session, args, "verify_gst", ("Gstin", args.gstin.strip()),
             f"Official API verify_gst for {args.gstin.strip()}")


def cmd_pan_to_gst(session: requests.Session, args: argparse.Namespace) -> None:
    _run_api(session, args, "get_gstin", ("Name", args.name.strip()),
             f"Official API get_gstin for {args.name.strip()}")


# ===========================================================================
# 8. ARGUMENT PARSER / MAIN
# ===========================================================================
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Query the data endpoints behind https://www.falconebiz.com/",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python falconebiz_client.py profile U85110KA1998PTC023569\n"
            "  python falconebiz_client.py profile U85110KA1998PTC023569 -o profile.json\n"
            "  python falconebiz_client.py company \"infosys\"\n"
            "  python falconebiz_client.py director \"rajesh kumar\"\n"
            "  python falconebiz_client.py pincode 5600\n"
            "  python falconebiz_client.py check-pincode 560001\n"
            "  python falconebiz_client.py documents 933501\n"
            "  python falconebiz_client.py reviews 75\n"
        ),
    )
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"per-request timeout in seconds (default {DEFAULT_TIMEOUT})")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_output(p: argparse.ArgumentParser) -> None:
        p.add_argument("-o", "--output", metavar="FILE",
                       help="save results to a .json or .csv file")

    def add_api(p: argparse.ArgumentParser) -> None:
        add_output(p)
        p.add_argument("--api-key", help="official API key (or FALCONEBIZ_API_KEY env var)")
        p.add_argument("--domain", help="registered domain (or FALCONEBIZ_DOMAIN env var)")

    p = sub.add_parser("profile", help="full company profile (all details from the company page)")
    p.add_argument("company", help="CIN, company name, 'company/<SLUG>-<CIN>' path, or full profile URL")
    add_output(p)
    p.add_argument("--no-gst-list", action="store_true",
                   help="skip the 'SEE OTHER GST NUMBERS' page (use only the GST table on the profile)")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("company", help="company/LLP autocomplete suggestions")
    p.add_argument("term")
    add_output(p)
    p.add_argument("--full", "--details", action="store_true", dest="full",
                   help="fetch the full 26-field profile for every matching company")
    p.add_argument("--no-gst-list", action="store_true",
                   help="with --full: skip the 'SEE OTHER GST NUMBERS' page")
    p.set_defaults(func=cmd_company)

    p = sub.add_parser("director", help="director autocomplete suggestions")
    p.add_argument("term")
    add_output(p)
    p.set_defaults(func=cmd_director)

    p = sub.add_parser("pincode", help="pincode autocomplete suggestions")
    p.add_argument("term")
    add_output(p)
    p.set_defaults(func=cmd_pincode)

    p = sub.add_parser("check-pincode", help="check whether a 6-digit pincode has a directory page")
    p.add_argument("pincode")
    add_output(p)
    p.set_defaults(func=cmd_check_pincode)

    p = sub.add_parser("documents", help="list document packages for a company id")
    p.add_argument("com_id", type=int)
    add_output(p)
    p.set_defaults(func=cmd_documents)

    p = sub.add_parser("reviews", help="list service reviews for a service id")
    p.add_argument("sc_id", type=int)
    add_output(p)
    p.set_defaults(func=cmd_reviews)

    p = sub.add_parser("company-details", help="official API: company master data")
    p.add_argument("cin")
    add_api(p)
    p.set_defaults(func=cmd_company_details)

    p = sub.add_parser("director-details", help="official API: director master data")
    p.add_argument("din")
    add_api(p)
    p.set_defaults(func=cmd_director_details)

    p = sub.add_parser("api-search", help="official API: company search")
    p.add_argument("query")
    add_api(p)
    p.set_defaults(func=cmd_api_search)

    p = sub.add_parser("order-documents", help="official API: order company documents")
    p.add_argument("cin")
    add_api(p)
    p.set_defaults(func=cmd_order_documents)

    p = sub.add_parser("verify-gst", help="official API: GSTIN verification")
    p.add_argument("gstin")
    add_api(p)
    p.set_defaults(func=cmd_verify_gst)

    p = sub.add_parser("pan-to-gst", help="official API: PAN / legal name to GSTIN")
    p.add_argument("name")
    add_api(p)
    p.set_defaults(func=cmd_pan_to_gst)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    session = build_session()
    try:
        args.func(session, args)
    except FalconEbizError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except requests.RequestException as exc:  # last-resort network failure
        print(f"Network error: {exc}", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:  # bad output path, etc.
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        session.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
