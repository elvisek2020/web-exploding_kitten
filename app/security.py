"""Ochrana serveru: rate limit, admin heslo, čištění vstupů, bezpečnostní hlavičky."""
import re
import secrets
import time
import unicodedata
from collections import defaultdict
from typing import Any, Dict, Optional

from fastapi import Request
from starlette.middleware.base import BaseHTTPMiddleware

from . import config, state


class RateLimiter:
    def __init__(self, max_messages: int, window: float = 1.0):
        self.max_messages = max_messages
        self.window = window
        self._buckets: Dict[str, list] = defaultdict(list)

    def is_allowed(self, key: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.window
        bucket = [t for t in self._buckets[key] if t > cutoff]
        if len(bucket) >= self.max_messages:
            self._buckets[key] = bucket
            return False
        bucket.append(now)
        self._buckets[key] = bucket
        return True

    def cleanup(self) -> None:
        now = time.monotonic()
        stale = [k for k, v in self._buckets.items() if not v or v[-1] < now - self.window * 10]
        for k in stale:
            del self._buckets[k]


# ---------------------------------------------------------------------------
# Admin heslo (ochrana proti hádání)
# ---------------------------------------------------------------------------
def admin_locked_out(ip: str) -> bool:
    cutoff = time.monotonic() - config.ADMIN_LOCKOUT_SECONDS
    recent = [t for t in state.admin_failures.get(ip, []) if t > cutoff]
    if recent:
        state.admin_failures[ip] = recent
    else:
        state.admin_failures.pop(ip, None)
    return len(recent) >= config.ADMIN_MAX_FAILED_ATTEMPTS


def record_admin_failure(ip: str) -> None:
    state.admin_failures.setdefault(ip, []).append(time.monotonic())


def check_admin_password(password: str) -> bool:
    if not config.ADMIN_PASSWORD:
        return False
    return secrets.compare_digest(password.encode("utf-8"), config.ADMIN_PASSWORD.encode("utf-8"))


# ---------------------------------------------------------------------------
# Vstupy od klienta
# ---------------------------------------------------------------------------
def clean_text(value: Any) -> str:
    """Normalizuje text od uživatele (jméno hráče, název místnosti).

    Sjednotí Unicode (NFC), bílé znaky nahradí jednou mezerou a odstraní
    řídicí a neviditelné znaky (zero-width, RTL override, nový řádek) -
    brání podvrhování jmen ("Pepa" vs. "Pepa\\u200b") i falšování logů."""
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFC", value)
    value = " ".join(value.split())
    value = "".join(ch for ch in value if not unicodedata.category(ch).startswith("C"))
    return value.strip()


def str_field(data: dict, key: str) -> Optional[str]:
    """Neprázdný řetězec z pole zprávy, jinak None.

    Klient může poslat cokoliv (seznam, objekt) - nehashovatelné typy by
    jinak shodily zpracování zprávy výjimkou."""
    value = data.get(key)
    return value if isinstance(value, str) and value else None


def str_list_field(data: dict, key: str, max_items: int = 5) -> Optional[list]:
    value = data.get(key)
    if not isinstance(value, list) or not 0 < len(value) <= max_items:
        return None
    if not all(isinstance(v, str) and v for v in value):
        return None
    return value


# ---------------------------------------------------------------------------
# HTTP hlavičky
# ---------------------------------------------------------------------------
_HOST_RE = re.compile(r"^[A-Za-z0-9.\-]+(:\d{1,5})?$|^\[[0-9A-Fa-f:.]+\](:\d{1,5})?$")


def content_security_policy(host: str) -> str:
    # 'self' pokrývá ws/wss jen v novějších prohlížečích - WebSocket na
    # vlastní host proto povolujeme i explicitně
    connect = "'self'"
    if _HOST_RE.match(host):
        connect += f" ws://{host} wss://{host}"
    return (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; "
        "media-src 'self' data:; "
        f"connect-src {connect}; "
        "object-src 'none'; "
        "base-uri 'self'; "
        "form-action 'self'; "
        "frame-ancestors 'none'"
    )


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = content_security_policy(
            request.headers.get("host", "")
        )
        return response
