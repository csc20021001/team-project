"""Member 2: durable message IDs, ACK rules, timeout transition, retry, and replay."""

import time

from messagetrace.team1_transport import app as transport


def test_offline_message_retained_until_retry_and_ack(client):
    sent = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "persist"}).json()
    mid = sent["message_id"]
    assert client.get(f"/api/messages/{mid}").json()["message"]["status"] == "OFFLINE"
    assert client.post(f"/api/messages/{mid}/ack", json={"recipient": "B"}).status_code == 403
    with client.websocket_connect("/ws/B") as receiver:
        receiver.receive_json()
        assert receiver.receive_json()["message_id"] == mid
        receiver.send_json({"type": "ack", "message_id": mid})
        assert receiver.receive_json()["status"] == "ACKED"
    assert client.get(f"/api/messages/{mid}").json()["message"]["status"] == "ACKED"


def test_ack_recipient_and_duplicate_ack_semantics(client):
    with client.websocket_connect("/ws/B") as receiver:
        receiver.receive_json()
        sent = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "ack"}).json()
        assert receiver.receive_json()["message_id"] == sent["message_id"]
        assert client.post(f"/api/messages/{sent['message_id']}/ack", json={"recipient": "A"}).status_code == 403
        accepted = client.post(f"/api/messages/{sent['message_id']}/ack", json={"recipient": "B"})
        duplicate = client.post(f"/api/messages/{sent['message_id']}/ack", json={"recipient": "B"})
        assert accepted.json()["result"] == "accepted"
        assert duplicate.json()["result"] == "duplicate"
        assert client.post("/api/messages/unknown/ack", json={"recipient": "B"}).status_code == 404


def test_manual_retry_preserves_id_and_counts_forward_attempts(client):
    with client.websocket_connect("/ws/B") as receiver:
        receiver.receive_json()
        initial = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "retry"}).json()
        first = receiver.receive_json()
        retry = client.post(f"/api/messages/{initial['message_id']}/retry").json()
        second = receiver.receive_json()
        assert retry["status"] == "FORWARDED"
        assert first["message_id"] == second["message_id"] == initial["message_id"]
        assert second["attempt"] == 2
        assert client.get(f"/api/messages/{initial['message_id']}").json()["message"]["attempts"] == 2


def test_retry_unknown_acknowledged_and_max_attempts(client, monkeypatch):
    monkeypatch.setattr(transport, "MAX_ATTEMPTS", 1)
    fault = client.post("/api/faults", json={"target": "B", "kind": "timeout"}).json()
    mid = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "x"}).json()["message_id"]
    assert client.post(f"/api/messages/{mid}/retry").json()["status"] == "TIMEOUT"
    assert client.post(f"/api/messages/{mid}/retry").json()["error"] == "max_attempts_reached"
    client.delete(f"/api/faults/{fault['fault_id']}")
    assert client.post("/api/messages/missing/retry").status_code == 404


def test_timeout_expiration_creates_retryable_record_and_event(client):
    with client.websocket_connect("/ws/B") as receiver:
        receiver.receive_json()
        msg = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "slow"}).json()
        receiver.receive_json()
        transport.store.update(msg["message_id"], "FORWARDED", sent=True)
        future = time.time() + transport.ACK_TIMEOUT + 1
        assert transport.store.stale_forwarded(future)[0]["id"] == msg["message_id"]
        stale = transport.expire_forwarded(future)
        assert stale[0]["id"] == msg["message_id"]
        history = client.get(f"/api/messages/{msg['message_id']}").json()
        assert history["message"]["status"] == "RETRYING"
        assert any(event["type"] == "TIMEOUT" for event in history["events"])
        assert transport.expire_forwarded(future + 1) == []


def test_timeout_exhaustion_is_terminal_and_emits_one_final_event(client, monkeypatch):
    monkeypatch.setattr(transport, "MAX_ATTEMPTS", 1)
    with client.websocket_connect("/ws/B") as receiver:
        receiver.receive_json()
        message = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "exhaust"}).json()
        receiver.receive_json()
        transport.store.update(message["message_id"], "FORWARDED", sent=True)
        assert transport.expire_forwarded(time.time() + transport.ACK_TIMEOUT + 1) == []
        history = client.get(f"/api/messages/{message['message_id']}").json()
        assert history["message"]["status"] == "TIMEOUT"
        timeout_events = [event for event in history["events"] if event["type"] == "TIMEOUT"]
        assert len(timeout_events) == 1 and timeout_events[0]["details"]["exhausted"] is True


def test_ack_cannot_mark_pending_or_offline_record_delivered(client):
    mid = client.post("/api/messages", json={"sender": "A", "recipient": "B", "body": "waiting"}).json()["message_id"]
    assert client.post(f"/api/messages/{mid}/ack", json={"recipient": "B"}).status_code == 403
    assert client.get(f"/api/messages/{mid}").json()["message"]["status"] == "OFFLINE"
