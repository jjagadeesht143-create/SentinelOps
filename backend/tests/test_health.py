"""Tests for the homepage and health endpoints."""

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app, headers={"X-API-Key": "sentinelops-test-key"})  # test key: tests/conftest.py


def test_homepage_returns_200_and_welcome_message() -> None:
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert "SentinelOps" in data["message"]
    assert data["service"] == "SentinelOps"
    assert data["docs"] == "/docs"


def test_health_returns_healthy() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["service"] == "SentinelOps"
    assert "version" in data


def test_openapi_docs_available() -> None:
    # FastAPI serves the OpenAPI schema that powers Swagger UI at /docs
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["title"] == "SentinelOps"
    docs = client.get("/docs")
    assert docs.status_code == 200
