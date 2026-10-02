"""Game logins are verified by Moodle (the identity provider).

1. POST {moodle}/login/token.php            username|email + password -> web service token
2. core_webservice_get_site_info            -> Moodle user id, username, full name
3. core_user_get_users_by_field (own id)    -> e-mail

The DLXR database stores no passwords.
"""

from dataclasses import dataclass

import httpx

from app.config import get_settings


class MoodleAuthError(Exception):
    def __init__(self, status_code: int, message: str):
        super().__init__(message)
        self.status_code = status_code
        self.message = message


@dataclass
class MoodleIdentity:
    moodle_user_id: int
    username: str
    fullname: str
    email: str


async def _call(client: httpx.AsyncClient, base: str, token: str, function: str, params: dict | None = None):
    response = await client.post(
        f"{base}/webservice/rest/server.php",
        data={"wstoken": token, "wsfunction": function, "moodlewsrestformat": "json", **(params or {})},
    )
    response.raise_for_status()
    data = response.json()
    if isinstance(data, dict) and data.get("exception"):
        raise MoodleAuthError(502, f"Moodle {function} failed: {data.get('message')}")
    return data


async def verify_credentials(login: str, password: str) -> MoodleIdentity:
    settings = get_settings()
    base = settings.moodle_public_url.rstrip("/")
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                f"{base}/login/token.php",
                data={"username": login, "password": password, "service": settings.moodle_ws_service},
            )
            response.raise_for_status()
            data = response.json()
            token = data.get("token")
            if not token:
                if data.get("errorcode") == "invalidlogin":
                    raise MoodleAuthError(401, "Invalid Moodle username/e-mail or password")
                raise MoodleAuthError(403, f"Moodle refused the login: {data.get('error') or data}")

            info = await _call(client, base, token, "core_webservice_get_site_info")
            users = await _call(client, base, token, "core_user_get_users_by_field",
                                {"field": "id", "values[0]": str(info["userid"])})
    except httpx.HTTPError as exc:
        raise MoodleAuthError(503, f"Moodle is not reachable: {type(exc).__name__}: {exc}") from exc

    if not users or not users[0].get("email"):
        raise MoodleAuthError(502, "Moodle did not return the user's e-mail address")
    return MoodleIdentity(
        moodle_user_id=int(info["userid"]),
        username=info["username"],
        fullname=info.get("fullname") or info["username"],
        email=users[0]["email"].strip().lower(),
    )
