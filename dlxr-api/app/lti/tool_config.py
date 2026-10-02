"""pylti1p3 tool configuration for the single Moodle platform described in .env."""

from functools import lru_cache
from pathlib import Path

from pylti1p3.registration import Registration
from pylti1p3.tool_config import ToolConfAbstract

from app.config import get_settings


def _read_key(path: str) -> str:
    key = Path(path)
    if not key.is_file() or not key.read_text().strip():
        raise RuntimeError(f"LTI key file {path} is missing or empty (run ./scripts/generate-keys.sh)")
    return key.read_text()


class DLXRToolConfig(ToolConfAbstract):
    def __init__(self):
        super().__init__()
        settings = get_settings()
        self.issuer = settings.lti_issuer
        self.client_id = settings.lti_client_id
        self.deployment_id = settings.lti_deployment_id
        self._private_key = _read_key(settings.lti_tool_private_key_path)
        self._public_key = _read_key(settings.lti_tool_public_key_path)
        self._registration = (
            Registration()
            .set_issuer(self.issuer)
            .set_client_id(self.client_id)
            .set_auth_login_url(settings.lti_auth_login_url)
            .set_auth_token_url(settings.lti_auth_token_url)
            .set_key_set_url(settings.lti_keyset_url)
            .set_tool_private_key(self._private_key)
            .set_tool_public_key(self._public_key)
        )

    def check_iss_has_one_client(self, iss):
        return iss == self.issuer

    def check_iss_has_many_clients(self, iss):
        return False

    def find_registration_by_issuer(self, iss, *args, **kwargs):
        return self._registration if iss == self.issuer else None

    def find_registration_by_params(self, iss, client_id, *args, **kwargs):
        return self._registration if iss == self.issuer and client_id == self.client_id else None

    def find_deployment(self, iss, deployment_id):
        if iss == self.issuer and str(deployment_id) == self.deployment_id:
            return {"deployment_id": deployment_id}
        return None

    def find_deployment_by_params(self, iss, deployment_id, client_id, *args, **kwargs):
        return self.find_deployment(iss, deployment_id) if client_id == self.client_id else None

    def get_jwks(self, iss=None, client_id=None, **kwargs) -> dict:
        return {"keys": [Registration.get_jwk(self._public_key)]}

    @property
    def registration(self) -> Registration:
        return self._registration


@lru_cache
def get_tool_config() -> DLXRToolConfig:
    return DLXRToolConfig()
