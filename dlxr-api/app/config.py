"""Runtime settings.

Every value comes from the environment (root .env -> docker-compose.yml).
No field has a default: a missing variable stops the service at start-up.
"""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", case_sensitive=False)

    api_internal_port: int
    api_log_level: str

    # Storage
    database_url: str
    database_url_sync: str
    db_pool_size: int
    db_pool_max_overflow: int
    db_name: str
    db_readonly_user: str
    db_readonly_password: str
    redis_url: str

    # Security
    jwt_secret: str
    jwt_expire_minutes: int
    admin_api_token: str

    # Public URLs (as seen by browsers and the headset)
    api_public_url: str
    dashboard_public_url: str
    moodle_public_url: str
    mediamtx_public_webrtc_url: str

    # Moodle web service used to verify game logins
    moodle_ws_service: str

    # MediaMTX (internal)
    mediamtx_api_url: str
    mediamtx_hook_secret: str

    # LTI 1.3
    lti_tool_name: str
    lti_issuer: str
    lti_client_id: str
    lti_deployment_id: str
    lti_auth_login_url: str
    lti_auth_token_url: str
    lti_keyset_url: str
    lti_tool_private_key_path: str
    lti_tool_public_key_path: str
    lti_state_ttl_seconds: int
    lti_grade_score_maximum: float
    sso_code_ttl_seconds: int

    # Learning Locker forwarding
    lrs_endpoint: str
    lrs_key: str
    lrs_secret: str
    xapi_retry_interval_seconds: float
    xapi_retry_batch_size: int
    xapi_retry_base_delay_seconds: float
    xapi_retry_max_backoff_seconds: float
    xapi_forward_timeout_seconds: float

    # Telemetry WebSocket
    telemetry_batch_size: int
    telemetry_flush_interval_seconds: float
    telemetry_ping_interval_seconds: float
    telemetry_ping_timeout_seconds: float

    # Session lifecycle and video sampling
    session_idle_timeout_minutes: float
    session_max_duration_hours: float
    session_expiry_check_interval_seconds: float
    video_stats_poll_interval_seconds: float

    # KPI definitions and targets
    kpi_success_mission_id: int
    kpi_ttc_mission_id: int
    kpi1_rtt_target_ms: float
    kpi2_jitter_target_ms: float
    kpi3_mtp_median_target_ms: float
    kpi3_mtp_p95_target_ms: float
    kpi4_success_rate_target_pct: float
    kpi5_ttc_target_minutes: float
    kpi6_sus_target: float
    kpi_video_rtp_clock_rate: int


@lru_cache
def get_settings() -> Settings:
    return Settings()
