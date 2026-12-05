"""Middleware for strict security headers and local dev cache busting."""

from django.conf import settings


class DevNoCacheMiddleware:
    """Disable browser caching of HTML/static JS modules during local development."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if settings.DEBUG and (request.path.startswith("/static/") or request.path == "/"):
            response["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
            response["Pragma"] = "no-cache"
        return response


class SecurityHeadersMiddleware:
    """Attach hardened CSP, Permissions-Policy, and COOP headers on responses."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if not response.has_header("Content-Security-Policy"):
            response["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self'; "
                "style-src 'self' 'unsafe-inline'; "
                "img-src 'self' data: blob:; "
                "font-src 'self' data:; "
                "connect-src 'self'; "
                "object-src 'none'; "
                "base-uri 'self'; "
                "frame-ancestors 'self'; "
                "form-action 'self'"
            )
        if not response.has_header("Permissions-Policy"):
            response["Permissions-Policy"] = (
                "geolocation=(), microphone=(), camera=(self), display-capture=(self)"
            )
        if not response.has_header("Cross-Origin-Opener-Policy"):
            response["Cross-Origin-Opener-Policy"] = "same-origin"
        return response
