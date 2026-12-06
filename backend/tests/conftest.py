"""Shared pytest fixtures.

Ensures the database tables and uploads directory exist before any test
runs, independent of TestClient lifespan handling.
"""

import os

# Local tests set a test key explicitly (never a real secret). This must run
# before any app import so Settings picks it up as SENTINELOPS_API_KEY.
# Test clients send the same value in the X-API-Key header.
TEST_API_KEY = "sentinelops-test-key"
os.environ["SENTINELOPS_API_KEY"] = TEST_API_KEY

import pytest  # noqa: E402

from app.database import init_db  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _init_database():
    init_db()
    yield
