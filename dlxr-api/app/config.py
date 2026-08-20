from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    # -- App --
    app_name: str
    debug: bool
    jwt_secret: str
    jwt_expire_minutes: int

    # -- Database --
    database_url: str
    database_url_sync: str

    # -- LTI 1.3 --
    lti_issuer: str
    lti_client_id: str
    lti_deployment_id: str
    lti_auth_login_url: str
    lti_auth_token_url: str
    lti_keyset_url: str
    lti_tool_private_key_path: str
    lti_tool_public_key_path: str
    lti_state_backend: str
    lti_state_ttl_seconds: int
    lti_state_require_redis: bool

    # -- Shared Redis (LTI state, future queues/cache) --
    redis_url: str

    # -- Learning Locker (optional, if forwarding xAPI) --
    lrs_endpoint: str
    lrs_key: str
    lrs_secret: str
    lrs_verify_tls: bool

    # -- xAPI forwarding retry worker --
    xapi_retry_enabled: bool
    xapi_retry_interval_seconds: int
    xapi_retry_batch_size: int
    xapi_retry_base_delay_seconds: int
    xapi_retry_max_backoff_seconds: int

    # -- Telemetry websocket hardening --
    telemetry_batch_size: int
    telemetry_flush_interval_seconds: float
    telemetry_require_session_query: bool

    # -- Chat Bridge --
    flask_chat_base: str

    model_config = {"env_file": ".env", "extra": "ignore"}


@lru_cache
def get_settings() -> Settings:
    return Settings()
