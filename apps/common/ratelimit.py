"""Tiny cache-based fixed-window rate limiter (no Redis required)."""
import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import JsonResponse

_UNITS = {"s": 1, "m": 60, "h": 3600}


def parse_rate(rate):
    count, unit = rate.split("/")
    return int(count), _UNITS[unit[0]]


def client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR", "")


def is_limited(key, rate):
    """Return True if ``key`` exceeded ``rate`` (e.g. "10/m") in the current window."""
    count, period = parse_rate(rate)
    window = int(time.time() // period)
    cache_key = f"rl:{key}:{window}"
    added = cache.add(cache_key, 1, period + 5)
    if added:
        return False
    try:
        current = cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, period + 5)
        return False
    return current > count


def ratelimit(rate_setting="ATTENDANCE_RATE_LIMIT", key="user"):
    def decorator(view):
        @wraps(view)
        def wrapper(request, *args, **kwargs):
            rate = getattr(settings, rate_setting)
            ident = request.user.pk if key == "user" and request.user.is_authenticated else client_ip(request)
            if is_limited(f"{view.__name__}:{ident}", rate):
                return JsonResponse(
                    {"ok": False, "message": "Too many attempts. Please wait a minute and try again."},
                    status=429,
                )
            return view(request, *args, **kwargs)

        return wrapper

    return decorator
