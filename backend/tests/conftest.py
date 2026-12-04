"""Shared pytest fixtures.

Ensures the database tables and uploads directory exist before any test
runs, independent of TestClient lifespan handling.
"""

import pytest

from app.database import init_db


@pytest.fixture(scope="session", autouse=True)
def _init_database():
    init_db()
    yield
