"""Account authentication views with brute-force rate limiting."""

import hashlib

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.views import LoginView, LogoutView
from django.core.cache import cache
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache

from .forms import StyledLoginForm, StyledRegisterForm

_RATE_WINDOW_SEC = 300


def _client_ip(request) -> str:
    xff = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if xff:
        return xff.split(",")[0].strip() or "unknown"
    return (request.META.get("REMOTE_ADDR") or "unknown").strip()


def _rate_key(request, scope: str, extra: str = "") -> str:
    raw = f"{scope}:{_client_ip(request)}:{extra.lower().strip()}"
    return "auth_rl:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _is_auth_rate_limited(request, scope: str, extra: str = "") -> bool:
    limit = max(1, int(getattr(settings, "AUTH_RATE_LIMIT_PER_5MIN", 25)))
    key = _rate_key(request, scope, extra)
    return int(cache.get(key) or 0) >= limit


def _record_auth_failure(request, scope: str, extra: str = "") -> None:
    key = _rate_key(request, scope, extra)
    if cache.add(key, 1, timeout=_RATE_WINDOW_SEC):
        return
    try:
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=_RATE_WINDOW_SEC)


def _clear_auth_failures(request, scope: str, extra: str = "") -> None:
    cache.delete(_rate_key(request, scope, extra))


@method_decorator(never_cache, name="dispatch")
class CustomLoginView(LoginView):
    template_name = "accounts/login.html"
    authentication_form = StyledLoginForm
    redirect_authenticated_user = True

    def post(self, request, *args, **kwargs):
        username = str(request.POST.get("username", ""))
        if _is_auth_rate_limited(request, "login", username) or _is_auth_rate_limited(request, "login"):
            return HttpResponse(
                "Too many login attempts. Please wait a few minutes before retrying.",
                status=429,
                content_type="text/plain",
            )
        response = super().post(request, *args, **kwargs)
        if request.user.is_authenticated:
            _clear_auth_failures(request, "login", username)
            _clear_auth_failures(request, "login")
        else:
            _record_auth_failure(request, "login", username)
            _record_auth_failure(request, "login")
        return response


@method_decorator(never_cache, name="dispatch")
class RegisterView(View):
    template_name = "accounts/register.html"

    def get(self, request):
        if request.user.is_authenticated:
            return redirect("core:dashboard")
        return render(request, self.template_name, {"form": StyledRegisterForm()})

    def post(self, request):
        if request.user.is_authenticated:
            return redirect("core:dashboard")
        if _is_auth_rate_limited(request, "register"):
            return HttpResponse(
                "Too many registration attempts. Please try again shortly.",
                status=429,
                content_type="text/plain",
            )
        form = StyledRegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            _clear_auth_failures(request, "register")
            messages.success(request, f"Welcome to SnapForge Studio, {user.username}!")
            return redirect("core:dashboard")
        _record_auth_failure(request, "register")
        return render(request, self.template_name, {"form": form})


class CustomLogoutView(LogoutView):
    next_page = reverse_lazy("accounts:login")
