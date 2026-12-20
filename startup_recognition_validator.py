#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Startup India - Verify / Download DPIIT Certificate (direct API client)
========================================================================

Mirrors the public page:
    https://www.startupindia.gov.in/content/sih/en/startupgov/validate-startup-recognition.html

The page's "Select Certificate Type" dropdown offers exactly TWO certificate types:

  +--------------------------------------+---------------+-------------------+---------------------+
  | Page label                           | Code          | API value         | Number format       |
  +--------------------------------------+---------------+-------------------+---------------------+
  | Certificate of Recognition           | COR           | RECOGNITION       | DIPP260             |
  | 80 IAC Eligibility                   | COE           | EIGHTY_IAC        | DIPP260/IMB         |
  +--------------------------------------+---------------+-------------------+---------------------+

  (The page also carries an older radio set that calls the second option
   "Certificate of Eligibility".)

  * For 80 IAC Eligibility the page automatically appends "/IMB" to the
    certificate number if it is missing; this program does the same.
  * What the page does on Submit (found in its inline JavaScript and verified in
    a browser network capture):

        POST https://api.startupindia.gov.in/sih/api/noauth/dpiit/services/validate/certificate
        Content-Type: application/json
        {"certificateType": "RECOGNITION" | "EIGHTY_IAC",
         "dippNumber": "<certificate number>",
         "entityName": "<registered entity name>"}

  * Response: {"status": true|false, "message": "...", "data": "/s3/download/document/...",
               "rpCount": 0}
      - Certificate of Recognition: a match returns "data" = path to the PDF. The page
        builds the link as https://recognition-be.startupindia.gov.in + data.
      - 80 IAC Eligibility: a match can come back as status=true WITHOUT "data"; the
        page then shows "Oops, No certificate is available". If a "data" path is ever
        returned, this program links/downloads it just like for the other type.
  * No login, cookies or auth token are needed.

Third-party libraries
---------------------
  requests        (required)  HTTP calls to the Startup India API
  beautifulsoup4  (optional)  only for --verify-page, which reloads the live page and
                              confirms the endpoint + the two dropdown options

Install
-------
  python -m pip install requests beautifulsoup4

Run examples
------------
  # Certificate of Recognition (COR) - by certificate number or by entity name
  python startup_recognition_validator.py --type recognition --certificate-number DIPP58302
  python startup_recognition_validator.py --type recognition --entity-name "Ola Electric Mobility Private Limited"

  # 80 IAC Eligibility (COE) - "/IMB" is added automatically if you leave it out
  python startup_recognition_validator.py --type eighty-iac --certificate-number DIPP58302/IMB
  python startup_recognition_validator.py --type eighty-iac --entity-name "Kiranakart Technologies Private Limited"

  # Download the PDF (when the API returns a document link) / JSON output
  python startup_recognition_validator.py --type recognition --certificate-number DIPP58302 --download certificates
  python startup_recognition_validator.py --type recognition --certificate-number DIPP58302 --json

Exit codes
----------
  0  the API answered with a well-formed result (record found or not found)
  1  network failure, non-200 status, or unexpected response / download failure
  2  bad command-line input
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlsplit

import requests


# =============================================================================
# 1. Configuration: base URLs, endpoints, and the two certificate types
# =============================================================================

SITE_BASE_URL = "https://www.startupindia.gov.in"
PAGE_URL = f"{SITE_BASE_URL}/content/sih/en/startupgov/validate-startup-recognition.html"

# API host + context prefix (SIH.getEndPoint() in the page source)
API_BASE_URL = "https://api.startupindia.gov.in"
API_CONTEXT = "/sih"

# Advertised by the page's Submit buttons:
#   <input class="... validateRecognitionCertificate ..."
#          data-form-action="/api/noauth/dpiit/services/validate/certificate">
VALIDATE_ENDPOINT_PATH = "/api/noauth/dpiit/services/validate/certificate"
VALIDATE_URL = f"{API_BASE_URL}{API_CONTEXT}{VALIDATE_ENDPOINT_PATH}"

# Host that serves the certificate PDF ("data" field of the API response is appended to it)
CERTIFICATE_BASE_URL = "https://recognition-be.startupindia.gov.in"

