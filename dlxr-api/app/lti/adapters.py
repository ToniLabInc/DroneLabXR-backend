"""FastAPI ↔ pylti1p3 integration helpers.

pylti1p3 expects framework-specific request/response wrappers.
These adapters bridge FastAPI's Request/Response with pylti1p3.
"""

import json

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


# --------------------------------------------------------------------------- #
#  Redis-backed storage for OIDC state, nonces and launch data
# --------------------------------------------------------------------------- #
class _RedisCacheWrapper:
    def __init__(self, client: redis.Redis):
        self._client = client

    def get(self, key: str):
        raw = self._client.get(key)
        return None if raw is None else json.loads(raw)

    def set(self, key: str, value, exp=None):
        self._client.set(key, json.dumps(value), ex=exp)


_redis_client: redis.Redis | None = None


def _redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        _redis_client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis_client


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
        # pylti1p3 keeps OIDC state in its data storage (Redis); this dict is unused.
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
    def __init__(self):
        super().__init__()
        self._cache = _RedisCacheWrapper(_redis())

    def get_value(self, key):
        return self._cache.get(self._prepare_key(key))

    def set_value(self, key, value, exp=None):
        self._cache.set(self._prepare_key(key), value, exp)

    def check_value(self, key):
        return self._cache.get(self._prepare_key(key)) is not None

    def can_set_keys_expiration(self) -> bool:
        return True


def build_lti_services(request: FastAPIRequest):
    """Create storage, cookie service, and session service for pylti1p3."""
    storage = RedisLaunchCache()
    cookie_service = FastAPICookieService(request)
    session_service = FastAPISessionService(request)
    session_service.set_data_storage(storage)
    session_service.set_launch_data_lifetime(get_settings().lti_state_ttl_seconds)
    return storage, cookie_service, session_service
