import hashlib

from sqlalchemy import func, select

from app.models.rate_limit import RateLimitBucket
from app.services.rate_limit_cleanup import cleanup_expired_rate_limit_buckets
from tests.conftest import TestingSessionLocal


def _bucket(key: str, expires_at: int) -> RateLimitBucket:
    return RateLimitBucket(key_hash=hashlib.sha256(key.encode()).hexdigest(), window_start=0, request_count=1, expires_at=expires_at)


def test_cleanup_deletes_only_expired_buckets_and_keeps_boundary_future():
    db = TestingSessionLocal()
    try:
        db.add_all([_bucket("boundary-a", 99), _bucket("boundary-b", 100), _bucket("boundary-c", 101)])
        db.commit()
        deleted = cleanup_expired_rate_limit_buckets(db, now=100)
        remaining = db.scalars(select(RateLimitBucket).order_by(RateLimitBucket.key_hash)).all()
        assert deleted == 2
        assert [row.key_hash[0] for row in remaining] == [hashlib.sha256("boundary-c".encode()).hexdigest()]
    finally:
        db.close()


def test_cleanup_is_bounded_and_can_continue_in_later_batches():
    db = TestingSessionLocal()
    try:
        db.add_all([_bucket(f"batch-{char}", 50) for char in "abcde"])
        db.commit()
        first = cleanup_expired_rate_limit_buckets(db, batch_size=2, now=100)
        after_first = db.scalar(select(func.count()).select_from(RateLimitBucket))
        second = cleanup_expired_rate_limit_buckets(db, batch_size=2, now=100)
        third = cleanup_expired_rate_limit_buckets(db, batch_size=2, now=100)
        assert (first, after_first, second, third) == (2, 3, 2, 1)
    finally:
        db.close()


def test_cleanup_rejects_invalid_batch_size():
    db = TestingSessionLocal()
    try:
        for batch_size in (0, -1, 10_001):
            try:
                cleanup_expired_rate_limit_buckets(db, batch_size=batch_size, now=100)
            except ValueError:
                pass
            else:
                raise AssertionError("Invalid batch size was accepted.")
    finally:
        db.close()