# The page's <select id="certificate"> options:
#   <option value="RECOGNITION">Certificate of Recognition</option>
#   <option value="EIGHTY_IAC">80 IAC Eligibility</option>
CERTIFICATE_TYPES: dict[str, dict[str, str]] = {
    "recognition": {
        "api_value": "RECOGNITION",
        "page_label": "Certificate of Recognition",
        "code": "COR",
        "number_example": "DIPP260",
        "number_pattern": r"DIPP\d+",
        "number_suffix": "",  # no automatic suffix for COR
    },
    "eighty-iac": {
        "api_value": "EIGHTY_IAC",
        "page_label": "80 IAC Eligibility",
        "code": "COE",
        "number_example": "DIPP260/IMB",
        "number_pattern": r"DIPP\d+/IMB",
        "number_suffix": "/IMB",  # page JS appends this on blur if missing
    },
}
DEFAULT_CERT_TYPE = "recognition"


def _alias_key(value: str) -> str:
    """Normalise '80 IAC Eligibility', 'EIGHTY_IAC', 'eighty-iac', ... to one key."""
    return re.sub(r"[^a-z0-9]+", "", value.lower())


# Accepted --type spellings: internal keys, API values, page codes, page labels
CERT_TYPE_ALIASES: dict[str, str] = {}
for _type_key, _spec in CERTIFICATE_TYPES.items():
    _names = [_type_key, _spec["api_value"], _spec["code"], _spec["page_label"]]
    if _type_key == "eighty-iac":
        _names += [
            "80 IAC",
            "80-IAC",
            "80IAC Eligibility",
            "eighty iac eligibility",
            "Certificate of Eligibility",  # older radio label on the page
        ]
    else:
        _names += ["recognition certificate", "COR certificate"]
    for _name in _names:
        CERT_TYPE_ALIASES[_alias_key(_name)] = _type_key

DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 2
RETRY_BACKOFF_SECONDS = 1.5
RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
MAX_CERTIFICATE_BYTES = 50 * 1024 * 1024  # 50 MB safety cap
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)


class ApiError(Exception):
    """Raised when an API call fails or returns something we did not expect."""


# =============================================================================
# 2. Request preparation
# =============================================================================

def parse_cert_type(value: str) -> str:
    """Convert a CLI value ('recognition', 'COR', '80 IAC Eligibility', ...) to a type key."""
    key = CERT_TYPE_ALIASES.get(_alias_key(value))
    if key is None:
        choices = "; ".join(
            f"{k} = {spec['page_label']} ({spec['code']})"
            for k, spec in CERTIFICATE_TYPES.items()
        )
        raise argparse.ArgumentTypeError(
            f"invalid certificate type {value!r}. Choose one of: {choices}"
        )
    return key


def create_session() -> requests.Session:
    """Build a requests session with the headers the page's browser request carries."""
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": USER_AGENT,
            "Accept": "*/*",
            "Origin": SITE_BASE_URL,
            "Referer": f"{SITE_BASE_URL}/",
        }
    )
    return session


def normalize_certificate_number(cert_type_key: str, certificate_number: Optional[str]) -> str:
    """Trim the number; for 80 IAC Eligibility mirror the page's automatic '/IMB' suffix."""
    spec = CERTIFICATE_TYPES[cert_type_key]
    number = (certificate_number or "").strip()
    suffix = spec["number_suffix"]
    if suffix and number:
        if not number.lower().endswith(suffix.lower()):
            number += suffix
        elif not number.endswith(suffix):
            # Normalise a lower-case suffix (e.g. "/imb") to the API's "/IMB".
            number = number[: -len(suffix)] + suffix
    return number


def build_payload(
    cert_type_key: str,
    certificate_number: Optional[str],
    entity_name: Optional[str],
) -> dict[str, str]:
    """Build the JSON body sent by the page's applyNow() function."""
    if cert_type_key not in CERTIFICATE_TYPES:
        raise ValueError(f"Unsupported certificate type: {cert_type_key!r}")

    spec = CERTIFICATE_TYPES[cert_type_key]
    # The page trims both fields before sending; the API itself does not trim.
    payload = {
        "certificateType": spec["api_value"],
        "dippNumber": normalize_certificate_number(cert_type_key, certificate_number),
        "entityName": (entity_name or "").strip(),
    }
    if not payload["dippNumber"] and not payload["entityName"]:
        raise ValueError("At least one of certificate number or entity name is required.")
    return payload


def number_format_warning(cert_type_key: str, certificate_number: str) -> Optional[str]:
    """Advisory if a supplied number doesn't look like the format the page describes."""
    spec = CERTIFICATE_TYPES[cert_type_key]
    if not certificate_number or re.fullmatch(spec["number_pattern"], certificate_number):
        return None
    return (
        f"{spec['page_label']} ({spec['code']}) certificate numbers look like "
        f"{spec['number_example']}; got {certificate_number!r}. Asking the API anyway."
    )


