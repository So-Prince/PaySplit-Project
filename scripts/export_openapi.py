"""Export the FastAPI-generated OpenAPI document without provider credentials.

Usage:
    python scripts/export_openapi.py
    python scripts/export_openapi.py --output docs/openapi.json
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# Supply isolated, non-secret defaults before importing the application.
# Existing shell/.env values take precedence, so this script never overwrites
# a developer's explicitly configured local environment.
os.environ.setdefault("APP_ENV", "test")
os.environ.setdefault("DEBUG", "false")
os.environ.setdefault("DATABASE_URL", "sqlite:///./openapi_export.db")
os.environ.setdefault(
    "SECRET_KEY",
    "openapi-export-only-not-a-production-secret-change-me-123456789",
)
os.environ.setdefault("SALARY_ACCOUNT_PROVIDER", "simulation")
os.environ.setdefault("PAYOUT_PROVIDER", "disabled")
os.environ.setdefault("HEPAID_LIVE_API_AVAILABLE", "false")
os.environ.setdefault("HEPAID_BALANCE_HELD_SETTLEMENT_CONFIRMED", "false")
os.environ.setdefault("PAYOUT_LIVE_ENABLED", "false")
os.environ.setdefault("PAYOUT_FUNDING_CONFIRMED", "false")

from app.main import app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Export PaySplit OpenAPI JSON.")
    parser.add_argument(
        "--output",
        default="docs/openapi.json",
        help="Output path (default: docs/openapi.json)",
    )
    args = parser.parse_args()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    document = app.openapi()
    output.write_text(
        json.dumps(document, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"Exported OpenAPI {document.get('openapi', 'unknown')} "
        f"with {len(document.get('paths', {}))} paths to {output}"
    )


if __name__ == "__main__":
    main()
