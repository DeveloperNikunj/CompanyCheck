"""JSON API views. No ORM, no database, no templates."""

from __future__ import annotations

import json
import logging
import mimetypes

from django.http import FileResponse, HttpResponse, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie

from . import services
from .security import (
    clean_cert_type,
    clean_certificate_number,
    clean_din,
    clean_text,
    parse_bool,
)

logger = logging.getLogger(__name__)

DIST_DIR = services.WORKSPACE_ROOT / "frontend" / "dist"
_SERVE_EXTENSIONS = {
    ".js", ".css", ".html", ".svg", ".png", ".jpg", ".jpeg", ".gif",
    ".ico", ".webp", ".woff", ".woff2", ".map", ".json", ".txt",
}


def _json(data, status: int = 200) -> JsonResponse:
    return JsonResponse(data, safe=False, status=status, json_dumps_params={"ensure_ascii": False})


def _error(message: str, status: int = 400) -> JsonResponse:
    return _json({"error": message}, status)


def _method(request, allowed: str):
    if request.method != allowed:
        response = _error(f"Method {request.method} is not allowed.", 405)
        response["Allow"] = allowed
        return response
    return None


def _body(request) -> dict:
    """Parse a small JSON object body, or raise ValueError."""
    if not request.body:
        return {}
    try:
        value = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ValueError("Request body must be valid JSON.") from exc
    if not isinstance(value, dict):
        raise ValueError("Request body must be a JSON object.")
    return value


def _flag(request, name: str = "live") -> bool:
    return parse_bool(request.GET.get(name), default=True)


# ---------------------------------------------------------------------------
# Health / CSRF / dataset
# ---------------------------------------------------------------------------
def health(request):
    wrong = _method(request, "GET")
    return wrong or _json(services.health_info())


@ensure_csrf_cookie
def get_csrf(request):
    wrong = _method(request, "GET")
    return wrong or _json({"csrf": "ok"})


def companies(request):
    wrong = _method(request, "GET")
    return wrong or _json(services.list_companies())


# ---------------------------------------------------------------------------
# Company
# ---------------------------------------------------------------------------
def company_suggest(request):
    wrong = _method(request, "GET")
    if wrong:
        return wrong
    try:
        query = clean_text(request.GET.get("q"), min_len=2, max_len=100)
    except ValueError as exc:
        return _error(str(exc))
    return _json(services.suggest_companies(query, live=_flag(request)))


def company(request):
    wrong = _method(request, "GET")
    if wrong:
        return wrong
    try:
        query = clean_text(request.GET.get("q"), min_len=2, max_len=100)
    except ValueError as exc:
        return _error(str(exc))
    try:
        return _json(services.get_company(query, live=_flag(request)))
    except Exception:
        logger.exception("Unexpected error in company lookup")
        return _error("The lookup could not be completed.", 500)


def company_verify(request):
    wrong = _method(request, "POST")
    if wrong:
        return wrong
    try:
        data = _body(request)
        name = clean_text(data.get("company_name"), min_len=2, max_len=150)
    except ValueError as exc:
        return _error(str(exc))
    try:
        return _json(services.verify_company_openrouter(name))
    except Exception:
        logger.exception("Unexpected error in OpenRouter verification")
        return _error("Verification could not be completed.", 500)


def company_certificates(request):
    wrong = _method(request, "POST")
    if wrong:
        return wrong
    try:
        data = _body(request)
        name = clean_text(data.get("company_name"), min_len=2, max_len=150)
    except ValueError as exc:
        return _error(str(exc))
    try:
        return _json(services.check_company_certificates(name))
    except Exception:
        logger.exception("Unexpected error checking company certificates")
        return _error("Certificate checks could not be completed.", 500)


# ---------------------------------------------------------------------------
# Director / owner
# ---------------------------------------------------------------------------
def director_suggest(request):
    wrong = _method(request, "GET")
    if wrong:
        return wrong
    try:
        query = clean_text(request.GET.get("q"), min_len=2, max_len=100)
    except ValueError as exc:
        return _error(str(exc))
    return _json(services.suggest_directors(query, live=_flag(request)))


def director_companies(request):
    wrong = _method(request, "GET")
    if wrong:
        return wrong
    try:
        name = request.GET.get("name")
        name = clean_text(name, min_len=2, max_len=100) if name not in (None, "") else None
        din_raw = request.GET.get("din")
        din = clean_din(din_raw) if din_raw not in (None, "") else None
        if not name and not din:
            return _error("Provide a director name or a DIN.")
    except ValueError as exc:
        return _error(str(exc))
    try:
        return _json(services.get_director_companies(name=name, din=din, live=_flag(request)))
    except Exception:
        logger.exception("Unexpected error in director lookup")
        return _error("The director lookup could not be completed.", 500)


# ---------------------------------------------------------------------------
# Startup India
# ---------------------------------------------------------------------------
def startup_validate(request):
    wrong = _method(request, "POST")
    if wrong:
        return wrong
    try:
        data = _body(request)
        name_value = data.get("entity_name") or ""
        name = clean_text(name_value, min_len=2, max_len=150) if name_value else ""
        number = clean_certificate_number(data.get("certificate_number") or "")
        cert_type = clean_cert_type(data.get("certificate_type") or "recognition")
        if not number and not name:
            return _error("Provide an entity name or a certificate number.")
    except ValueError as exc:
        return _error(str(exc))
    try:
        return _json(services.validate_startup(name, number, cert_type))
    except Exception:
        logger.exception("Unexpected error in startup validation")
        return _error("Validation could not be completed.", 500)


# ---------------------------------------------------------------------------
# Vite SPA
# ---------------------------------------------------------------------------
def spa(request, route: str = ""):
    root = DIST_DIR.resolve()
    if route:
        candidate = (root / route).resolve()
        try:
            candidate.relative_to(root)
        except ValueError:
            return HttpResponse("Forbidden", status=403)
        if (
            candidate.is_file()
            and candidate.suffix.lower() in _SERVE_EXTENSIONS
        ):
            content_type = mimetypes.guess_type(candidate.name)[0] or "application/octet-stream"
            response = FileResponse(candidate.open("rb"), content_type=content_type)
            if "/assets/" in "/" + route:
                response["Cache-Control"] = "public, max-age=31536000, immutable"
            return response

    index = root / "index.html"
    if index.is_file():
        response = FileResponse(index.open("rb"), content_type="text/html; charset=utf-8")
        response["Cache-Control"] = "no-cache"
        return response

    return HttpResponse(
        "<!doctype html><meta charset='utf-8'>"
        "<title>Company Check</title>"
        "<body style='font-family:system-ui;background:#070b14;color:#e2e8f0;"
        "display:grid;place-items:center;min-height:100vh'>"
        "<div style='max-width:640px;padding:32px'>"
        "<h1>Frontend not built yet</h1>"
        "<p>Run <code>npm install</code> and <code>npm run build</code> inside "
        "<code>frontend/</code>, then reload this page.</p>"
        "<p>The JSON API is already available under <code>/api/</code>.</p>"
        "</div></body>",
        status=200,
    )