# =============================================================================
# 3. Fetching data
# =============================================================================

def _http_error_summary(response: requests.Response) -> str:
    """Short, single-line description of an HTTP error response."""
    body = re.sub(r"\s+", " ", response.text or "").strip()[:250]
    summary = f"HTTP {response.status_code} {response.reason or ''}".strip()
    return f"{summary} - {body}" if body else summary


def post_validation_request(
    session: requests.Session,
    payload: dict[str, str],
    url: str = VALIDATE_URL,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
) -> requests.Response:
    """POST the payload as JSON and return the 200 response, retrying transient failures."""
    attempts = max(0, int(retries)) + 1
    last_error = "unknown error"

    for attempt in range(attempts):
        try:
            response = session.post(
                url,
                data=json.dumps(payload),
                headers={"Content-Type": "application/json", "Accept": "*/*"},
                timeout=timeout,
            )
        except requests.Timeout:
            last_error = f"request timed out after {timeout:g}s"
        except requests.ConnectionError as exc:
            last_error = f"connection error ({exc.__class__.__name__}: {exc})"
        except requests.RequestException as exc:
            raise ApiError(f"Request to {url} failed: {exc}") from exc
        else:
            if response.status_code == 200:
                return response
            if response.status_code in RETRYABLE_STATUS_CODES and attempt < attempts - 1:
                last_error = _http_error_summary(response)
            else:
                raise ApiError(
                    f"Validation API returned {_http_error_summary(response)} (URL: {url})"
                )

        if attempt < attempts - 1:
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))

    raise ApiError(f"Validation API request failed after {attempts} attempt(s): {last_error}")


