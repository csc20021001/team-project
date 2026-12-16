"""Isolated app and SQLite fixture shared by the four independently named suites."""

from tempfile import NamedTemporaryFile

import pytest

from messagetrace.team1_transport import app as transport
from messagetrace.team2_store.store import Store


@pytest.fixture
def client():
    handle = NamedTemporaryFile(suffix=".sqlite", delete=False)
    handle.close()
    old_store, old_peers = transport.store, transport.peers
    transport.store = Store(handle.name)
    transport.peers = {"A": None, "B": None}
    from fastapi.testclient import TestClient
    with TestClient(transport.app) as test_client:
        yield test_client
    transport.store = old_store
    transport.peers = old_peers
