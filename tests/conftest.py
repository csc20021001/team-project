import asyncio

import pytest
from fastapi.testclient import TestClient

from messagetrace.team1_transport import app as transport
from messagetrace.team2_store.store import Store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(transport, "store", Store(tmp_path / "test.db"))
    monkeypatch.setattr(transport, "peers", {"A": None, "B": None})
    monkeypatch.setattr(transport, "peer_locks", {"A": asyncio.Lock(), "B": asyncio.Lock()})
    with TestClient(transport.app) as test_client:
        yield test_client
