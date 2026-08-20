# dlxr-api

FastAPI backend for the DLXR platform.

## Responsibilities

- Shared identity (`/auth/*`)
- Session lifecycle (`/api/sessions`)
- Telemetry ingest (`/ws/telemetry`)
- xAPI storage and Learning Locker forwarding (`/xapi/*`)
- LTI 1.3 launch and grade passback (`/lti/*`)
- Prometheus metrics (`/metrics`)

## Runtime

This component runs inside the unified root `docker-compose.yml` as service `dlxr_api`.

## Key Endpoints

### Auth

- `POST /auth/register`
- `POST /auth/login` (accepts `email` or `username` + `password`)
- `GET /auth/me`

### Sessions

- `POST /api/sessions`
- `GET /api/sessions`
- `GET /api/sessions/{session_id}`
- `PATCH /api/sessions/{session_id}`

`PATCH /api/sessions/{session_id}` closes the session and stores score.
If the session has LTI launch context, the API also attempts Moodle grade passback automatically.

### Telemetry

- `WS /ws/telemetry?session_id=<uuid>`

Telemetry frames must include matching `session_id`.

### xAPI

- `POST /xapi/statements`
- `GET /xapi/statements`
- `GET /xapi/failed`
- `POST /xapi/retry-failed`

xAPI statements are always stored locally first.
If `LRS_ENDPOINT` is configured, statements are forwarded to Learning Locker and retried by background worker on failures.

### LTI

- `POST|GET /lti/login`
- `POST /lti/launch`
- `POST /lti/grade/{session_id}`
- `GET /lti/jwks`

## Environment Variables

All variables are sourced from the root `.env`:

- `DATABASE_URL`, `DATABASE_URL_SYNC`
- `JWT_SECRET`, `JWT_EXPIRE_MINUTES`
- `LTI_ISSUER`, `LTI_CLIENT_ID`, `LTI_DEPLOYMENT_ID`
- `LTI_AUTH_LOGIN_URL`, `LTI_AUTH_TOKEN_URL`, `LTI_KEYSET_URL`
- `LTI_TOOL_PRIVATE_KEY_PATH`, `LTI_TOOL_PUBLIC_KEY_PATH`
- `REDIS_URL`
- `LRS_ENDPOINT`, `LRS_KEY`, `LRS_SECRET`, `LRS_VERIFY_TLS`
- `XAPI_RETRY_*`
- `TELEMETRY_*`

## Local Verification

```bash
curl -s http://<DOMAIN_IP>:8000/health
curl -s http://<DOMAIN_IP>:8000/ | jq
```

## Notes

- DB schema is managed by Alembic migrations in `dlxr-api/alembic`.
- LTI keys are read from `dlxr-api/lti-keys` mounted into `/app/lti` in container.