def inspect_validation_page(
    session: requests.Session,
    page_url: str = PAGE_URL,
    timeout: float = DEFAULT_TIMEOUT,
) -> dict[str, Any]:
    """Reload the live page; return the endpoint the Submit button advertises and the
    certificate-type options offered by its <select id="certificate"> dropdown."""
    try:
        from bs4 import BeautifulSoup
    except ImportError as exc:  # optional dependency
        raise ApiError(
            "--verify-page needs beautifulsoup4. Install it with: "
            "python -m pip install beautifulsoup4"
        ) from exc

    try:
        response = session.get(
            page_url,
            headers={"Accept": "text/html,application/xhtml+xml"},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise ApiError(f"Could not load {page_url}: {exc}") from exc

    if response.status_code != 200:
        raise ApiError(f"Could not load {page_url}: {_http_error_summary(response)}")

    soup = BeautifulSoup(response.text, "html.parser")

    button = soup.select_one("input.validateRecognitionCertificate[data-form-action]")
    if button is None or not str(button.get("data-form-action") or "").strip():
        raise ApiError(
            f"The page at {page_url} no longer contains the expected validation button "
            "(input.validateRecognitionCertificate[data-form-action])."
        )

    relative = str(button["data-form-action"]).strip()
    if not relative.startswith("/"):
        relative = "/" + relative
    endpoint = f"{API_BASE_URL}{API_CONTEXT}{relative}"

    options: dict[str, str] = {}
    select = soup.select_one("select#certificate")
    if select is not None:
        for option in select.select("option"):
            value = str(option.get("value") or "").strip()
            label = re.sub(r"\s+", " ", option.get_text(" ", strip=True))
            if value:
                options[value] = label

    return {"endpoint": endpoint, "certificate_types": options}


# =============================================================================
# 4. Parsing responses
# =============================================================================

def build_certificate_url(certificate_path: str) -> str:
    """Resolve the API's relative 'data' path against the certificate host."""
    if not certificate_path.startswith("/") or certificate_path.startswith("//"):
        raise ApiError(
            f"Unexpected certificate path in API response: {certificate_path!r}"
        )
    parts = urlsplit(certificate_path)
    if parts.scheme or parts.netloc:
        raise ApiError(
            f"Unexpected certificate path in API response: {certificate_path!r}"
        )
    return f"{CERTIFICATE_BASE_URL}{certificate_path}"


def parse_validation_response(
    response: requests.Response,
    payload: dict[str, str],
    cert_type_key: str,
) -> dict[str, Any]:
    """Validate and normalise the JSON returned by the validation endpoint."""
    spec = CERTIFICATE_TYPES[cert_type_key]

    content_type = response.headers.get("Content-Type", "")
    snippet = re.sub(r"\s+", " ", response.text or "").strip()[:200]

    if "json" not in content_type.lower():
        raise ApiError(
            "Unexpected response from validation API: expected JSON but got "
            f"Content-Type {content_type!r}. Body: {snippet!r}"
        )

    try:
        raw = response.json()
    except ValueError as exc:
        raise ApiError(f"Validation API returned invalid JSON: {snippet!r}") from exc

    if not isinstance(raw, dict):
        raise ApiError(
            "Unexpected JSON from validation API: expected an object, got "
            f"{type(raw).__name__}: {str(raw)[:200]!r}"
        )

    if not isinstance(raw.get("status"), bool):
        raise ApiError(
            "Unexpected JSON from validation API: missing boolean 'status' field: "
            f"{str(raw)[:200]!r}"
        )

    found = raw["status"]
    message = raw.get("message") if isinstance(raw.get("message"), str) else ""
    raw_data = raw.get("data")
    certificate_path = raw_data.strip() if isinstance(raw_data, str) else ""
    certificate_url = (
        build_certificate_url(certificate_path) if (found and certificate_path) else ""
    )

    return {
        "certificate_type_key": cert_type_key,
        "certificate_type": spec["api_value"],
        "certificate_type_code": spec["code"],
        "certificate_type_label": spec["page_label"],
        "query": {
            "certificate_number": payload["dippNumber"],
            "entity_name": payload["entityName"],
        },
        "found": found,
        "message": message,
        "certificate_available": bool(certificate_url),
        "certificate_url": certificate_url or None,
        "rp_count": raw.get("rpCount"),
        "api_response": raw,
    }


# =============================================================================
# 5. Downloading and saving the result
# =============================================================================

def _safe_pdf_filename(certificate_path: str) -> str:
    """Derive a safe local filename from the certificate URL path."""
    name = unquote(urlsplit(certificate_path).path.rstrip("/").rsplit("/", 1)[-1])
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    if not name:
        name = "certificate.pdf"
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name[:180]


def download_certificate(
    session: requests.Session,
    certificate_url: str,
    destination_dir: str | Path,
    timeout: float = DEFAULT_TIMEOUT,
    retries: int = DEFAULT_RETRIES,
) -> tuple[Path, int]:
    """Download the certificate PDF into destination_dir; return (path, byte_count)."""
    destination_dir = Path(destination_dir)
    target = destination_dir / _safe_pdf_filename(certificate_url)

    attempts = max(0, int(retries)) + 1
    last_error = "unknown error"
    content: Optional[bytes] = None

    for attempt in range(attempts):
        try:
            with session.get(
                certificate_url,
                headers={"Accept": "application/pdf,*/*;q=0.8"},
                timeout=timeout,
                stream=True,
            ) as response:
                if response.status_code == 200:
                    content_type = (
                        (response.headers.get("Content-Type") or "").split(";")[0].strip().lower()
                    )
                    if content_type not in (
                        "application/pdf",
                        "application/octet-stream",
                        "binary/octet-stream",
                    ):
                        raise ApiError(
                            "Certificate download returned unexpected Content-Type "
                            f"{content_type!r} (URL: {certificate_url})"
                        )
                    chunks: list[bytes] = []
                    total = 0
                    for chunk in response.iter_content(chunk_size=64 * 1024):
                        if not chunk:
                            continue
                        total += len(chunk)
                        if total > MAX_CERTIFICATE_BYTES:
                            raise ApiError(
                                "Certificate file exceeds the "
                                f"{MAX_CERTIFICATE_BYTES // (1024 * 1024)} MB safety limit."
                            )
                        chunks.append(chunk)
                    content = b"".join(chunks)
                    break
                if response.status_code in RETRYABLE_STATUS_CODES and attempt < attempts - 1:
                    last_error = f"HTTP {response.status_code}"
                else:
                    raise ApiError(
                        f"Certificate download failed with HTTP {response.status_code} "
                        f"(URL: {certificate_url})"
                    )
        except requests.Timeout:
            last_error = f"download timed out after {timeout:g}s"
        except requests.ConnectionError as exc:
            last_error = f"connection error ({exc.__class__.__name__}: {exc})"
        except requests.RequestException as exc:
            raise ApiError(f"Certificate download failed: {exc}") from exc

        if attempt < attempts - 1:
            time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))

    if content is None:
        raise ApiError(f"Certificate download failed after {attempts} attempt(s): {last_error}")

    if not content.startswith(b"%PDF"):
        raise ApiError("Downloaded file is not a PDF (missing %PDF header).")

    try:
        destination_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
    except OSError as exc:
        raise ApiError(f"Could not save certificate to {target}: {exc}") from exc
    return target, len(content)


