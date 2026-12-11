import argparse
import logging
import signal
import time

from app.core.config import settings
from app.core.database import SessionLocal
from app.services.rate_limit_cleanup import cleanup_expired_rate_limit_buckets

logger = logging.getLogger("paysplit.workers.rate_limit_cleanup")


def run_once(*, batch_size: int = 500) -> int:
    db = SessionLocal()
    try:
        return cleanup_expired_rate_limit_buckets(db, batch_size=batch_size)
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--poll-interval", type=int, default=300)
    parser.add_argument("--batch-size", type=int, default=500)
    args = parser.parse_args()
    if args.poll_interval < 1:
        parser.error("--poll-interval must be at least one second.")
    if not 1 <= args.batch_size <= 10_000:
        parser.error("--batch-size must be between 1 and 10000.")
    logging.basicConfig(level=settings.log_level.upper(), format="%(asctime)s | %(levelname)s | %(name)s | %(message)s")
    stop = False
    def request_stop(signum, frame):
        nonlocal stop
        stop = True
    old_int = signal.signal(signal.SIGINT, request_stop)
    old_term = signal.signal(signal.SIGTERM, request_stop)
    try:
        while not stop:
            deleted = run_once(batch_size=args.batch_size)
            logger.info("Expired rate-limit buckets deleted: %s", deleted)
            if args.once or stop:
                break
            time.sleep(args.poll_interval)
    finally:
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)


if __name__ == "__main__":
    main()
