"""Shared xAPI forwarding helpers used by API routes and background worker."""

import logging

import httpx

log = logging.getLogger(__name__)


def build_lrs_statements_url(endpoint: str) -> str:
    """Normalize configured LRS endpoint to the statements URL."""
    base = endpoint.rstrip("/")
    if base.endswith("/data/xAPI/statements"):
        return base
    if base.endswith("/data/xAPI"):
        return f"{base}/statements"
    return f"{base}/data/xAPI/statements"


async def forward_statement(statement: dict, settings) -> tuple[bool, str | None]:
    """Forward one xAPI statement to Learning Locker and return result."""
    url = build_lrs_statements_url(settings.lrs_endpoint)

    try:
        async with httpx.AsyncClient(timeout=10.0, verify=settings.lrs_verify_tls) as client:
            resp = await client.post(
                url,
                json=statement,
                auth=(settings.lrs_key, settings.lrs_secret),
                headers={"X-Experience-API-Version": "1.0.3"},
            )
            if resp.status_code >= 400:
                msg = f"HTTP {resp.status_code}: {resp.text[:200]}"
                log.warning("LRS forward failed: %s", msg)
                return False, msg

            return True, None

    except Exception:
        log.exception("Failed to forward xAPI statement to LRS")
        return False, "Exception while forwarding to LRS"
