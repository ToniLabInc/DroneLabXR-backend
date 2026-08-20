"""FastAPI ↔ pylti1p3 integration helpers.

pylti1p3 expects framework-specific request/response wrappers.
These adapters bridge FastAPI's Request/Response with pylti1p3.
"""

import json
import logging

import redis

from fastapi import Request
from fastapi.responses import RedirectResponse, HTMLResponse
from pylti1p3.launch_data_storage.cache import CacheDataStorage
from pylti1p3.cookie import CookieService
from pylti1p3.request import Request as LTIRequest
from pylti1p3.redirect import Redirect as LTIRedirect
from pylti1p3.session import SessionService
from pylti1p3.oidc_login import OIDCLogin
from pylti1p3.message_launch import MessageLaunch

from app.config import get_settings

log = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
#  In-memory launch data cache (fine for single-instance; use Redis in prod)
# --------------------------------------------------------------------------- #
_LAUNCH_CACHE: dict[str, dict] = {}


class _MemoryCacheWrapper:
    def __init__(self, cache_dict: dict[str, dict]):
        self._cache_dict = cache_dict

    def get(self, key: str):
        return self._cache_dict.get(key)

    def set(self, key: str, value, exp=None):
        self._cache_dict[key] = value


class _RedisCacheWrapper:
    def __init__(self, client: redis.Redis):
        self._client = client

    def get(self, key: str):
        raw = self._client.get(key)
        if raw is None:
            return None
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        return json.loads(raw)

    def set(self, key: str, value, exp=None):
        payload = json.dumps(value)
        if exp is not None:
            self._client.set(key, payload, ex=exp)
        else:
            self._client.set(key, payload)


class InMemoryLaunchCache(CacheDataStorage):
    _cache = _MemoryCacheWrapper(_LAUNCH_CACHE)
    _lifetime = 600  # 10 min

    def get_value(self, key):
        return self._cache.get(key)

    def set_value(self, key, value, exp=None):
        self._cache[key] = value

    def check_value(self, key):
        return key in self._cache


# --------------------------------------------------------------------------- #
#  FastAPI Request wrapper for pylti1p3
# --------------------------------------------------------------------------- #
class FastAPIRequest(LTIRequest):
    _request: Request
    _post_data: dict
    _session: dict

    def __init__(self, request: Request, post_data: dict | None = None):
        super().__init__()
        self._request = request
        self._post_data = post_data or {}
        # pylti1p3 uses sessions for OIDC state — we track in-memory
        self._session = {}

    def get_param(self, key):
        # Check POST data first, then query params
        if key in self._post_data:
            return self._post_data[key]
        return self._request.query_params.get(key)

    @property
    def session(self):
        return self._session

    @session.setter
    def session(self, value):
        self._session = value

    def is_secure(self):
        return self._request.url.scheme == "https"


# --------------------------------------------------------------------------- #
#  FastAPI Cookie wrapper for pylti1p3
# --------------------------------------------------------------------------- #
class FastAPICookieService(CookieService):
    _response_cookies: dict

    def __init__(self, request: FastAPIRequest):
        # pylti1p3.CookieService has no __init__; keep explicit request handle.
        self._request = request
        self._response_cookies = {}

    def _get_key(self, key):
        return key

    def get_cookie(self, name):
        return self._request._request.cookies.get(name)

    def set_cookie(self, name, value, exp=3600):
        is_secure = self._request.is_secure()
        self._response_cookies[name] = {
            "value": value,
            "max_age": exp,
            "httponly": True,
            # For local HTTP dev, SameSite=None+Secure cookies are dropped by browsers.
            "samesite": "None" if is_secure else "Lax",
            "secure": is_secure,
        }

    def update_response(self, response):
        for name, opts in self._response_cookies.items():
            response.set_cookie(key=name, **opts)
        return response


# --------------------------------------------------------------------------- #
#  FastAPI Redirect wrapper for pylti1p3
# --------------------------------------------------------------------------- #
class FastAPIRedirect(LTIRedirect):
    _location: str
    _cookie_service: FastAPICookieService | None

    def __init__(self, location, cookie_service=None):
        super().__init__()
        self._location = location
        self._cookie_service = cookie_service

    def do_redirect(self):
        resp = RedirectResponse(url=self._location, status_code=302)
        if self._cookie_service:
            self._cookie_service.update_response(resp)
        return resp

    def do_js_redirect(self):
        html = f'<script>window.location="{self._location}";</script>'
        resp = HTMLResponse(content=html)
        if self._cookie_service:
            self._cookie_service.update_response(resp)
        return resp

    def set_redirect_url(self, location):
        self._location = location

    def get_redirect_url(self):
        return self._location


class FastAPISessionService(SessionService):
    def __init__(self, request: FastAPIRequest):
        super().__init__(request)


class FastAPYOIDCLogin(OIDCLogin):
    """pylti1p3 OIDC adapter for FastAPI responses."""

    def get_redirect(self, url: str):
        return FastAPIRedirect(url, self._cookie_service)

    def get_response(self, html: str):
        resp = HTMLResponse(content=html)
        self._cookie_service.update_response(resp)
        return resp


class FastAPIMessageLaunch(MessageLaunch):
    """pylti1p3 MessageLaunch adapter backed by FastAPIRequest."""

    def _get_request_param(self, key: str) -> str:
        return self._request.get_param(key)


class RedisLaunchCache(CacheDataStorage):
    def __init__(self, redis_url: str):
        super().__init__()
        client = redis.Redis.from_url(redis_url, decode_responses=True)
        # Fail fast if Redis is unavailable so caller can fallback.
        client.ping()
        self._cache = _RedisCacheWrapper(client)

    def get_value(self, key):
        key = self._prepare_key(key)
        return self._cache.get(key)

    def set_value(self, key, value, exp=None):
        key = self._prepare_key(key)
        self._cache.set(key, value, exp)

    def check_value(self, key):
        key = self._prepare_key(key)
        return self._cache.get(key) is not None

    def can_set_keys_expiration(self) -> bool:
        return True


def get_launch_data_storage() -> CacheDataStorage:
    settings = get_settings()

    if settings.lti_state_backend.lower() == "redis":
        try:
            return RedisLaunchCache(settings.redis_url)
        except Exception as exc:
            if settings.lti_state_require_redis:
                raise RuntimeError("Redis LTI state backend unavailable and required") from exc
            log.exception("Redis LTI state backend unavailable, falling back to in-memory")

    return InMemoryLaunchCache()


def build_lti_services(request: FastAPIRequest):
    """Create storage, cookie service, and session service for pylti1p3."""
    storage = get_launch_data_storage()
    cookie_service = FastAPICookieService(request)
    session_service = FastAPISessionService(request)
    session_service.set_data_storage(storage)

    settings = get_settings()
    if settings.lti_state_ttl_seconds > 0:
        try:
            session_service.set_launch_data_lifetime(settings.lti_state_ttl_seconds)
        except Exception:
            log.warning("LTI storage backend does not support custom TTL")

    return storage, cookie_service, session_service
