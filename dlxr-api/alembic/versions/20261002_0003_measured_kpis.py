"""Measured KPI data model

- users: Moodle identity + role, no local passwords
- sessions: run, outcome, synthetic flag, activity tracking, grade status
- lti_launch_contexts replaces the per-session LTI columns
- runs (experiment runs), network_probes (server RTT), video_samples (MediaMTX),
  chat_messages, sus_responses, kpi_settings
- kpi_summary(): the single definition of KPI1-KPI6 (used by the API and Grafana)

Revision ID: 20261002_0003
Revises: 20260420_0002
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "20261002_0003"
down_revision = "20260420_0002"
branch_labels = None
depends_on = None

UUID = postgresql.UUID(as_uuid=True)

KPI_SUMMARY = r"""
CREATE OR REPLACE FUNCTION kpi_summary(
    p_run text,
    p_from timestamptz,
    p_to timestamptz,
    p_include_synthetic boolean
) RETURNS TABLE (
    kpi_id text,
    metric text,
    measured double precision,
    unit text,
    samples bigint,
    target double precision,
    comparator text,
    target_met boolean,
    data_source text
)
LANGUAGE sql STABLE AS $fn$
WITH cfg AS (
    SELECT
        max(value) FILTER (WHERE key = 'success_mission_id')::int        AS success_mission,
        max(value) FILTER (WHERE key = 'ttc_mission_id')::int            AS ttc_mission,
        max(value) FILTER (WHERE key = 'kpi1_rtt_target_ms')             AS t_rtt,
        max(value) FILTER (WHERE key = 'kpi2_jitter_target_ms')          AS t_jitter,
        max(value) FILTER (WHERE key = 'kpi3_mtp_median_target_ms')      AS t_mtp_med,
        max(value) FILTER (WHERE key = 'kpi3_mtp_p95_target_ms')         AS t_mtp_p95,
        max(value) FILTER (WHERE key = 'kpi4_success_rate_target_pct')   AS t_success,
        max(value) FILTER (WHERE key = 'kpi5_ttc_target_minutes')        AS t_ttc,
        max(value) FILTER (WHERE key = 'kpi6_sus_target')                AS t_sus
    FROM kpi_settings
),
scope AS (
    SELECT s.*
    FROM sessions s
    LEFT JOIN runs r ON r.id = s.run_id
    WHERE (p_include_synthetic OR NOT s.is_synthetic)
      AND (p_run IS NULL OR r.name = p_run)
      AND s.started_at >= p_from AND s.started_at < p_to
),
rtt AS (
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY p.rtt_ms)  AS med,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY p.rtt_ms) AS p95,
           count(p.rtt_ms)                                        AS n,
           count(*) FILTER (WHERE p.lost)                         AS lost
    FROM network_probes p JOIN scope s ON s.id = p.session_id
),
pdv AS (
    SELECT avg(abs(d)) AS mean_abs, count(d) AS n
    FROM (
        SELECT p.rtt_ms - lag(p.rtt_ms) OVER (PARTITION BY p.session_id ORDER BY p.sent_at) AS d
        FROM network_probes p JOIN scope s ON s.id = p.session_id
        WHERE NOT p.lost
    ) x
    WHERE d IS NOT NULL
),
vid AS (
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY v.jitter_ms)  AS jitter_med,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY v.jitter_ms) AS jitter_p95,
           count(*)                                                  AS n,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY v.bitrate_kbps) AS bitrate_med,
           count(v.bitrate_kbps)                                     AS n_bitrate,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY v.loss_pct)   AS loss_med,
           count(v.loss_pct)                                         AS n_loss
    FROM video_samples v JOIN scope s ON s.id = v.session_id
),
mtp AS (
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY t.mtp_ms)  AS med,
           percentile_cont(0.95) WITHIN GROUP (ORDER BY t.mtp_ms) AS p95,
           count(*)                                               AS n,
           count(*) FILTER (WHERE t.mtp_source = 'client_reported_legacy') AS undeclared
    FROM telemetry t JOIN scope s ON s.id = t.session_id
    WHERE t.mtp_ms IS NOT NULL
),
fps AS (
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY t.frame_rate)  AS med,
           percentile_cont(0.05) WITHIN GROUP (ORDER BY t.frame_rate) AS p5,
           count(*)                                                   AS n
    FROM telemetry t JOIN scope s ON s.id = t.session_id
    WHERE t.frame_rate IS NOT NULL
),
k4 AS (
    SELECT count(*) FILTER (WHERE s.outcome = 'completed')                                  AS ok,
           count(*) FILTER (WHERE s.outcome IN ('completed', 'failed', 'aborted', 'timeout')) AS decided,
           count(*) FILTER (WHERE s.outcome = 'unknown' OR s.outcome IS NULL)               AS unknown
    FROM scope s, cfg
    WHERE s.mission_id = cfg.success_mission AND s.ended_at IS NOT NULL
),
k4_learners AS (
    SELECT count(DISTINCT s.user_id) FILTER (WHERE s.outcome = 'completed') AS ok,
           count(DISTINCT s.user_id)                                       AS n
    FROM scope s, cfg
    WHERE s.mission_id = cfg.success_mission AND s.ended_at IS NOT NULL
      AND s.outcome IN ('completed', 'failed', 'aborted', 'timeout')
),
ttc_sessions AS (
    SELECT s.user_id, s.started_at, s.outcome,
           extract(epoch FROM (s.ended_at - s.started_at)) AS secs
    FROM scope s, cfg
    WHERE s.mission_id = cfg.ttc_mission AND s.ended_at IS NOT NULL AND s.user_id IS NOT NULL
      AND s.outcome IS DISTINCT FROM 'unknown'
),
ttc_first_ok AS (
    SELECT user_id, min(started_at) AS first_ok
    FROM ttc_sessions WHERE outcome = 'completed' GROUP BY user_id
),
ttc_learner AS (
    SELECT t.user_id, sum(t.secs) / 60.0 AS minutes
    FROM ttc_sessions t JOIN ttc_first_ok f ON f.user_id = t.user_id AND t.started_at <= f.first_ok
    GROUP BY t.user_id
),
ttc AS (
    SELECT percentile_cont(0.5) WITHIN GROUP (ORDER BY minutes) AS med,
           avg(minutes)                                         AS mean,
           count(*)                                             AS n,
           (SELECT count(DISTINCT user_id) FROM ttc_sessions)   AS attempted
    FROM ttc_learner
),
sus AS (
    SELECT avg(r.score) AS mean,
           percentile_cont(0.5) WITHIN GROUP (ORDER BY r.score) AS med,
           count(*) AS n
    FROM sus_responses r
    LEFT JOIN runs ru ON ru.id = r.run_id
    WHERE (p_include_synthetic OR NOT r.is_synthetic)
      AND (p_run IS NULL OR ru.name = p_run)
      AND r.submitted_at >= p_from AND r.submitted_at < p_to
),
coverage AS (
    SELECT count(*)                                                                    AS sessions,
           count(*) FILTER (WHERE ended_at IS NOT NULL)                                AS ended,
           count(*) FILTER (WHERE EXISTS (SELECT 1 FROM network_probes p WHERE p.session_id = scope.id)) AS with_rtt,
           count(*) FILTER (WHERE EXISTS (SELECT 1 FROM video_samples v WHERE v.session_id = scope.id))  AS with_video,
           count(*) FILTER (WHERE EXISTS (SELECT 1 FROM telemetry t WHERE t.session_id = scope.id AND t.mtp_ms IS NOT NULL)) AS with_mtp
    FROM scope
)
SELECT 'KPI1', 'Network RTT median (server ping/pong on telemetry WebSocket)', rtt.med, 'ms', rtt.n,
       cfg.t_rtt, '<=', CASE WHEN rtt.n > 0 THEN rtt.med <= cfg.t_rtt END, 'network_probes'
