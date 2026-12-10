import hashlib
import hmac

from app.providers.hepaid_webhooks import verify_hepaid_signature


def _header(body: bytes, secret: str, timestamp: int) -> str:
    digest = hmac.new(
        secret.encode(),
        str(timestamp).encode() + b"." + body,
        hashlib.sha256,
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


def test_valid_hepaid_signature_uses_raw_body_and_whsec_secret():
    body = b'{ "id":"evt_1", "type":"ping" }'
    secret = "whsec_test_secret"
    header = _header(body, secret, 1_800_000_000)
    assert verify_hepaid_signature(
        raw_body=body, signature_header=header,
        signing_secret=secret, now_timestamp=1_800_000_000,
    )


def test_signature_rejects_body_mutation():
    body = b'{"id":"evt_1"}'
    header = _header(body, "whsec_secret", 1_800_000_000)
    assert not verify_hepaid_signature(
        raw_body=b'{"id": "evt_1"}', signature_header=header,
        signing_secret="whsec_secret", now_timestamp=1_800_000_000,
    )


def test_signature_rejects_stale_timestamp_and_malformed_header():
    body = b'{"id":"evt_1"}'
    header = _header(body, "whsec_secret", 1_800_000_000)
    assert not verify_hepaid_signature(
        raw_body=body, signature_header=header,
        signing_secret="whsec_secret", now_timestamp=1_800_000_301,
    )
    assert not verify_hepaid_signature(
        raw_body=body, signature_header="v1=abc",
        signing_secret="whsec_secret", now_timestamp=1_800_000_000,
    )
