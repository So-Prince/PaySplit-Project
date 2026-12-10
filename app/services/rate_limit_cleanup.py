import time

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.rate_limit import RateLimitBucket


def cleanup_expired_rate_limit_buckets(db: Session, *, batch_size: int = 500, now: int | None = None) -> int:
    """Delete at most batch_size expired buckets using one bounded transaction."""
    if not 1 <= batch_size <= 10_000:
        raise ValueError("Batch size must be between 1 and 10000.")
    timestamp = int(time.time()) if now is None else int(now)
    expired_keys = (
        select(RateLimitBucket.key_hash)
        .where(RateLimitBucket.expires_at <= timestamp)
        .order_by(RateLimitBucket.expires_at, RateLimitBucket.key_hash)
        .limit(batch_size)
    )
    result = db.execute(delete(RateLimitBucket).where(RateLimitBucket.key_hash.in_(expired_keys)))
    db.commit()
    return max(0, result.rowcount or 0)