def save_json_result(result: dict[str, Any], output_path: str | Path) -> Path:
    """Write the normalised result as pretty-printed JSON."""
    path = Path(output_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        raise ApiError(f"Could not write JSON result to {path}: {exc}") from exc
    return path


def format_result(result: dict[str, Any]) -> str:
    """Human-readable summary of a parsed result."""
    query_parts = []
    if result["query"]["certificate_number"]:
        query_parts.append(f"certificate number {result['query']['certificate_number']!r}")
    if result["query"]["entity_name"]:
        query_parts.append(f"entity name {result['query']['entity_name']!r}")

    if result["certificate_available"]:
        certificate_line = "available"
    elif result["found"]:
        certificate_line = (
            'not available (API returned no document link; the page would show '
            '"Oops, No certificate is available")'
        )
    else:
        certificate_line = "not available"

    lines = [
        "Startup India - DPIIT certificate validation",
        f"  Certificate type : {result['certificate_type_label']} "
        f"({result['certificate_type_code']} / {result['certificate_type']})",
        f"  Query            : {', '.join(query_parts) or '(empty)'}",
        f"  Record found     : {'YES' if result['found'] else 'NO'}",
        f"  API message      : {result['message'] or '(none)'}",
        f"  Certificate      : {certificate_line}",
    ]
    if result["certificate_available"]:
        lines.append(f"  Certificate URL  : {result['certificate_url']}")

    downloaded = result.get("downloaded_file")
    if downloaded:
        lines.append(
            f"  Downloaded to    : {downloaded['path']} ({downloaded['bytes']:,} bytes)"
        )
    return "\n".join(lines)


# =============================================================================
# 6. Command-line entry point
# =============================================================================

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="startup_recognition_validator.py",
        description=(
            "Validate a DPIIT certificate on Startup India by calling the API used by "
            "the 'Recognition and Tax Exemption Certificate' page. Supports the page's "
            "two certificate types: Certificate of Recognition (COR) and "
            "80 IAC Eligibility (COE)."
        ),
        epilog=(
            "certificate types (the page's dropdown options):\n"
            "  recognition   Certificate of Recognition  (COR), number format DIPP260\n"
            "  eighty-iac    80 IAC Eligibility          (COE), number format DIPP260/IMB\n"
            "  Aliases are accepted too, e.g. COR, COE, '80 IAC Eligibility',\n"
            "  'Certificate of Recognition', 'Certificate of Eligibility'.\n"
            "\n"
            "notes:\n"
            "  * Provide --certificate-number, --entity-name, or both. If a certificate\n"
            "    number is supplied it takes precedence in the API; when it does not match,\n"
            "    the API answers 'No record found.' even if the entity name would match.\n"
            "  * Entity names are matched case-insensitively but exactly (no partial match).\n"
            "  * For 80 IAC Eligibility the page appends '/IMB' to the certificate number\n"
            "    if missing; this program does the same. A match for this type can come back\n"
            '    without a certificate link (page: "Oops, No certificate is available").\n'
            "\n"
            "examples:\n"
            "  python startup_recognition_validator.py --type recognition --certificate-number DIPP58302\n"
            "  python startup_recognition_validator.py --type recognition --entity-name \"Ola Electric Mobility Private Limited\"\n"
            "  python startup_recognition_validator.py --type eighty-iac --certificate-number DIPP58302/IMB\n"
            "  python startup_recognition_validator.py --type eighty-iac --entity-name \"Kiranakart Technologies Private Limited\"\n"
            "  python startup_recognition_validator.py --type recognition --certificate-number DIPP58302 --download certificates\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-t",
        "--type",
        "--certificate-type",
        dest="type",
        metavar="TYPE",
        default=DEFAULT_CERT_TYPE,
        type=parse_cert_type,
        help="Certificate type from the page: 'recognition' = Certificate of Recognition "
        "(COR), or 'eighty-iac' = 80 IAC Eligibility (COE). Aliases such as COR, COE, "
        "'80 IAC Eligibility' or 'Certificate of Recognition' are accepted. "
        "Default: recognition.",
    )
    parser.add_argument(
        "-n",
        "--certificate-number",
        metavar="NUMBER",
        help="Certificate number: 'DIPP260'-style for COR, 'DIPP260/IMB'-style for COE.",
    )
    parser.add_argument(
        "-e",
        "--entity-name",
        metavar="NAME",
        help='Registered entity name, e.g. "Ola Electric Mobility Private Limited".',
    )
    parser.add_argument(
        "-d",
        "--download",
        metavar="DIR",
        nargs="?",
        const=".",
        default=None,
        help="Download the certificate PDF into DIR (default: current directory) when the "
        "API returns a document link.",
    )
    parser.add_argument(
        "-j",
        "--json",
        action="store_true",
        help="Print the parsed result as JSON instead of a summary.",
    )
    parser.add_argument(
        "-o",
        "--output",
        metavar="FILE",
        help="Also write the parsed JSON result to FILE.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        metavar="SECONDS",
        help="Per-request timeout in seconds (default: %(default)s).",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        metavar="N",
        help="Retries for timeouts, connection errors and transient HTTP errors "
        "(default: %(default)s).",
    )
    parser.add_argument(
        "--verify-page",
        action="store_true",
        help="First reload the live page and confirm it still advertises the same "
        "endpoint and the same two certificate-type options (needs beautifulsoup4).",
    )
    return parser


def run(args: argparse.Namespace) -> int:
    """Execute one validation request and print/save the result."""
    try:
        payload = build_payload(args.type, args.certificate_number, args.entity_name)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    hint = number_format_warning(args.type, payload["dippNumber"])
    if hint:
        print(f"WARNING: {hint}", file=sys.stderr)

    session = create_session()
    endpoint = VALIDATE_URL

    if args.verify_page:
        try:
            page_info = inspect_validation_page(
                session, page_url=PAGE_URL, timeout=args.timeout
            )
        except ApiError as exc:
            print(f"WARNING: could not verify endpoint from the live page: {exc}", file=sys.stderr)
        else:
            discovered = page_info["endpoint"]
            if discovered == VALIDATE_URL:
                print(
                    f"Page check: OK - the live page still advertises {VALIDATE_URL}",
                    file=sys.stderr,
                )
            else:
                print(
                    f"WARNING: the live page now advertises {discovered} instead of "
                    f"{VALIDATE_URL}; using the page's value for this run.",
                    file=sys.stderr,
                )
                endpoint = discovered

            live_types = page_info.get("certificate_types") or {}
            if live_types:
                described = ", ".join(f"{v} = {lbl!r}" for v, lbl in live_types.items())
                print(
                    f"Page check: certificate-type options on the page: {described}",
                    file=sys.stderr,
                )
                expected = {
                    spec["api_value"]: spec["page_label"]
                    for spec in CERTIFICATE_TYPES.values()
                }
                for value, label in live_types.items():
                    if value not in expected:
                        print(
                            f"WARNING: the page offers an additional certificate type "
                            f"{value!r} ({label!r}).",
                            file=sys.stderr,
                        )
                    elif expected[value].lower() != label.lower():
                        print(
                            f"WARNING: page label for {value} is {label!r}; "
                            f"the program calls it {expected[value]!r}.",
                            file=sys.stderr,
                        )
                for value in expected:
                    if value not in live_types:
                        print(
                            f"WARNING: certificate type {value!r} is no longer listed on the page.",
                            file=sys.stderr,
                        )

    try:
        response = post_validation_request(
            session,
            payload,
            url=endpoint,
            timeout=args.timeout,
            retries=args.retries,
        )
        result = parse_validation_response(response, payload, args.type)

        if args.download is not None:
            if result["certificate_available"]:
                path, size = download_certificate(
                    session,
                    result["certificate_url"],
                    args.download,
                    timeout=args.timeout,
                    retries=args.retries,
                )
                result["downloaded_file"] = {"path": str(path), "bytes": size}
            else:
                print(
                    "Download skipped: the API returned no certificate document for this record.",
                    file=sys.stderr,
                )

        if args.output:
            saved_json = save_json_result(result, args.output)
            print(f"Result written to {saved_json}", file=sys.stderr)
    except ApiError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(format_result(result))
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.timeout <= 0:
        parser.error("--timeout must be greater than 0")
    if args.retries < 0:
        parser.error("--retries must be 0 or more")
    if not (args.certificate_number or "").strip() and not (args.entity_name or "").strip():
        parser.error("provide --certificate-number and/or --entity-name")

    return run(args)


if __name__ == "__main__":
    sys.exit(main())