FROM rtt, cfg
UNION ALL
SELECT 'KPI1', 'Network RTT p95', rtt.p95, 'ms', rtt.n, NULL, NULL, NULL, 'network_probes' FROM rtt
UNION ALL
SELECT 'KPI1', 'RTT probes without answer', rtt.lost, 'count', rtt.n + rtt.lost, NULL, NULL, NULL, 'network_probes' FROM rtt
UNION ALL
SELECT 'KPI2', 'Video RTP jitter median (MediaMTX, headset -> server)', vid.jitter_med, 'ms', vid.n,
       cfg.t_jitter, '<=', CASE WHEN vid.n > 0 THEN vid.jitter_med <= cfg.t_jitter END, 'video_samples'
FROM vid, cfg
UNION ALL
SELECT 'KPI2', 'Video RTP jitter p95', vid.jitter_p95, 'ms', vid.n, NULL, NULL, NULL, 'video_samples' FROM vid
UNION ALL
SELECT 'KPI2', 'RTT variation (mean |delta| of consecutive probes)', pdv.mean_abs, 'ms', pdv.n,
       NULL, NULL, NULL, 'network_probes' FROM pdv
UNION ALL
SELECT 'KPI3', 'Motion-to-photon median (headset OpenXR runtime)', mtp.med, 'ms', mtp.n,
       cfg.t_mtp_med, '<=', CASE WHEN mtp.n > 0 THEN mtp.med <= cfg.t_mtp_med END, 'telemetry.mtp_ms'
