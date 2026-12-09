import os
from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient

# Provide a non-secret test DATABASE_URL before importing application settings.
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://test_user:test_pass@localhost:5432/cloudsleuth_test",
)
os.environ.setdefault("ENVIRONMENT", "test")

from app.main import create_app  # noqa: E402


@pytest.fixture
def client() -> Generator[TestClient, None, None]:
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
