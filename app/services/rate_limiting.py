from datetime import datetime, timezone
import ipaddress
import hashlib
import hmac
import time

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.rate_limit import RateLimitBucket


def _bucket_key(policy: str, client_host: str) -> str:
    secret = settings.secret_key.get_secret_value().encode("utf-8")
    value = f"paysplit-rate-limit:{policy}:{client_host}".encode("utf-8")
    return hmac.new(secret, value, hashlib.sha256).hexdigest()


def consume_rate_limit(
    db: Session,
    *,
    policy: str,
    client_host: str,
    limit: int,
    window_seconds: int,
    now: int | None = None,
) -> tuple[bool, int]:
    """Atomically consume one shared DB-backed fixed-window quota.

    PostgreSQL and SQLite use native UPSERT with RETURNING. Other dialects
    fail closed rather than silently falling back to process-local state.
    """
    if limit < 1 or window_seconds < 1:
        raise ValueError("Rate-limit policy values must be positive.")

    dialect = db.get_bind().dialect.name
    if dialect not in {"postgresql", "sqlite"}:
        raise RuntimeError(f"Unsupported rate-limit database dialect: {dialect}")

    timestamp = int(time.time()) if now is None else int(now)
    window_start = (timestamp // window_seconds) * window_seconds
    expires_at = window_start + (window_seconds * 2)
    key_hash = _bucket_key(policy, client_host)

    values = {
        "key_hash": key_hash,
        "window_start": window_start,
        "request_count": 1,
        "expires_at": expires_at,
    }
    insert = postgresql_insert if dialect == "postgresql" else sqlite_insert
    statement = insert(RateLimitBucket).values(**values)
    excluded = statement.excluded
    same_window = RateLimitBucket.window_start == excluded.window_start

    statement = statement.on_conflict_do_update(
        index_elements=[RateLimitBucket.key_hash],
        set_={
            "window_start": excluded.window_start,
            "request_count": case(
                (same_window, RateLimitBucket.request_count + 1),
                else_=1,
            ),
            "expires_at": excluded.expires_at,
        },
    ).returning(RateLimitBucket.request_count)

    try:
        count = db.execute(statement).scalar_one()
        db.commit()
    except Exception:
        db.rollback()
        raise

    retry_after = max(1, window_start + window_seconds - timestamp)
    return count <= limit, retry_after



def get_trusted_client_host(request: Request) -> str | None:
    """Resolve the client IP without trusting arbitrary forwarded headers.

    X-Forwarded-For is considered only when the immediate ASGI peer belongs
    to TRUSTED_PROXY_CIDRS. Walk the chain from right to left and select the
    first address outside the trusted proxy ranges. Invalid input falls back
    to the direct peer, never to an unvalidated forwarded value.
    """
    peer = request.client.host if request.client else None
    if not peer:
        return None

    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer

    configured = [
        value.strip()
        for value in settings.trusted_proxy_cidrs.split(",")
        if value.strip()
    ]
    if not configured:
        return str(peer_ip)

    try:
        trusted_networks = [ipaddress.ip_network(value, strict=False) for value in configured]
    except ValueError:
        # Misconfiguration must not grant trust to a forwarded address.
        return str(peer_ip)

    def is_trusted(address):
        return any(address.version == network.version and address in network
                   for network in trusted_networks)

    if not is_trusted(peer_ip):
        return str(peer_ip)

    forwarded = request.headers.get("x-forwarded-for", "")
    if not forwarded:
        return str(peer_ip)

    try:
        chain = [ipaddress.ip_address(item.strip()) for item in forwarded.split(",")]
    except ValueError:
        return str(peer_ip)

    for address in reversed(chain):
        if not is_trusted(address):
            return str(address)

    # All supplied hops are trusted proxies. Use the leftmost hop; the edge
    # proxy must overwrite client-supplied X-Forwarded-For before forwarding.
    return str(chain[0]) if chain else str(peer_ip)


def rate_limit(policy: str, *, limit: int, window_seconds: int):
    """FastAPI dependency applying an atomic, cross-worker IP quota."""

    def dependency(
        request: Request,
        db: Session = Depends(get_db),
    ) -> None:
        client_host = get_trusted_client_host(request)
        if not client_host:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Request rate limiting is unavailable.",
            )

        try:
            allowed, retry_after = consume_rate_limit(
                db,
                policy=policy,
                client_host=client_host,
                limit=limit,
                window_seconds=window_seconds,
            )
        except Exception:
            # Fail closed: authentication and account-recovery endpoints
            # must not become unthrottled when the shared store is down.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Request rate limiting is temporarily unavailable.",
            )

        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Too many requests. Please try again later.",
                headers={"Retry-After": str(retry_after)},
            )

    return dependency
