from types import SimpleNamespace

import pytest

from app.workers import payouts
from app.services.payout_worker import payout_dispatch_enabled


class FakeSession:
    def __init__(self):
        self.closed = False
        self.rolled_back = False

    def close(self):
        self.closed = True

    def rollback(self):
        self.rolled_back = True


class FakeProvider:
    name = "monnify"

    def __init__(self):
        self.closed = False

    def close(self):
        self.closed = True


def _config(**overrides):
    values = {
        "payout_provider": "monnify",
        "monnify_api_key": object(),
        "monnify_secret_key": object(),
        "payout_live_enabled": False,
        "payout_funding_confirmed": False,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_worker_once_runs_reconciliation_and_dispatch_in_separate_sessions(monkeypatch):
    sessions = [FakeSession(), FakeSession()]
    calls = []
    session_index = 0

    def session_factory():
        nonlocal session_index
        session = sessions[session_index]
        session_index += 1
        return session

    def run_events(db, **kwargs):
        calls.append(("events", db, kwargs))
        return {
            "claimed": 2,
            "processed": 1,
            "needs_review": 1,
            "retry_scheduled": 0,
            "failed": 0,
        }

    def run_dispatch(db, **kwargs):
        calls.append(("dispatch", db, kwargs))
        return {
            "claimed": 0,
            "accepted": 0,
            "rejected": 0,
            "needs_reconciliation": 0,
            "already_handled": 0,
            "failed": 0,
        }

    monkeypatch.setattr(payouts, "run_payout_provider_event_batch", run_events)
    monkeypatch.setattr(payouts, "run_payout_dispatch_batch", run_dispatch)

    provider = FakeProvider()
    result = payouts.run_payout_worker_once(
        provider=provider,
        config=_config(),
        session_factory=session_factory,
        batch_size=7,
    )

    assert result["provider_events"]["processed"] == 1
    assert result["provider_events"]["needs_review"] == 1
    assert result["dispatch"]["claimed"] == 0
    assert [call[0] for call in calls] == ["events", "dispatch"]
    assert calls[0][1] is sessions[0]
    assert calls[1][1] is sessions[1]
    assert calls[0][2]["limit"] == 7
    assert calls[1][2]["limit"] == 7
    assert all(session.closed for session in sessions)
    # A caller-supplied provider remains owned by the caller.
    assert provider.closed is False


def test_worker_closes_provider_it_constructs(monkeypatch):
    provider = FakeProvider()
    sessions = [FakeSession(), FakeSession()]
    session_index = 0

    def session_factory():
        nonlocal session_index
        session = sessions[session_index]
        session_index += 1
        return session

    monkeypatch.setattr(payouts, "get_payout_provider", lambda: provider)
    monkeypatch.setattr(
        payouts,
        "run_payout_provider_event_batch",
        lambda db, **kwargs: {
            "claimed": 0,
            "processed": 0,
            "needs_review": 0,
            "retry_scheduled": 0,
            "failed": 0,
        },
    )
    monkeypatch.setattr(
        payouts,
        "run_payout_dispatch_batch",
        lambda db, **kwargs: {
            "claimed": 0,
            "accepted": 0,
            "rejected": 0,
            "needs_reconciliation": 0,
            "already_handled": 0,
            "failed": 0,
        },
    )

    payouts.run_payout_worker_once(
        config=_config(),
        session_factory=session_factory,
    )

    assert provider.closed is True
    assert all(session.closed for session in sessions)


@pytest.mark.parametrize(
    "config",
    [
        _config(payout_provider="disabled"),
        _config(monnify_api_key=None, monnify_secret_key=None),
    ],
)
def test_worker_fails_closed_without_monnify_verification_configuration(config):
    with pytest.raises(RuntimeError):
        payouts.validate_worker_configuration(config)


@pytest.mark.parametrize("batch_size", [0, 101])
def test_worker_rejects_out_of_range_batch_size(batch_size):
    with pytest.raises(ValueError):
        payouts.run_payout_worker_once(
            provider=FakeProvider(),
            config=_config(),
            session_factory=FakeSession,
            batch_size=batch_size,
        )


def test_live_dispatch_gates_remain_independent_of_worker_startup():
    config = _config(
        payout_live_enabled=False,
        payout_funding_confirmed=False,
    )
    payouts.validate_worker_configuration(config)
    assert config.payout_live_enabled is False
    assert config.payout_funding_confirmed is False


def test_one_shot_worker_propagates_cycle_failure(monkeypatch):
    def fail_cycle(**kwargs):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(payouts, "run_payout_worker_once", fail_cycle)

    with pytest.raises(RuntimeError, match="database unavailable"):
        payouts.run_payout_worker(
            once=True,
            config=_config(),
        )


def test_worker_rejects_invalid_poll_interval():
    with pytest.raises(ValueError):
        payouts.run_payout_worker(
            once=True,
            poll_interval_seconds=0,
            config=_config(),
        )



def test_sandbox_dispatch_requires_explicit_opt_in_and_never_live():
    safe = SimpleNamespace(
        payout_provider="monnify",
        payout_sandbox_dispatch_enabled=True,
        monnify_env="sandbox",
        monnify_base_url="https://sandbox.monnify.com",
        app_env="staging",
        payout_live_enabled=False,
        payout_funding_confirmed=False,
        monnify_disbursement_account_number="9999999999",
    )
    assert payout_dispatch_enabled(safe) is True
    assert payout_dispatch_enabled(SimpleNamespace(**{
        **safe.__dict__, "payout_live_enabled": True,
    })) is False
    assert payout_dispatch_enabled(SimpleNamespace(**{
        **safe.__dict__, "payout_funding_confirmed": True,
    })) is False
    assert payout_dispatch_enabled(SimpleNamespace(**{
        **safe.__dict__, "app_env": "production",
    })) is False
    assert payout_dispatch_enabled(SimpleNamespace(**{
        **safe.__dict__, "payout_sandbox_dispatch_enabled": False,
    })) is False
