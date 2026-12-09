import hashlib
import hmac

from app.services.paystack_webhooks import verify_paystack_signature


def _v2_header(body: bytes, secret: str, timestamp: int) -> str:
    message = str(timestamp).encode("ascii") + b"." + body
    digest = hmac.new(secret.encode(), message, hashlib.sha512).hexdigest()
    return f"t={timestamp},v1=whk_test:{digest}"


def test_v2_signature_accepts_valid_raw_body_and_rotated_signatures():
    body = b'{"event":"transfer.success","data":{"reference":"trf_123"}}'
    secret = "whsec_test_secret"
    timestamp = 1_800_000_000
    header = _v2_header(body, secret, timestamp)

    assert verify_paystack_signature(
        raw_body=body,
        paystack_signature=header,
        legacy_signature=None,
        webhook_signing_secret=secret,
        legacy_secret_key=None,
        now=timestamp,
    )


def test_v2_signature_rejects_modified_body_and_stale_timestamp():
    body = b'{"event":"transfer.success"}'
    secret = "whsec_test_secret"
    timestamp = 1_800_000_000
    header = _v2_header(body, secret, timestamp)

    assert not verify_paystack_signature(
        raw_body=body + b" ",
        paystack_signature=header,
        legacy_signature=None,
        webhook_signing_secret=secret,
        legacy_secret_key=None,
        now=timestamp,
    )
    assert not verify_paystack_signature(
        raw_body=body,
        paystack_signature=header,
        legacy_signature=None,
        webhook_signing_secret=secret,
        legacy_secret_key=None,
        now=timestamp + 301,
    )


def test_v2_signature_checks_all_v1_signatures_during_rotation():
    body = b'{"event":"transfer.failed"}'
    old_secret = "whsec_old"
    new_secret = "whsec_new"
    timestamp = 1_800_000_000
    header = (
        f"t={timestamp},"
        f"v1=whk_old:{hmac.new(old_secret.encode(), str(timestamp).encode()+b'.'+body, hashlib.sha512).hexdigest()},"
        f"v1=whk_new:{hmac.new(new_secret.encode(), str(timestamp).encode()+b'.'+body, hashlib.sha512).hexdigest()}"
    )

    assert verify_paystack_signature(
        raw_body=body,
        paystack_signature=header,
        legacy_signature=None,
        webhook_signing_secret=new_secret,
        legacy_secret_key=None,
        now=timestamp,
    )


def test_legacy_signature_is_used_only_when_new_header_is_absent():
    body = b'{"event":"transfer.reversed"}'
    secret = "sk_test_legacy_secret"
    digest = hmac.new(secret.encode(), body, hashlib.sha512).hexdigest()

    assert verify_paystack_signature(
        raw_body=body,
        paystack_signature=None,
        legacy_signature=digest,
        webhook_signing_secret=None,
        legacy_secret_key=secret,
    )
