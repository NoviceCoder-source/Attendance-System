from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect
from django.urls import reverse


class FrameAncestorsMiddleware:
    """Control iframe embedding (e.g. inside a WordPress page).

    With ``FRAME_ANCESTORS`` unset the app refuses to be framed. With it set,
    only the listed origins may embed the app.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        if getattr(response, "_allow_any_frame", False):
            return response
        if settings.FRAME_ANCESTORS:
            response["Content-Security-Policy"] = "frame-ancestors 'self' " + " ".join(settings.FRAME_ANCESTORS)
        else:
            response.setdefault("X-Frame-Options", "SAMEORIGIN")
            response.setdefault("Content-Security-Policy", "frame-ancestors 'self'")
        return response


class TemporaryPasswordMiddleware:
    """Until a temporary password is replaced, allow only the change-password and logout pages."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if user.is_authenticated and user.must_change_password and not self._allowed(request.path):
            if request.path.startswith("/api/"):
                return JsonResponse({"detail": "Change your temporary password in the app first."}, status=403)
            return redirect("accounts:password_change")
        return self.get_response(request)

    @staticmethod
    def _allowed(path):
        if path in {reverse(n) for n in ("accounts:password_change", "accounts:logout", "manifest", "service_worker", "healthz")}:
            return True
        return path.startswith((settings.STATIC_URL, settings.MEDIA_URL))


class ApiCorsMiddleware:
    """Minimal CORS support for ``/api/`` used by an optional Vercel frontend
    or a WordPress site. Only origins in ``CORS_ALLOWED_ORIGINS`` are allowed.
    Token authentication is used cross-origin, so cookies are never shared.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        origin = request.headers.get("Origin")
        allowed = origin and request.path.startswith("/api/") and origin in settings.CORS_ALLOWED_ORIGINS
        if allowed and request.method == "OPTIONS":
            response = HttpResponse(status=204)
        else:
            response = self.get_response(request)
        if allowed:
            response["Access-Control-Allow-Origin"] = origin
            response["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
            response["Access-Control-Allow-Headers"] = "Authorization, Content-Type"
            response["Access-Control-Max-Age"] = "600"
            response["Vary"] = "Origin"
        return response
