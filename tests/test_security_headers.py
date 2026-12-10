from app.core.config import settings


def test_api_responses_include_baseline_security_headers(client):
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["permissions-policy"] == (
        "camera=(), microphone=(), geolocation=()"
    )
    assert response.headers["cross-origin-resource-policy"] == "same-origin"


def test_security_headers_are_applied_to_error_responses(client):
    response = client.get("/api/v1/route-that-does-not-exist")

    assert response.status_code == 404
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"


def test_hsts_is_enabled_only_for_production_environment(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "development")
    development_response = client.get("/")
    assert "strict-transport-security" not in development_response.headers

    monkeypatch.setattr(settings, "app_env", "production")
    production_response = client.get("/")
    assert production_response.headers["strict-transport-security"] == (
        "max-age=31536000; includeSubDomains"
    )



def test_hsts_is_enabled_for_demo_environment(client, monkeypatch):
    monkeypatch.setattr(settings, "app_env", "demo")
    response = client.get("/")

    assert response.headers["strict-transport-security"] == (
        "max-age=31536000; includeSubDomains"
    )
