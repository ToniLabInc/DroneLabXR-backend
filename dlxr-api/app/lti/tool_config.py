"""pylti1p3 data storage backed by the database.

pylti1p3 needs a "tool config" object that tells it about registered
LMS platforms (Moodle). This adapter reads from the lti_platforms DB
table and provides the keys from disk.
"""

import json
import os

from pylti1p3.tool_config import ToolConfAbstract


class DLXRToolConfig(ToolConfAbstract):
    """Tool configuration backed by a dict (loaded from DB at startup)."""

    _configs: dict  # {issuer: {client_id: config_dict}}
    _private_key: str
    _public_key: str

    def __init__(self, platforms: list[dict], private_key_path: str, public_key_path: str):
        super().__init__()
        self._configs = {}
        self._private_key = self._read_key(private_key_path)
        self._public_key = self._read_key(public_key_path)

        for p in platforms:
            issuer = p["issuer"]
            client_id = p["client_id"]
            if issuer not in self._configs:
                self._configs[issuer] = {}
            self._configs[issuer][client_id] = {
                "auth_login_url": p["auth_login_url"],
                "auth_token_url": p["auth_token_url"],
                "key_set_url": p["keyset_url"],
                "deployment_ids": [p.get("deployment_id", "1")],
                "private_key_file": private_key_path,
                "public_key_file": public_key_path,
            }

    @staticmethod
    def _read_key(path: str) -> str:
        if os.path.exists(path):
            with open(path) as f:
                return f.read()
        return ""

    def check_iss_has_one_client(self, iss):
        clients = self._configs.get(iss, {})
        return len(clients) == 1

    def check_iss_has_many_clients(self, iss):
        clients = self._configs.get(iss, {})
        return len(clients) > 1

    def find_registration_by_issuer(self, iss, *args, **kwargs):
        clients = self._configs.get(iss, {})
        if not clients:
            return None
        client_id = list(clients.keys())[0]
        return self._make_reg(iss, client_id)

    def find_registration_by_params(self, iss, client_id, *args, **kwargs):
        clients = self._configs.get(iss, {})
        if client_id not in clients:
            return None
        return self._make_reg(iss, client_id)

    def find_deployment(self, iss, deployment_id):
        clients = self._configs.get(iss, {})
        for cfg in clients.values():
            if deployment_id in cfg.get("deployment_ids", []):
                return {"deployment_id": deployment_id}
        return None

    def find_deployment_by_params(self, iss, deployment_id, client_id, *args, **kwargs):
        return self.find_deployment(iss, deployment_id)

    def _make_reg(self, iss, client_id):
        from pylti1p3.registration import Registration

        cfg = self._configs[iss][client_id]
        reg = Registration()
        reg.set_auth_login_url(cfg["auth_login_url"])
        reg.set_auth_token_url(cfg["auth_token_url"])
        reg.set_key_set_url(cfg["key_set_url"])
        reg.set_client_id(client_id)
        reg.set_issuer(iss)
        reg.set_tool_private_key(self._private_key)
        reg.set_tool_public_key(self._public_key)
        return reg

    def get_jwks(self) -> dict:
        """Return JWKS for the /lti/jwks endpoint."""
        from pylti1p3.registration import Registration
        from jose import jwk
        from jose.constants import ALGORITHMS

        if not self._public_key:
            return {"keys": []}

        key = jwk.construct(self._public_key, algorithm=ALGORITHMS.RS256)
        return {"keys": [key.to_dict()]}
