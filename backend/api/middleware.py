"""Security headers and a small per-IP rate limiter for the API."""

from __future__ import annotations

import threading
import time
from collections import defaultdict

from django.conf import settings
from django.http import JsonResponse

_CSP = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; "
    "font-src 'self' data:; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "form-action 'self'; "
    "base-uri 'self'; "
    "object-src 'none'"
)


class SecurityHeadersMiddleware:
    """Add hardening headers to every response (API and SPA)."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        headers = {
            "Content-Security-Policy": _CSP,
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Permissions-Policy": (
                "geolocation=(), microphone=(), camera=(), payment=(), usb=(), "
                "accelerometer=(), gyroscope=(), magnetometer=()"
            ),
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
        for name, value in headers.items():
            if name not in response:
                response[name] = value
        return response


class ApiRateLimitMiddleware:
    """Token-bucket-ish limiter: max N requests per IP per endpoint per minute."""

    LIMIT = 90
    WINDOW = 60.0

    def __init__(self, get_response):
        self.get_response = get_response
        self._hits: dict[tuple[str, str], list[float]] = defaultdict(list)
        self._lock = threading.Lock()
        self._last_prune = time.monotonic()

    def __call__(self, request):
        if not request.path.startswith("/api/") or request.method == "OPTIONS":
            return self.get_response(request)

        ip = request.META.get("REMOTE_ADDR", "unknown")[:64]
        if ip in settings.TRUSTED_PROXY_IPS:
            forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "").split(",", 1)[0].strip()
            if forwarded and len(forwarded) <= 64:
                ip = forwarded
        key = (ip, request.path)

        with self._lock:
            now = time.monotonic()
            if now - self._last_prune > self.WINDOW * 2:
                for bucket in list(self._hits.values()):
                    bucket[:] = [t for t in bucket if now - t < self.WINDOW]
                self._last_prune = now

            hits = self._hits[key]
            hits[:] = [t for t in hits if now - t < self.WINDOW]
            if len(hits) >= self.LIMIT:
                retry = max(1, int(self.WINDOW - (now - hits[0])) + 1)
                response = JsonResponse(
                    {"error": "Too many requests. Please slow down.", "retry_after": retry},
                    status=429,
                )
                response["Retry-After"] = str(retry)
                return response
            hits.append(now)

        return self.get_response(request)
