import os

os.environ.update(DATABASE_URL="sqlite://", REDIS_URL="", GEMINI_API_KEY="", SIMLI_API_KEY="", SIMLI_LIVE_MINUTES="3", GEMINI_LIVE_MODEL="gemini-4-live",
                  JWT_SECRET="test-secret-test-secret-test-secret-123")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from interviewer.db import Base, engine  # noqa: E402
from interviewer.main import app  # noqa: E402


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def token(client):
    r = client.post("/api/register", json={"email": "r@example.com", "password": "password123"})
    return r.json()["access_token"]
