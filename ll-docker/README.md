# ll-docker

Learning Locker deployment bundle used by DLXR for xAPI/LRS storage.

## Responsibilities

- Serve Learning Locker UI/API via nginx (`80`/`443`)
- Serve xAPI service under `/data/xAPI`
- Provide MongoDB + Redis + worker runtime for Learning Locker

## Runtime

This component runs inside the unified root `docker-compose.yml` as services:
- `ll_mongo`
- `ll_redis`
- `ll_xapi`
- `ll_api`
- `ll_ui`
- `ll_worker`
- `ll_nginx`

`DOMAIN_NAME` is set from root `DOMAIN_IP`.
All environment variables are sourced from the root `.env`.

## Architecture

Nginx acts as the reverse proxy for Learning Locker:
- Terminates SSL (self-signed certs in `nginx/dev-ssl/`)
- Proxies `/data/xAPI*` requests to the xAPI service (`ll_xapi:8081`)
- Proxies all other traffic to the UI service (`ll_ui:3000`)

## DLXR API Integration

DLXR API forwards xAPI statements to:

`https://<DOMAIN_IP>/data/xAPI`

Required credentials are configured in root `.env`:
- `LRS_KEY`
- `LRS_SECRET`

## Health Checks

```bash
curl -k https://<DOMAIN_IP>/
curl -k https://<DOMAIN_IP>/data/xAPI/about
```

## Data Persistence

Persistent folders are under `ll-docker/data/`:
- `mongo`
- `xapi-storage`
- `app-storage`
- `ui-logs`