FROM mtp, cfg
UNION ALL
SELECT 'KPI3', 'Motion-to-photon p95', mtp.p95, 'ms', mtp.n,
       cfg.t_mtp_p95, '<=', CASE WHEN mtp.n > 0 THEN mtp.p95 <= cfg.t_mtp_p95 END, 'telemetry.mtp_ms'
FROM mtp, cfg
UNION ALL
SELECT 'KPI3', 'MTP samples without a declared measurement method', mtp.undeclared, 'count', mtp.n,
       NULL, NULL, NULL, 'telemetry.mtp_source'
FROM mtp
UNION ALL
SELECT 'KPI4', 'Mission success rate (sessions, mission ' || cfg.success_mission || ')',
       CASE WHEN k4.decided > 0 THEN 100.0 * k4.ok / k4.decided END, '%', k4.decided,
       cfg.t_success, '>=', CASE WHEN k4.decided > 0 THEN 100.0 * k4.ok / k4.decided >= cfg.t_success END, 'sessions'
FROM k4, cfg
UNION ALL
SELECT 'KPI4', 'Learners who completed mission ' || cfg.success_mission,
       CASE WHEN k4_learners.n > 0 THEN 100.0 * k4_learners.ok / k4_learners.n END, '%', k4_learners.n,
       NULL, NULL, NULL, 'sessions'
FROM k4_learners, cfg
UNION ALL
SELECT 'KPI4', 'Ended sessions with unreported outcome (excluded)', k4.unknown, 'count', k4.unknown,
       NULL, NULL, NULL, 'sessions'
FROM k4
UNION ALL
SELECT 'KPI5', 'Time-to-competence median (mission ' || cfg.ttc_mission || ', play time until first completion)',
       ttc.med, 'min', ttc.n, cfg.t_ttc, '<=', CASE WHEN ttc.n > 0 THEN ttc.med <= cfg.t_ttc END, 'sessions'
FROM ttc, cfg
UNION ALL
SELECT 'KPI5', 'Time-to-competence mean', ttc.mean, 'min', ttc.n, NULL, NULL, NULL, 'sessions' FROM ttc
UNION ALL
SELECT 'KPI5', 'Learners who attempted the mission', ttc.attempted, 'count', ttc.attempted,
       NULL, NULL, NULL, 'sessions' FROM ttc
UNION ALL
SELECT 'KPI6', 'SUS score mean', sus.mean, 'points', sus.n,
       cfg.t_sus, '>=', CASE WHEN sus.n > 0 THEN sus.mean >= cfg.t_sus END, 'sus_responses'
FROM sus, cfg
UNION ALL
SELECT 'KPI6', 'SUS score median', sus.med, 'points', sus.n, NULL, NULL, NULL, 'sus_responses' FROM sus
UNION ALL
SELECT 'APP', 'Frame rate median (headset)', fps.med, 'fps', fps.n, NULL, NULL, NULL, 'telemetry.frame_rate' FROM fps
UNION ALL
SELECT 'APP', 'Frame rate 5th percentile (headset)', fps.p5, 'fps', fps.n, NULL, NULL, NULL, 'telemetry.frame_rate' FROM fps
UNION ALL
SELECT 'VIDEO', 'Video bitrate median (MediaMTX)', vid.bitrate_med, 'kbit/s', vid.n_bitrate, NULL, NULL, NULL, 'video_samples' FROM vid
UNION ALL
SELECT 'VIDEO', 'Video packet loss median (MediaMTX)', vid.loss_med, '%', vid.n_loss, NULL, NULL, NULL, 'video_samples' FROM vid
UNION ALL
SELECT 'DATA', 'Sessions in scope', coverage.sessions, 'count', coverage.sessions, NULL, NULL, NULL, 'sessions' FROM coverage
UNION ALL
SELECT 'DATA', 'Sessions ended', coverage.ended, 'count', coverage.sessions, NULL, NULL, NULL, 'sessions' FROM coverage
UNION ALL
SELECT 'DATA', 'Sessions with RTT probes', coverage.with_rtt, 'count', coverage.sessions, NULL, NULL, NULL, 'network_probes' FROM coverage
UNION ALL
SELECT 'DATA', 'Sessions with video samples', coverage.with_video, 'count', coverage.sessions, NULL, NULL, NULL, 'video_samples' FROM coverage
UNION ALL
SELECT 'DATA', 'Sessions with motion-to-photon data', coverage.with_mtp, 'count', coverage.sessions, NULL, NULL, NULL, 'telemetry.mtp_ms' FROM coverage
$fn$;
"""


def upgrade() -> None:
    op.drop_table("lti_platforms")

    # --- users: identity comes from Moodle; no local passwords -------------------
    op.add_column("users", sa.Column("username", sa.String(100), nullable=True))
    op.add_column("users", sa.Column("moodle_user_id", sa.Integer(), nullable=True))
    op.add_column("users", sa.Column("role", sa.String(16), nullable=False, server_default="learner"))
    op.add_column("users", sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint("uq_users_moodle_user_id", "users", ["moodle_user_id"])
    op.alter_column("users", "display_name", type_=sa.String(256))
    op.drop_column("users", "password_hash")

    # --- experiment runs ------------------------------------------------------------
    op.create_table(
        "runs",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("name", sa.String(128), nullable=False, unique=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("network_profile", sa.String(128), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('pilot', 'test')", name="ck_runs_kind"),
    )
    # At most one active (not ended) run at a time.
    op.execute("CREATE UNIQUE INDEX uq_runs_single_active ON runs ((true)) WHERE ended_at IS NULL")

    # --- LTI launch contexts ----------------------------------------------------------
    op.create_table(
        "lti_launch_contexts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lti_user_sub", sa.String(256), nullable=False),
        sa.Column("resource_link_id", sa.String(256), nullable=False),
        sa.Column("course_context_id", sa.String(256), nullable=True),
        sa.Column("course_title", sa.String(512), nullable=True),
        sa.Column("ags_lineitems_url", sa.String(1024), nullable=True),
        sa.Column("ags_scopes", sa.JSON(), nullable=True),
        sa.Column("roles", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("last_launch_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.UniqueConstraint("user_id", "resource_link_id", name="uq_lti_context_user_link"),
    )
    op.create_index("ix_lti_launch_contexts_user_id", "lti_launch_contexts", ["user_id"])

    # --- sessions -----------------------------------------------------------------------
    op.drop_index("ix_sessions_lti_launch_id", table_name="sessions")
    for column in ("lti_lineitem_url", "lti_access_token", "lti_launch_id", "lti_user_sub"):
        op.drop_column("sessions", column)
    op.add_column("sessions", sa.Column("run_id", UUID, sa.ForeignKey("runs.id", ondelete="SET NULL"), nullable=True))
    op.create_index("ix_sessions_run_id", "sessions", ["run_id"])
    op.add_column("sessions", sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.add_column("sessions", sa.Column("last_activity_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("sessions", sa.Column("end_reason", sa.String(32), nullable=True))
    op.add_column("sessions", sa.Column("outcome", sa.String(16), nullable=True))
    op.add_column("sessions", sa.Column("client_info", sa.JSON(), nullable=True))
    op.add_column("sessions", sa.Column("grade_status", sa.String(32), nullable=True))
    op.add_column("sessions", sa.Column("grade_detail", sa.Text(), nullable=True))
    op.create_check_constraint(
        "ck_sessions_outcome", "sessions",
        "outcome IS NULL OR outcome IN ('completed', 'failed', 'aborted', 'timeout', 'unknown')",
    )
    # Sessions ended before this version never said whether a non-completed
    # mission failed or was abandoned: record that honestly as "unknown".
    op.execute(
        "UPDATE sessions SET outcome = CASE WHEN completed THEN 'completed' ELSE 'unknown' END, "
        "end_reason = 'client' WHERE ended_at IS NOT NULL"
    )

    # --- telemetry ----------------------------------------------------------------------
    op.alter_column("telemetry", "id", type_=sa.BigInteger())
    op.alter_column("telemetry", "timestamp", new_column_name="received_at")
    op.create_index("ix_telemetry_received_at", "telemetry", ["received_at"])
    op.add_column("telemetry", sa.Column("client_ts", sa.DateTime(timezone=True), nullable=True))
    op.add_column("telemetry", sa.Column("mtp_ms", sa.Float(), nullable=True))
    op.add_column("telemetry", sa.Column("mtp_source", sa.String(64), nullable=True))
    op.add_column("telemetry", sa.Column("client_rtt_ms", sa.Float(), nullable=True))
    op.add_column("telemetry", sa.Column("client_jitter_ms", sa.Float(), nullable=True))
    op.add_column("telemetry", sa.Column("client_net_source", sa.String(64), nullable=True))
    op.drop_constraint("telemetry_session_id_fkey", "telemetry", type_="foreignkey")
    op.create_foreign_key("fk_telemetry_session", "telemetry", "sessions", ["session_id"], ["id"], ondelete="CASCADE")

    # --- xAPI ---------------------------------------------------------------------------
    op.add_column("xapi_statements", sa.Column("lrs_rejected", sa.Boolean(), nullable=False, server_default=sa.text("false")))
    op.drop_constraint("xapi_statements_session_id_fkey", "xapi_statements", type_="foreignkey")
    op.create_foreign_key("fk_xapi_session", "xapi_statements", "sessions", ["session_id"], ["id"], ondelete="CASCADE")

    # --- measurements -------------------------------------------------------------------
    op.create_table(
        "network_probes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("session_id", UUID, sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rtt_ms", sa.Float(), nullable=True),
        sa.Column("lost", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("method", sa.String(32), nullable=False),
    )
    op.create_index("ix_network_probes_session_sent", "network_probes", ["session_id", "sent_at"])
    op.create_index("ix_network_probes_sent_at", "network_probes", ["sent_at"])

    op.create_table(
        "video_samples",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("session_id", UUID, sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sampled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("mediamtx_session_id", sa.String(64), nullable=False),
        sa.Column("inbound_bytes", sa.BigInteger(), nullable=False),
        sa.Column("rtp_packets", sa.BigInteger(), nullable=False),
        sa.Column("rtp_packets_lost", sa.BigInteger(), nullable=False),
        sa.Column("jitter_ms", sa.Float(), nullable=False),
        sa.Column("bitrate_kbps", sa.Float(), nullable=True),
        sa.Column("loss_pct", sa.Float(), nullable=True),
    )
    op.create_index("ix_video_samples_session_sampled", "video_samples", ["session_id", "sampled_at"])
    op.create_index("ix_video_samples_sampled_at", "video_samples", ["sampled_at"])

    op.create_table(
        "chat_messages",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("session_id", UUID, sa.ForeignKey("sessions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("sender_user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("sender_name", sa.String(256), nullable=False),
        sa.Column("sender_role", sa.String(16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_chat_messages_session_id", "chat_messages", ["session_id", "created_at"])

    op.create_table(
        "sus_responses",
        sa.Column("id", UUID, primary_key=True),
        sa.Column("user_id", UUID, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("run_id", UUID, sa.ForeignKey("runs.id", ondelete="SET NULL"), nullable=True),
        sa.Column("is_synthetic", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("answers", sa.JSON(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.CheckConstraint("score >= 0 AND score <= 100", name="ck_sus_score_range"),
    )
    op.create_index("ix_sus_responses_user_id", "sus_responses", ["user_id"])
    op.create_index("ix_sus_responses_run_id", "sus_responses", ["run_id"])

    op.create_table(
        "kpi_settings",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.Float(), nullable=False),
    )

    op.execute(KPI_SUMMARY)


def downgrade() -> None:
    raise NotImplementedError("Downgrading past the measured-KPI data model is not supported.")
